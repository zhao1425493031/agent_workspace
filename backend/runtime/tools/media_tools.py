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
    if not shutil.which("ffmpeg"):
        return False, "未安装 ffmpeg。请在容器镜像或宿主机安装后重试。"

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
            "ffmpeg", "-y", "-ss", start, "-i", str(in_paths[0]),
            "-t", duration, "-c", "copy", str(out_path),
        ]
    elif op == "concat":
        list_file = out_path.parent / f"concat-{uuid.uuid4().hex[:6]}.txt"
        list_file.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in in_paths) + "\n",
            encoding="utf-8",
        )
        cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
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
            "ffmpeg", "-y", "-i", str(in_paths[0]),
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


async def _offline_titlecard_mp4(
    task_id: str, *, prompt: str, args: dict[str, Any]
) -> tuple[bool, str]:
    """When VIDEO_GEN_* unset: write storyboard + try a real vertical MP4 via ffmpeg."""
    duration = max(3, min(30, int(args.get("duration_sec") or 10)))
    width = int(args.get("width") or 1080)
    height = int(args.get("height") or 1920)
    board_rel = str(args.get("storyboard") or "media/storyboard.md")
    out_rel = str(args.get("output") or f"media/short-{uuid.uuid4().hex[:8]}.mp4")

    # Compact on-screen lines from prompt
    lines = [ln.strip() for ln in prompt.replace("。", "。\n").splitlines() if ln.strip()]
    if not lines:
        lines = [prompt[:40]]
    display = "\\n".join(_escape_drawtext(ln[:28]) for ln in lines[:6])

    board = (
        f"# Video Storyboard\n\n"
        f"## Prompt\n{prompt}\n\n"
        f"## Spec\n- duration: {duration}s\n- size: {width}x{height}\n\n"
        f"## Shots\n"
        f"1. 0–2s 标题卡\n"
        f"2. 2–{duration - 2}s 文案滚动/定格\n"
        f"3. 收尾标语\n\n"
        f"_未配置 VIDEO_GEN_*：使用本地 ffmpeg 标题卡成片；配置 API 后可升级为文生视频。_\n"
    )
    board_path = _safe(board_rel)
    board_path.parent.mkdir(parents=True, exist_ok=True)
    board_path.write_text(board, encoding="utf-8")
    try:
        await save_artifact(task_id, board_rel, board, content_type="text/markdown")
    except Exception as exc:  # noqa: BLE001
        # Task row may be missing in ad-hoc tests; sandbox file still counts.
        _ = exc

    if not shutil.which("ffmpeg"):
        return True, (
            f"未配置 VIDEO_GEN_* 且本机无 ffmpeg，已写入分镜：{board_rel}。"
            f"安装 ffmpeg 或配置 VIDEO_GEN_* 后可出 MP4。"
        )

    out_path = _safe(out_rel)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Prefer a common Windows/Linux font if available; fallback to default drawtext font
    fontfile = ""
    for candidate in (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/PingFang.ttc",
    ):
        if Path(candidate).is_file():
            fontfile = f":fontfile='{_escape_drawtext(candidate)}'"
            break
    vf = (
        f"drawtext=text='{display}':fontsize=48:fontcolor=white:x=(w-text_w)/2:"
        f"y=(h-text_h)/2:line_spacing=16{fontfile}"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x1a1a2e:s={width}x{height}:d={duration}",
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=r=44100:cl=stereo",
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
        return True, f"分镜已写入 {board_rel}；本地成片失败：{exc}"

    if proc.returncode != 0 or not out_path.is_file():
        msg = (err or b"").decode("utf-8", errors="replace")[-1500:]
        return True, f"分镜已写入 {board_rel}；ffmpeg 成片失败：{msg}"

    data = out_path.read_bytes()
    try:
        await save_artifact(task_id, out_rel, data, content_type="video/mp4")
    except Exception as exc:  # noqa: BLE001
        _ = exc
    return True, (
        f"未配置文生视频 API：已交付本地标题卡 MP4 `{out_rel}`（{duration}s，{len(data)} bytes）"
        f"与分镜 `{board_rel}`。配置 VIDEO_GEN_* 后可升级为模型出片。"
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
