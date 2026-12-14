# Video Edit Pipeline Skill

剪辑流程：

1. 确认素材相对沙箱路径（`list_dir` / 用户上传）。
2. 选择操作：`cut`（起止）、`concat`（拼接）、`subtitles`（烧录字幕文件）。
3. 调用 `ffmpeg_edit`，输出到 `media/` 下。
4. 成功后告知产物；用户要打包则 `create_archive`。
5. 缺少 ffmpeg 时明确报错，不要假装已出片。
