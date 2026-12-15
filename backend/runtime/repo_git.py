from __future__ import annotations

import asyncio
from pathlib import Path


async def _run_git(root: Path, *args: str, max_chars: int = 20000) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=str(root),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return 127, "未安装 git 或不在 PATH"
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        return 124, "git 命令超时"
    text = (out_b or b"").decode("utf-8", errors="replace")
    err = (err_b or b"").decode("utf-8", errors="replace")
    if err.strip() and not text.strip():
        text = err
    elif err.strip():
        text = f"{text}\n[stderr]\n{err}"
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n…(截断，共 {len(text)} chars)"
    code = proc.returncode if proc.returncode is not None else -1
    return code, text


async def git_status_text(root: Path) -> str:
    if not (root / ".git").exists():
        return f"目录不是 git 仓库：{root}\n仍可 list_dir / read_file / write_file。"
    code, branch = await _run_git(root, "rev-parse", "--abbrev-ref", "HEAD", max_chars=200)
    code2, porcelain = await _run_git(root, "status", "--porcelain", "-uall", max_chars=12000)
    code3, short = await _run_git(root, "status", "-sb", max_chars=2000)
    lines = [
        f"仓库：{root}",
        f"分支：{branch.strip() if code == 0 else '(未知)'}",
        short.strip() if code3 == 0 else "",
        "变更（porcelain）：",
        porcelain.strip() or "(工作区干净)",
    ]
    return "\n".join(x for x in lines if x is not None)


async def git_diff_text(root: Path, *, path: str = "", max_chars: int = 12000) -> str:
    if not (root / ".git").exists():
        return f"目录不是 git 仓库：{root}"
    args = ["diff", "--", path] if path else ["diff"]
    code, text = await _run_git(root, *args, max_chars=max_chars)
    # also unstaged+staged summary via diff HEAD when path empty
    if not path:
        code2, staged = await _run_git(root, "diff", "--cached", max_chars=max_chars // 2)
        if staged.strip():
            text = (text or "") + "\n\n--- staged ---\n" + staged
    if code not in {0, 1} and not text.strip():
        return f"git diff 失败 exit={code}"
    return text.strip() or "(无 diff)"


async def changed_files(root: Path) -> list[dict[str, str]]:
    if not (root / ".git").exists():
        return []
    _code, porcelain = await _run_git(root, "status", "--porcelain", "-uall", max_chars=50000)
    items: list[dict[str, str]] = []
    for line in porcelain.splitlines():
        if len(line) < 4:
            continue
        status = line[:2]
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[-1]
        items.append({"status": status.strip(), "path": path})
    return items
