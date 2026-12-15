from __future__ import annotations

import asyncio
import os
import shlex
from pathlib import Path
from typing import Any

from backend.core.config import get_settings


def _sandbox_cwd() -> Path:
    from backend.runtime.workspace_scope import active_work_root, in_repo_mode

    root = active_work_root(Path(get_settings().workspace_sandbox_dir))
    if not in_repo_mode():
        root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def _check_allowlist(argv: list[str]) -> str | None:
    if not argv:
        return "命令为空"
    allowed = get_settings().shell_allowlist_set
    exe = Path(argv[0]).name.lower()
    # strip .exe on Windows
    if exe.endswith(".exe"):
        exe = exe[:-4]
    if exe not in allowed:
        return f"命令不在白名单：{exe}（允许：{', '.join(sorted(allowed))}）"
    from backend.runtime.repo_workspace import git_command_blocked

    blocked = git_command_blocked(argv)
    if blocked:
        return blocked
    return None


async def run_shell(_task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    settings = get_settings()
    command = str(args.get("command") or "").strip()
    if not command:
        return False, "缺少 command"
    try:
        argv = shlex.split(command, posix=True)
    except ValueError as exc:
        return False, f"命令解析失败：{exc}"
    err = _check_allowlist(argv)
    if err:
        return False, err

    if settings.shell_backend == "docker":
        return await _run_docker(argv)

    return await _run_process(argv)


async def _run_process(argv: list[str]) -> tuple[bool, str]:
    settings = get_settings()
    cwd = _sandbox_cwd()
    timeout = max(1, int(settings.shell_timeout_sec))
    max_chars = max(500, int(settings.shell_max_output_chars))
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={"PATH": os.environ.get("PATH", ""), "PYTHONUTF8": "1"},
        )
    except FileNotFoundError:
        return False, f"可执行文件不存在：{argv[0]}"
    except OSError as exc:
        return False, f"启动失败：{exc}"

    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
        await proc.communicate()
        raise
    except asyncio.TimeoutError:
        proc.kill()
        try:
            await proc.communicate()
        except Exception:  # noqa: BLE001
            pass
        return False, f"命令超时（>{timeout}s），已终止"

    out = (stdout_b or b"").decode("utf-8", errors="replace")
    err = (stderr_b or b"").decode("utf-8", errors="replace")
    combined = out
    if err.strip():
        combined = f"{out}\n[stderr]\n{err}" if out else f"[stderr]\n{err}"
    if len(combined) > max_chars:
        combined = combined[:max_chars] + f"\n…(截断，共 {len(combined)} chars)"
    code = proc.returncode if proc.returncode is not None else -1
    return code == 0, f"exit={code} backend=process cwd={cwd.name}\n{combined or '(无输出)'}"


async def _run_docker(argv: list[str]) -> tuple[bool, str]:
    settings = get_settings()
    cwd = _sandbox_cwd()
    timeout = max(1, int(settings.shell_timeout_sec))
    max_chars = max(500, int(settings.shell_max_output_chars))
    image = settings.docker_image
    docker_argv = [
        "docker",
        "run",
        "--rm",
        "-v",
        f"{cwd}:/workspace:rw",
        "-w",
        "/workspace",
    ]
    if settings.docker_run_hardened:
        docker_argv += [
            "--user",
            "1000:1000",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=256m",
            "--pids-limit",
            "256",
            "--memory",
            "1g",
            "--cpus",
            "1",
        ]
    if settings.docker_network_disabled:
        docker_argv += ["--network", "none"]
    docker_argv += [image, *argv]
    try:
        proc = await asyncio.create_subprocess_exec(
            *docker_argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return False, "未安装 docker，无法使用 SHELL_BACKEND=docker"
    except OSError as exc:
        return False, f"Docker 启动失败：{exc}"

    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout + 5)
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
        await proc.communicate()
        raise
    except asyncio.TimeoutError:
        proc.kill()
        try:
            await proc.communicate()
        except Exception:  # noqa: BLE001
            pass
        return False, f"Docker 命令超时（>{timeout}s）"

    out = (stdout_b or b"").decode("utf-8", errors="replace")
    err = (stderr_b or b"").decode("utf-8", errors="replace")
    combined = out
    if err.strip():
        combined = f"{out}\n[stderr]\n{err}" if out else f"[stderr]\n{err}"
    if len(combined) > max_chars:
        combined = combined[:max_chars] + "\n…(截断)"
    code = proc.returncode if proc.returncode is not None else -1
    return code == 0, f"exit={code} backend=docker image={image}\n{combined or '(无输出)'}"
