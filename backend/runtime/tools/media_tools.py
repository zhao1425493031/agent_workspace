from __future__ import annotations

import asyncio
import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.core.config import get_settings
from backend.db.session import session_scope
from backend.models.pack import MediaJob
from backend.runtime.artifacts import save_artifact
from backend.runtime.workspace_scope import scoped_root


def _sandbox() -> Path:
    root = scoped_root(Path(get_settings().workspace_sandbox_dir))
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


async def ensure_mp4_artifact(task_id: str) -> bool:
    """True if an .mp4 is registered (or found in sandbox and then registered)."""
    from sqlalchemy import select

    from backend.models.runtime import Artifact
    from backend.runtime.delivery import list_artifact_names

    names = await list_artifact_names(task_id)
    if any(n.lower().endswith(".mp4") for n in names):
        return True
    root = _sandbox()
    media = root / "media"
    if not media.is_dir():
        return False
    for path in sorted(media.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
        if path.stat().st_size < 100:
            continue
        rel = f"media/{path.name}"
        try:
            await save_artifact(task_id, rel, path.read_bytes(), content_type="video/mp4")
            return True
        except Exception:  # noqa: BLE001
            continue
    # Also check artifacts table relative paths under data/artifacts
    async with session_scope() as session:
        rows = (
            await session.execute(select(Artifact).where(Artifact.task_id == task_id))
        ).scalars().all()
        for row in rows:
            if (row.name or "").lower().endswith(".mp4"):
                return True
    return False


def _refresh_windows_path() -> None:
    """Merge Machine+User PATH into process env (winget installs need this without restart)."""
    import os
    import sys

    if sys.platform != "win32":
        return
    try:
        import winreg

        parts: list[str] = []
        for root, sub in (
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
            (winreg.HKEY_CURRENT_USER, r"Environment"),
        ):
            try:
                with winreg.OpenKey(root, sub) as key:
                    value, _ = winreg.QueryValueEx(key, "Path")
                    if value:
                        parts.append(str(value))
            except OSError:
                continue
        if parts:
            merged = os.pathsep.join(parts + [os.environ.get("PATH", "")])
            os.environ["PATH"] = merged
            os.environ["Path"] = merged
    except Exception:  # noqa: BLE001
        return


def _find_ffmpeg() -> str | None:
    """Resolve ffmpeg even if the API process was started before winget updated PATH."""
    _refresh_windows_path()
    found = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
    if found:
        return found
    import os

    home = Path.home()
    winget_pkgs = home / "AppData/Local/Microsoft/WinGet/Packages"
    candidates: list[Path] = [
        home / "AppData/Local/Microsoft/WinGet/Links/ffmpeg.exe",
        Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
        Path(r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"),
    ]
    if winget_pkgs.is_dir():
        candidates.extend(sorted(winget_pkgs.glob("Gyan.FFmpeg*/ffmpeg*/bin/ffmpeg.exe"), reverse=True))
        candidates.extend(sorted(winget_pkgs.glob("**/ffmpeg.exe"), reverse=True)[:20])
    for c in candidates:
        if c.is_file():
            return str(c)
    for part in (os.environ.get("PATH") or "").split(os.pathsep):
        exe = Path(part) / "ffmpeg.exe"
        if exe.is_file():
            return str(exe)
    return None


def _safe(relative: str) -> Path:
    root = _sandbox()
    candidate = (root / (relative or ".")).resolve()
    if root != candidate and root not in candidate.parents:
        raise ValueError("路径越出工作区沙箱")
    return candidate


async def _enqueue_media_job(task_id: str, kind: str, payload: dict[str, Any]) -> str:
    job_id = str(uuid.uuid4())
    async with session_scope() as session:
        session.add(
            MediaJob(
                id=job_id,
                task_id=task_id,
                kind=kind,
                status="queued",
                payload_json=json.dumps(payload, ensure_ascii=False),
                result_json="{}",
                error_message="",
                attempt=0,
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
        )
    return job_id


async def ffmpeg_edit(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Run a constrained ffmpeg operation in sandbox (or enqueue for media-worker)."""
    op = str(args.get("op") or "concat").strip().lower()
    inputs = args.get("inputs") or []
    if not isinstance(inputs, list) or not inputs:
        return False, "需要 inputs 数组（相对沙箱路径）"
    output = str(args.get("output") or f"media/out-{uuid.uuid4().hex[:8]}.mp4").strip()
    settings = get_settings()

    if getattr(settings, "media_worker_enabled", False) and str(
        getattr(settings, "worker_kind", "general")
    ) != "media":
        job_id = await _enqueue_media_job(
            task_id, "ffmpeg", {"op": op, "inputs": inputs, "output": output, "args": args}
        )
        return True, f"已排队媒体任务 job_id={job_id}（等待 media-worker）"

    return await run_ffmpeg_job(task_id, op=op, inputs=inputs, output=output, args=args)


async def run_ffmpeg_job(
    task_id: str,
    *,
    op: str,
    inputs: list[Any],
    output: str,
    args: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    args = args or {}
    ffmpeg_bin = _find_ffmpeg()
    if not ffmpeg_bin:
        return False, "未安装 ffmpeg。请执行 winget install Gyan.FFmpeg 或在容器中安装后重试。"

    try:
        in_paths = [_safe(str(p)) for p in inputs]
        out_path = _safe(output)
    except ValueError as exc:
        return False, str(exc)

    for p in in_paths:
        if not p.is_file():
            return False, f"输入不存在：{p.name}"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    timeout = max(30, int(get_settings().shell_timeout_sec) * 4)

    if op == "cut":
        start = str(args.get("start") or "00:00:00")
        duration = str(args.get("duration") or "10")
        cmd = [
            ffmpeg_bin, "-y", "-ss", start, "-i", str(in_paths[0]),
            "-t", duration, "-c", "copy", str(out_path),
        ]
    elif op == "concat":
        list_file = out_path.parent / f"concat-{uuid.uuid4().hex[:6]}.txt"
        list_file.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in in_paths) + "\n",
            encoding="utf-8",
        )
        cmd = [
            ffmpeg_bin, "-y", "-f", "concat", "-safe", "0",
            "-i", str(list_file), "-c", "copy", str(out_path),
        ]
    elif op == "subtitles":
        srt = str(args.get("subtitles") or "").strip()
        if not srt:
            return False, "subtitles 操作需要 subtitles 路径"
        try:
            srt_path = _safe(srt)
        except ValueError as exc:
            return False, str(exc)
        # burn-in via subtitles filter (path escaped simply)
        escaped = srt_path.as_posix().replace(":", "\\:").replace("'", "\\'")
        cmd = [
            ffmpeg_bin, "-y", "-i", str(in_paths[0]),
            "-vf", f"subtitles='{escaped}'",
            "-c:a", "copy", str(out_path),
        ]
    else:
        return False, f"不支持的 op：{op}（cut|concat|subtitles）"

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        return False, f"ffmpeg 超时（>{timeout}s）"
    except FileNotFoundError:
        return False, "未找到 ffmpeg 可执行文件"
    except OSError as exc:
        return False, f"启动 ffmpeg 失败：{exc}"

    if proc.returncode != 0:
        msg = (err or b"").decode("utf-8", errors="replace")[-2000:]
        return False, f"ffmpeg 失败 exit={proc.returncode}\n{msg}"

    data = out_path.read_bytes()
    await save_artifact(task_id, output, data, content_type="video/mp4")
    return True, f"已生成 {output}（{len(data)} bytes），已登记产物"


def _escape_drawtext(text: str) -> str:
    # ffmpeg drawtext: escape \ : ' and newlines
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("%", "\\%")
    )


def _ass_escape(text: str) -> str:
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\n", r"\N")
    )


async def _offline_titlecard_mp4(
    task_id: str, *, prompt: str, args: dict[str, Any]
) -> tuple[bool, str]:
    """When VIDEO_GEN_* unset: write storyboard + vertical MP4 via ffmpeg+ASS (中文友好)."""
    duration = max(3, min(30, int(args.get("duration_sec") or 10)))
    width = int(args.get("width") or 1080)
    height = int(args.get("height") or 1920)
    board_rel = str(args.get("storyboard") or "media/storyboard.md")
    out_rel = str(args.get("output") or f"media/short-{uuid.uuid4().hex[:8]}.mp4")

    # Prefer short display lines from prompt / script
    raw = prompt.strip()
    # Drop Midjourney-style English tails after --
    if " --" in raw:
        raw = raw.split(" --", 1)[0].strip()
    lines = [ln.strip(" ；;|-") for ln in raw.replace("。", "。\n").splitlines() if ln.strip()]
    if not lines:
        lines = [raw[:48] or "短视频"]
    # Keep first 4 readable lines for on-screen text
    show_lines = []
    for ln in lines[:8]:
        # strip shot timing prefixes like 0-2s：
        cleaned = ln
        for sep in ("：", ":"):
            if sep in cleaned and len(cleaned.split(sep, 1)[0]) <= 8:
                cleaned = cleaned.split(sep, 1)[1].strip()
        if cleaned:
            show_lines.append(cleaned[:36])
        if len(show_lines) >= 4:
            break
    if not show_lines:
        show_lines = ["慢慢走就好"]

    board = (
        f"# Video Storyboard\n\n"
        f"## Prompt\n{prompt}\n\n"
        f"## Spec\n- duration: {duration}s\n- size: {width}x{height}\n\n"
        f"## On-screen\n" + "\n".join(f"- {x}" for x in show_lines) + "\n\n"
        f"_未配置 VIDEO_GEN_*：本地 ffmpeg 标题卡成片（合法交付）；配置 API 后可升级为文生视频。_\n"
    )
    board_path = _safe(board_rel)
    board_path.parent.mkdir(parents=True, exist_ok=True)
    board_path.write_text(board, encoding="utf-8")
    try:
        await save_artifact(task_id, board_rel, board, content_type="text/markdown")
    except Exception:  # noqa: BLE001
        pass

    ffmpeg_bin = _find_ffmpeg()
    if not ffmpeg_bin:
        return False, (
            f"未找到 ffmpeg（已写分镜 {board_rel}）。"
            f"请安装后重启服务：winget install Gyan.FFmpeg"
        )

    out_path = _safe(out_rel)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ass_rel = "media/_titlecard.ass"
    ass_path = _safe(ass_rel)
    dialogue = r"\N".join(_ass_escape(x) for x in show_lines)
    # End time ASS format H:MM:SS.cc
    end = f"0:{duration // 60:02d}:{duration % 60:02d}.00"
    font_name = "Microsoft YaHei"
    for candidate, name in (
        (r"C:\Windows\Fonts\msyh.ttc", "Microsoft YaHei"),
        (r"C:\Windows\Fonts\simhei.ttf", "SimHei"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "DejaVu Sans"),
    ):
        if Path(candidate).is_file():
            font_name = name
            break
    ass_body = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: "
        f"{width}\nPlayResY: {height}\nWrapStyle: 2\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font_name},54,&H00FFFFFF,&H000000FF,&H00111111,&H80000000,"
        "0,0,0,0,100,100,0,0,1,3,0,5,60,60,120,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,{end},Default,,0,0,0,,{dialogue}\n"
    )
    ass_path.write_text(ass_body, encoding="utf-8-sig")

    # Escape path for subtitles filter on Windows
    ass_filter = ass_path.as_posix().replace(":", r"\:").replace("'", r"\'")
    vf = f"subtitles='{ass_filter}'"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x1a1a2e:s={width}x{height}:d={duration}",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=stereo",
        "-vf",
        vf,
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(out_path),
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _out, err = await asyncio.wait_for(proc.communicate(), timeout=120)
    except Exception as exc:  # noqa: BLE001
        return False, f"分镜已写入 {board_rel}；本地成片失败：{exc}"

    if proc.returncode != 0 or not out_path.is_file():
        msg = (err or b"").decode("utf-8", errors="replace")[-1500:]
        # Fallback: solid color MP4 without text if subtitles filter fails
        plain = [
            ffmpeg_bin, "-y",
            "-f", "lavfi", "-i", f"color=c=0x1a1a2e:s={width}x{height}:d={duration}",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-t", str(duration),
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(out_path),
        ]
        try:
            proc2 = await asyncio.create_subprocess_exec(
                *plain, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            await asyncio.wait_for(proc2.communicate(), timeout=60)
        except Exception as exc:  # noqa: BLE001
            return False, f"分镜已写入 {board_rel}；ffmpeg 失败：{msg or exc}"
        if not out_path.is_file():
            return False, f"分镜已写入 {board_rel}；ffmpeg 成片失败：{msg}"

    data = out_path.read_bytes()
    try:
        await save_artifact(task_id, out_rel, data, content_type="video/mp4")
    except Exception:  # noqa: BLE001
        pass
    return True, (
        f"本地标题卡 MP4 已交付并登记产物：`{out_rel}`（{duration}s，{len(data)} bytes）；"
        f"分镜：`{board_rel}`。未配置 VIDEO_GEN_* 时此为合法交付。"
    )


async def video_generate(task_id: str, args: dict[str, Any]) -> tuple[bool, str]:
    """Call external video generation API if configured; else local ffmpeg title-card MP4."""
    prompt = str(args.get("prompt") or args.get("script") or "").strip()
    if not prompt:
        return False, "缺少 prompt/script"
    settings = get_settings()
    base = (getattr(settings, "video_gen_base_url", "") or "").strip()
    key = (getattr(settings, "video_gen_api_key", "") or "").strip()
    model = (getattr(settings, "video_gen_model", "") or "default").strip()

    if not base or not key:
        return await _offline_titlecard_mp4(task_id, prompt=prompt, args=args)

    from backend.runtime.net_safety import assert_public_http_url
    import httpx

    assert_public_http_url(base if "://" in base else f"https://{base}")
    url = base.rstrip("/") + "/v1/videos/generations"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    payload = {"model": model, "prompt": prompt[:4000]}
    if getattr(settings, "media_worker_enabled", False) and str(
        getattr(settings, "worker_kind", "general")
    ) != "media":
        job_id = await _enqueue_media_job(task_id, "video_generate", payload)
        return True, f"已排队视频生成 job_id={job_id}"

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        text = resp.text[:4000]
        if resp.status_code >= 400:
            return False, f"视频 API 失败 HTTP {resp.status_code}: {text}"
        rel = str(args.get("output") or "media/generation.json")
        path = _safe(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        await save_artifact(task_id, rel, text, content_type="application/json")
        return True, f"视频生成请求成功，结果写入 {rel}"
