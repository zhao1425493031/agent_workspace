from backend.runtime.loop_v3 import _wants_file_write, _wants_video


def test_wants_file_write_for_edit_followups():
    assert _wants_file_write("继续改 index.html 成完整页")
    assert _wants_file_write("覆盖写入可双击打开的主页")
    assert _wants_file_write("补齐 WonderChat 页面")
    assert _wants_file_write("制作一个宣传主页")
    assert not _wants_file_write("你好")
    assert not _wants_file_write("解释一下 HTTP")


def test_wants_video_unchanged():
    assert _wants_video("生成一个 mp4 短视频")
    assert not _wants_video("写一个 html 主页")
