# Video Storyboard Skill

用户要短视频 / MP4 时：

1. **立刻调用** `video_generate`，把完整文案放进 `prompt`/`script`，可带 `duration_sec`（默认 10）、竖屏 1080x1920。
2. 不要先问剪映/CapCut；不要声称本环境不能出片。
3. 工具结果：
   - 配置了 `VIDEO_GEN_*` → 走外部文生视频 API；
   - 未配置 → 自动写分镜 + 本地 ffmpeg 标题卡 MP4（仍是可下载产物）。
4. 向用户说明产物路径；需要拼接素材再 `handoff_to_agent` → `Video Edit Agent`。
5. 用户要打包时 `create_archive`。
