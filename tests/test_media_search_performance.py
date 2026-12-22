from actions import video_player, web_search


def test_search_falls_back_when_gemini_times_out(monkeypatch):
    results = [{"title": "Result", "body": "Useful snippet", "href": "https://example.com"}]
    calls = []

    def bounded(fn, timeout, label):
        calls.append((timeout, label))
        return None if label == "Gemini search" else results

    monkeypatch.setattr(web_search, "_run_bounded", bounded)
    monkeypatch.setattr(web_search, "_format_ddg", lambda query, found: str(found))

    assert web_search._search("test query") == str(results)
    assert calls == [(8.0, "Gemini search"), (5.0, "DDG search")]


def test_search_reports_when_both_backends_time_out(monkeypatch):
    monkeypatch.setattr(web_search, "_run_bounded", lambda *args, **kwargs: None)

    result = web_search._search("test query")

    assert "timed out" in result.lower()


def test_compare_returns_when_both_backends_time_out(monkeypatch):
    calls = []

    def bounded(fn, timeout, label):
        calls.append((timeout, label))
        return None

    monkeypatch.setattr(web_search, "_run_bounded", bounded)

    result = web_search._compare(["one", "two"], "features")

    assert "timed out" in result.lower()
    assert calls == [(12.0, "Gemini compare"), (8.0, "DDG compare")]


def test_youtube_audio_follows_user_request(monkeypatch):
    shown = {}

    class Player:
        def show_video(self, source, title, **kwargs):
            shown.update(kwargs)

    class ImmediateThread:
        def __init__(self, target, args, **kwargs):
            self.target = target
            self.args = args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(video_player.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(video_player, "_streams_youtube", lambda: True)
    monkeypatch.setattr(video_player, "_default_where", lambda: "display")
    monkeypatch.setattr(
        video_player, "_resolve_youtube",
        lambda source: ("https://video.example/stream", "https://audio.example/stream", "Song", ""),
    )

    result = video_player.video_player(
        {"source": "a song", "source_type": "web", "audio": True},
        player=Player(),
    )

    assert result.startswith("status=opening")
    assert shown["muted"] is False
    assert shown["audio_source"] == "https://audio.example/stream"


def test_youtube_video_remains_muted_by_default(monkeypatch):
    shown = {}

    class Player:
        def show_video(self, source, title, **kwargs):
            shown.update(kwargs)

    class ImmediateThread:
        def __init__(self, target, args, **kwargs):
            self.target = target
            self.args = args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(video_player.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(video_player, "_streams_youtube", lambda: True)
    monkeypatch.setattr(video_player, "_default_where", lambda: "display")
    monkeypatch.setattr(
        video_player, "_resolve_youtube",
        lambda source: ("https://video.example/stream", "https://audio.example/stream", "Video", ""),
    )

    video_player.video_player(
        {"source": "a video", "source_type": "web"},
        player=Player(),
    )

    assert shown["muted"] is True
