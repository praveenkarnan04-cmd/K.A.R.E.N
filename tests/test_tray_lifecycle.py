import asyncio
import ast
from pathlib import Path
import threading

from PyQt6.QtGui import QCloseEvent

from gui.window import MainWindow
from gui.theme import _DEFAULT_H, _DEFAULT_W
import main as main_module
from main import JarvisLive


class _WindowStub:
    def __init__(self, allow_exit=False, maximized=False):
        self._allow_exit = allow_exit
        self._maximized = maximized
        self.on_exit_requested = None
        self._tray_icon = None
        self.calls = []

    def hide(self):
        self.calls.append("hide")

    def showMaximized(self):
        self.calls.append("showMaximized")

    def showNormal(self):
        self.calls.append("showNormal")

    def isMaximized(self):
        return self._maximized

    def raise_(self):
        self.calls.append("raise")

    def activateWindow(self):
        self.calls.append("activate")


class _Lease:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def release(self):
        return None


def test_window_close_requests_shutdown_and_accepts_close(monkeypatch):
    window = _WindowStub()
    event = QCloseEvent()
    shutdown = []
    window.on_exit_requested = lambda: shutdown.append(True)
    monkeypatch.setattr("gui.window.QApplication.quit", lambda: None)

    MainWindow.closeEvent(window, event)

    assert event.isAccepted()
    assert window._allow_exit
    assert shutdown == [True]


def test_window_accepts_close_when_tray_exit_is_authorized(monkeypatch):
    event = QCloseEvent()
    monkeypatch.setattr("gui.window.QApplication.quit", lambda: None)

    MainWindow.closeEvent(_WindowStub(allow_exit=True), event)

    assert event.isAccepted()


def test_open_restores_hidden_and_minimized_windows():
    hidden = _WindowStub()
    MainWindow._restore_window(hidden)
    assert hidden.calls == ["showNormal", "raise", "activate"]

    minimized = _WindowStub()
    MainWindow._restore_window(minimized)
    assert minimized.calls == ["showNormal", "raise", "activate"]

    maximized = _WindowStub(maximized=True)
    MainWindow._restore_window(maximized)
    assert maximized.calls == ["showMaximized", "raise", "activate"]


def test_main_window_startup_does_not_schedule_maximize():
    source = Path(__file__).resolve().parents[1] / "gui" / "window.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    main_window = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "MainWindow"
    )
    initializer = next(
        node for node in main_window.body
        if isinstance(node, ast.FunctionDef) and node.name == "__init__"
    )
    methods = {
        node.name: node for node in main_window.body
        if isinstance(node, ast.FunctionDef)
    }

    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "resize"
        and [getattr(arg, "id", None) for arg in node.args]
        == ["_DEFAULT_W", "_DEFAULT_H"]
        for node in ast.walk(initializer)
    )
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "singleShot"
        and any(
            isinstance(arg, ast.Attribute) and arg.attr == "showMaximized"
            for arg in node.args
        )
        for node in ast.walk(initializer)
    )
    assert "showMaximized" in ast.unparse(methods["_restore_window"])
    assert (_DEFAULT_W, _DEFAULT_H) == (1100, 750)


def test_sleep_watch_setting_refresh_does_not_reset_clap_detector(monkeypatch):
    class Detector:
        def __init__(self):
            self.configure_calls = []

        def configure(self, **settings):
            self.configure_calls.append(settings)

    settings = {
        "enabled": True,
        "sensitivity": "10",
        "interval_seconds": "0.8",
    }
    detector = Detector()
    karen = JarvisLive.__new__(JarvisLive)
    karen._clap_wake_detector = detector
    karen._clap_wake_enabled = False
    karen._clap_wake_settings_key = None
    karen.ui = type(
        "UIStub",
        (),
        {
            "set_double_clap_wake_enabled": lambda _self, _enabled: None,
            "write_log": lambda _self, _message: None,
        },
    )()
    monkeypatch.setattr(
        main_module, "get_plugin_config", lambda _namespace: dict(settings)
    )
    monkeypatch.setattr(
        main_module, "apply_background_wake_settings", lambda *_args, **_kwargs: None
    )

    karen._refresh_clap_wake_settings()
    karen._refresh_clap_wake_settings()

    assert len(detector.configure_calls) == 1
    assert detector.configure_calls[0] == {
        "enabled": True,
        "sensitivity": "10",
        "interval": "0.8",
    }

    settings["interval_seconds"] = "0.6"
    karen._refresh_clap_wake_settings()
    assert len(detector.configure_calls) == 2
    assert detector.configure_calls[-1]["interval"] == "0.6"


def test_tray_exit_requests_cancellation_of_session_task():
    async def exercise_shutdown():
        karen = JarvisLive.__new__(JarvisLive)
        karen._shutdown_requested = threading.Event()
        karen._shutdown_lock = threading.Lock()
        karen._loop = asyncio.get_running_loop()
        karen._ptt_enabled = False
        karen._ptt = None
        started = asyncio.Event()

        async def running_session():
            karen._run_task = asyncio.current_task()
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                await asyncio.sleep(0.01)

        task = asyncio.create_task(running_session())
        await started.wait()
        karen.request_shutdown()
        karen.request_shutdown()

        await task
        assert karen._shutdown_requested.is_set()

    asyncio.run(exercise_shutdown())


def test_sleep_watch_retries_greeting_before_sleeping(monkeypatch):
    class StopWatch(Exception):
        pass

    karen = JarvisLive.__new__(JarvisLive)
    scheduled = []
    slept = []
    waits = []
    karen._refresh_clap_wake_settings = lambda: None
    karen._awake = True
    karen._wake_enabled = True
    karen._activation_greeting_sent = False
    karen._routine_ready = lambda: True
    karen._tail_active = lambda: False
    karen._schedule_activation_response = lambda reason: scheduled.append(reason)
    karen._wake_detector = type("Detector", (), {"ready": True})()
    karen._speaking_lock = threading.Lock()
    karen._is_speaking = False
    karen._last_user_speech = 0.0
    karen._wake_sleep_timeout = 120
    karen.sleep = lambda reason: slept.append(reason)

    async def controlled_sleep(_delay):
        waits.append(True)
        if len(waits) > 1:
            raise StopWatch

    monkeypatch.setattr(main_module.asyncio, "sleep", controlled_sleep)
    try:
        asyncio.run(karen._run_sleep_watch())
    except StopWatch:
        pass

    assert scheduled == ["wake"]
    assert slept == []


def test_restoring_window_does_not_add_a_microphone_stream():
    source = Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    stream_calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "InputStream"
    ]

    assert len(stream_calls) == 1


def test_cancelling_session_closes_its_single_microphone_stream(monkeypatch):
    class _MicStream:
        entered = False
        closed = False

        def __enter__(self):
            self.entered = True
            return self

        def __exit__(self, *_):
            self.closed = True

    stream = _MicStream()
    opened = []
    monkeypatch.setattr(
        main_module.sd, "InputStream",
        lambda **_kwargs: (opened.append(stream) or stream),
    )
    monkeypatch.setattr(main_module.audio_devices, "resolve", lambda *_args: None)
    monkeypatch.setattr(main_module, "get_input_device", lambda: "")
    monkeypatch.setattr(
        main_module, "try_acquire_mutex",
        lambda _name: _Lease())

    async def exercise_shutdown():
        karen = JarvisLive.__new__(JarvisLive)
        karen._shutdown_requested = threading.Event()
        task = asyncio.create_task(karen._listen_audio())
        await asyncio.sleep(0)
        assert stream.entered
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("microphone listener did not cancel")

    asyncio.run(exercise_shutdown())

    assert len(opened) == 1
    assert stream.closed
