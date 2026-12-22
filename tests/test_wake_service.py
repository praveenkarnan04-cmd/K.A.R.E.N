import queue
import threading
import time
import uuid

import pytest

from core import background_wake_service as service
from core import wake_service
from plugins import double_clap_wake


class _Registry:
    HKEY_CURRENT_USER = object()
    KEY_SET_VALUE = 1
    KEY_QUERY_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def CreateKeyEx(self, *_args):
        return "run-key"

    def OpenKey(self, *_args):
        return "run-key"

    def SetValueEx(self, _key, name, _reserved, _kind, value):
        self.values[name] = value

    def QueryValueEx(self, _key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def DeleteValue(self, _key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]

    def CloseKey(self, _key):
        pass


def test_login_registration_is_per_user_and_removable(tmp_path):
    registry = _Registry()

    wake_service.set_startup_registration(
        True, project_root=tmp_path, registry=registry, executable=r"C:\Python\pythonw.exe"
    )

    command = registry.values[wake_service.RUN_VALUE]
    assert "pythonw.exe" in command
    assert str(tmp_path.resolve() / "core" / "background_wake_service.py") in command
    assert wake_service.startup_is_registered(registry=registry)

    wake_service.set_startup_registration(False, registry=registry)

    assert not wake_service.startup_is_registered(registry=registry)


def test_launch_or_restore_does_not_start_a_duplicate(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(wake_service, "named_mutex_is_owned", lambda _name: True)
    monkeypatch.setattr(
        wake_service, "restore_main_window", lambda _root: calls.append("restore") or True
    )
    monkeypatch.setattr(
        wake_service, "launch_main_process", lambda _root: calls.append("launch")
    )

    launched = wake_service.launch_or_restore_main(tmp_path)

    assert launched is False
    assert calls == ["restore"]


def test_launch_or_restore_starts_main_when_closed(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(wake_service, "named_mutex_is_owned", lambda _name: False)
    monkeypatch.setattr(
        wake_service, "launch_main_process", lambda _root: calls.append("launch")
    )

    launched = wake_service.launch_or_restore_main(tmp_path)

    assert launched is True
    assert calls == ["launch"]


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows service mutex required")
def test_ensure_service_running_does_not_spawn_a_duplicate(monkeypatch, tmp_path):
    launches = []
    monkeypatch.setattr(
        wake_service,
        "named_mutex_is_owned",
        lambda name: name == wake_service.SERVICE_INSTANCE_MUTEX,
    )
    monkeypatch.setattr(
        wake_service.subprocess, "Popen", lambda *_args, **_kwargs: launches.append(True)
    )

    assert wake_service.ensure_service_running(tmp_path) is False
    assert launches == []


def test_plugin_settings_apply_enable_login_and_threshold_values(monkeypatch):
    saved = []
    applied = []
    monkeypatch.setattr(
        "memory.config_manager.save_plugin_config",
        lambda namespace, values: saved.append((namespace, dict(values))),
    )
    monkeypatch.setattr(
        wake_service,
        "apply_background_wake_settings",
        lambda enabled, autostart, **kwargs: applied.append(
            (enabled, autostart, kwargs)
        ),
    )
    values = {
        "enabled": True,
        "autostart": True,
        "launch_when_closed": True,
        "sensitivity": "8",
        "interval_seconds": "0.6",
    }

    success, message = double_clap_wake._apply_settings(values)

    assert success
    assert saved == [("double_clap_wake", values)]
    assert applied == [(True, True, {"launch_when_closed": True})]
    assert "wake listener" in message.lower()


def test_five_close_and_relaunch_cycles_use_fresh_wake_events(monkeypatch, tmp_path):
    main_running = threading.Event()
    launched = []
    streams_closed = []
    detector_instances = []

    class _Detector:
        def __init__(self, on_detect, **_kwargs):
            self.on_detect = on_detect
            self.claps = 0
            detector_instances.append(self)

        def configure(self, **_kwargs):
            pass

        def process_frame(self, frame):
            if frame == "clap":
                self.claps += 1
                if self.claps == 2:
                    self.on_detect()

        def reset(self):
            pass

    class _Lease:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    class _Stream:
        def __init__(self, callback, index):
            self.callback = callback
            self.index = index

        def __enter__(self):
            self.callback("clap", 0, None, None)
            self.callback("clap", 0, None, None)
            return self

        def __exit__(self, *_args):
            streams_closed.append(self.index)

    class _Logger:
        def info(self, *_args):
            pass

        def warning(self, *_args):
            pass

        def exception(self, *_args):
            pass

    monkeypatch.setattr(service, "_load_settings", lambda: {
        "enabled": True,
        "autostart": True,
        "launch_when_closed": True,
        "sensitivity": 7,
        "interval_seconds": 0.8,
    })
    monkeypatch.setattr(service, "set_startup_registration", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service, "DoubleClapWakeDetector", _Detector)
    monkeypatch.setattr(service, "named_mutex_is_owned", lambda _name: main_running.is_set())
    monkeypatch.setattr(service, "try_acquire_mutex", lambda _name: _Lease())

    monitor = service.WakeMonitor(tmp_path, logger=_Logger())
    stream_count = []

    def open_stream(callback):
        index = len(stream_count)
        stream_count.append(index)
        return _Stream(callback, index)

    def launch(_root):
        launched.append(True)
        main_running.set()
        if len(launched) == 5:
            main_running.clear()
            monitor.stop()
        else:
            threading.Timer(0.03, main_running.clear).start()
        return True

    monkeypatch.setattr(monitor, "_open_stream", open_stream)
    monkeypatch.setattr(service, "launch_or_restore_main", launch)

    thread = threading.Thread(target=monitor.run, daemon=True)
    thread.start()
    thread.join(timeout=6)

    assert not thread.is_alive()
    assert len(launched) == 5
    assert len(detector_instances) >= 5
    assert len(streams_closed) == 5


def test_closed_app_double_clap_does_not_launch_by_default(monkeypatch, tmp_path):
    class _Detector:
        def __init__(self, on_detect, **_kwargs):
            self.on_detect = on_detect
            self.frames = 0

        def configure(self, **_kwargs):
            pass

        def process_frame(self, _frame):
            self.frames += 1
            if self.frames == 2:
                self.on_detect()

        def reset(self):
            pass

    class _Lease:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    class _Stream:
        def __init__(self, callback):
            self.callback = callback

        def __enter__(self):
            self.callback("clap", 0, None, None)
            self.callback("clap", 0, None, None)
            return self

        def __exit__(self, *_args):
            pass

    class _Logger:
        def __init__(self, monitor):
            self.monitor = monitor
            self.messages = []

        def warning(self, *_args):
            pass

        def info(self, message):
            self.messages.append(message)
            self.monitor.stop()

        def exception(self, *_args):
            pass

    monkeypatch.setattr(service, "_load_settings", lambda: {
        "enabled": True,
        "autostart": False,
        "launch_when_closed": False,
        "sensitivity": 7,
        "interval_seconds": 0.8,
    })
    monkeypatch.setattr(service, "set_startup_registration", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service, "DoubleClapWakeDetector", _Detector)
    monkeypatch.setattr(service, "named_mutex_is_owned", lambda _name: False)
    monkeypatch.setattr(service, "try_acquire_mutex", lambda _name: _Lease())
    launches = []
    monkeypatch.setattr(
        service, "launch_or_restore_main", lambda _root: launches.append(True)
    )

    monitor = service.WakeMonitor(tmp_path)
    logger = _Logger(monitor)
    monitor.logger = logger
    monkeypatch.setattr(monitor, "_open_stream", lambda callback: _Stream(callback))

    monitor.run()

    assert launches == []
    assert logger.messages == [
        "Double clap ignored while KAREN is closed; manual launch is required"
    ]


def test_microphone_handoff_both_ways_and_recovery_after_main_disappears(
    monkeypatch, tmp_path
):
    main_running = threading.Event()
    main_running.set()
    mic_owned = threading.Event()
    opened = queue.Queue()
    closed = queue.Queue()

    class _Lease:
        def __enter__(self):
            mic_owned.set()
            return self

        def __exit__(self, *_args):
            mic_owned.clear()

        def release(self):
            mic_owned.clear()

    class _Stream:
        def __init__(self, index):
            self.index = index

        def __enter__(self):
            opened.put(self.index)
            return self

        def __exit__(self, *_args):
            closed.put(self.index)

    class _Logger:
        def warning(self, *_args):
            pass

        def exception(self, *_args):
            pass

    monkeypatch.setattr(service, "_load_settings", lambda: {
        "enabled": True,
        "autostart": False,
        "sensitivity": 7,
        "interval_seconds": 0.8,
    })
    monkeypatch.setattr(service, "set_startup_registration", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        service,
        "named_mutex_is_owned",
        lambda name: name == service.MAIN_INSTANCE_MUTEX and main_running.is_set(),
    )
    monkeypatch.setattr(
        service,
        "try_acquire_mutex",
        lambda _name: None if mic_owned.is_set() else _Lease(),
    )
    monitor = service.WakeMonitor(tmp_path, logger=_Logger())
    stream_index = []

    def open_stream(_callback):
        index = len(stream_index)
        stream_index.append(index)
        return _Stream(index)

    monkeypatch.setattr(monitor, "_open_stream", open_stream)
    thread = threading.Thread(target=monitor.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 2
    while monitor.status != "Paused — KAREN owns the microphone" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not stream_index

    # Unexpected KAREN exit releases its mutex; the service takes the mic.
    main_running.clear()
    assert opened.get(timeout=2) == 0

    # Launching KAREN makes the service close its stream before the main app
    # can acquire the same microphone lease.
    main_running.set()
    assert closed.get(timeout=2) == 0
    assert not mic_owned.is_set()
    main_lease = service.try_acquire_mutex(service.MICROPHONE_MUTEX)
    assert main_lease is not None
    with main_lease:
        assert mic_owned.is_set()
    assert not mic_owned.is_set()

    # A second unexpected main-process exit returns ownership to the service.
    main_running.clear()
    assert opened.get(timeout=2) == 1
    monitor.stop()
    assert closed.get(timeout=2) == 1
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_disabling_wake_closes_stream_and_keeps_microphone_idle(monkeypatch, tmp_path):
    settings = {
        "enabled": True,
        "autostart": False,
        "sensitivity": 7,
        "interval_seconds": 0.8,
    }
    opened = queue.Queue()
    closed = queue.Queue()

    class _Lease:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

    class _Stream:
        def __enter__(self):
            opened.put(True)
            return self

        def __exit__(self, *_args):
            closed.put(True)

    class _Logger:
        def warning(self, *_args):
            pass

        def exception(self, *_args):
            pass

    monkeypatch.setattr(service, "_load_settings", lambda: dict(settings))
    monkeypatch.setattr(service, "set_startup_registration", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service, "named_mutex_is_owned", lambda _name: False)
    monkeypatch.setattr(service, "try_acquire_mutex", lambda _name: _Lease())
    monitor = service.WakeMonitor(tmp_path, logger=_Logger())
    monkeypatch.setattr(monitor, "_open_stream", lambda _callback: _Stream())

    thread = threading.Thread(target=monitor.run, daemon=True)
    thread.start()
    assert opened.get(timeout=2)
    settings["enabled"] = False
    assert closed.get(timeout=2)

    deadline = time.monotonic() + 2
    while monitor.status != "Disabled — microphone idle" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert monitor.status == "Disabled — microphone idle"
    with pytest.raises(queue.Empty):
        opened.get(timeout=0.25)

    monitor.stop()
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_main_mutex_handoff_releases_service_stream_before_main_acquires(monkeypatch, tmp_path):
    main_running = threading.Event()
    stream_open = threading.Event()
    stream_closed = threading.Event()
    mic_owned = threading.Event()

    class _Lease:
        def __enter__(self):
            mic_owned.set()
            return self

        def __exit__(self, *_args):
            mic_owned.clear()

        def release(self):
            mic_owned.clear()

    class _Stream:
        def __enter__(self):
            stream_open.set()
            return self

        def __exit__(self, *_args):
            stream_closed.set()

    class _Logger:
        def warning(self, *_args):
            pass

        def exception(self, *_args):
            pass

    monkeypatch.setattr(service, "_load_settings", lambda: {
        "enabled": True,
        "autostart": False,
        "sensitivity": 7,
        "interval_seconds": 0.8,
    })
    monkeypatch.setattr(service, "set_startup_registration", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        service,
        "named_mutex_is_owned",
        lambda name: name == service.MAIN_INSTANCE_MUTEX and main_running.is_set(),
    )
    monkeypatch.setattr(
        service,
        "try_acquire_mutex",
        lambda _name: None if mic_owned.is_set() else _Lease(),
    )
    monitor = service.WakeMonitor(tmp_path, logger=_Logger())
    monkeypatch.setattr(monitor, "_open_stream", lambda _callback: _Stream())

    thread = threading.Thread(target=monitor.run, daemon=True)
    thread.start()
    assert stream_open.wait(2)
    main_running.set()
    assert stream_closed.wait(2)

    # The main listener can acquire ownership only after the service's stream
    # context has closed and released its lease.
    main_lease = service.try_acquire_mutex(service.MICROPHONE_MUTEX)
    assert main_lease is not None
    main_lease.release()

    monitor.stop()
    thread.join(timeout=2)
    assert not thread.is_alive()


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows named mutex required")
def test_microphone_mutex_allows_only_one_process_owner():
    name = rf"Local\KAREN.Test.{uuid.uuid4().hex}"
    first = wake_service.try_acquire_mutex(name)
    assert first is not None
    try:
        other_thread_result = []
        other_thread = threading.Thread(
            target=lambda: other_thread_result.append(
                wake_service.try_acquire_mutex(name)
            )
        )
        other_thread.start()
        other_thread.join(timeout=2)
        assert other_thread_result == [None]
    finally:
        first.release()

    second = wake_service.try_acquire_mutex(name)
    assert second is not None
    second.release()
