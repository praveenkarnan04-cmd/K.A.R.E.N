"""Visible Windows tray service that listens for double claps while KAREN is closed."""
from __future__ import annotations

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.clap_wake import DoubleClapWakeDetector
from core.wake_service import (
    MAIN_INSTANCE_MUTEX,
    MICROPHONE_MUTEX,
    PROJECT_ROOT,
    SERVICE_INSTANCE_MUTEX,
    launch_or_restore_main,
    named_mutex_is_owned,
    restore_main_window,
    set_startup_registration,
    try_acquire_mutex,
)


def _logger(project_root: Path) -> logging.Logger:
    path = Path.home() / "AppData" / "Local" / "KAREN" / "background-wake.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("karen.background_wake")
    if not logger.handlers:
        handler = RotatingFileHandler(
            path, maxBytes=1_000_000, backupCount=1, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def _load_settings() -> dict:
    from memory.config_manager import get_plugin_config

    return get_plugin_config("double_clap_wake")


class WakeMonitor:
    """Owns the service microphone stream and yields it to the main app."""

    def __init__(self, project_root: Path = PROJECT_ROOT, logger=None):
        self.project_root = Path(project_root).resolve()
        self.logger = logger or _logger(self.project_root)
        self.stop_event = threading.Event()
        self._status_lock = threading.Lock()
        self._status = "Starting"
        self._startup_pair = None

    @property
    def status(self) -> str:
        with self._status_lock:
            return self._status

    def _set_status(self, message: str) -> None:
        with self._status_lock:
            self._status = message

    def stop(self) -> None:
        self.stop_event.set()

    def _sync_startup(self, enabled: bool, autostart: bool) -> None:
        pair = (bool(enabled), bool(enabled and autostart))
        if pair == self._startup_pair:
            return
        set_startup_registration(pair[1], project_root=self.project_root)
        self._startup_pair = pair

    def _open_stream(self, callback):
        import sounddevice as sd
        from memory.config_manager import get_input_device
        from core import audio_devices

        device_name = get_input_device()
        device = audio_devices.resolve(device_name, "input")
        try:
            return sd.InputStream(
                samplerate=16000,
                channels=1,
                dtype="int16",
                blocksize=1024,
                device=device,
                callback=callback,
            )
        except Exception as exc:
            if device is None:
                raise
            self.logger.warning(
                "Saved microphone %r could not be opened; using system default: %s",
                device_name, exc,
            )
            return sd.InputStream(
                samplerate=16000,
                channels=1,
                dtype="int16",
                blocksize=1024,
                device=None,
                callback=callback,
            )

    def run(self) -> None:
        backoff = 1.0

        while not self.stop_event.is_set():
            try:
                settings = _load_settings()
                enabled = bool(settings.get("enabled", True))
                autostart = bool(settings.get("autostart", False))
                launch_when_closed = bool(
                    settings.get("launch_when_closed", False)
                )
                self._sync_startup(
                    enabled, autostart and launch_when_closed
                )
            except Exception:
                self.logger.exception("Could not read or synchronize wake settings")
                self._set_status("Settings unavailable — microphone idle")
                self.stop_event.wait(2.0)
                continue

            if not enabled:
                self._set_status("Disabled — microphone idle")
                self.stop_event.wait(0.5)
                continue

            if named_mutex_is_owned(MAIN_INSTANCE_MUTEX):
                self._set_status("Paused — KAREN owns the microphone")
                self.stop_event.wait(0.25)
                continue

            lease = try_acquire_mutex(MICROPHONE_MUTEX)
            if lease is None:
                self._set_status("Waiting for microphone handoff")
                self.stop_event.wait(0.15)
                continue

            clap_event = threading.Event()
            # Each listening session needs a detector bound to that session's
            # event. Reusing the detector would leave its callback pointing at
            # the already-consumed event from the first clap cycle.
            detector = DoubleClapWakeDetector(clap_event.set, enabled=True)
            detector.configure(
                enabled=True,
                sensitivity=settings.get("sensitivity", 7),
                interval=settings.get("interval_seconds", 0.5),
            )
            last_settings = (
                bool(settings.get("enabled", True)),
                str(settings.get("sensitivity", 7)),
                str(settings.get("interval_seconds", 0.5)),
                launch_when_closed,
            )

            def callback(indata, _frames, _time_info, status):
                if status:
                    self.logger.warning("Audio input status: %s", status)
                try:
                    if detector.process_frame(indata):
                        self.logger.info("Double-clap detector confirmed a pair")
                except Exception:
                    self.logger.exception("Double-clap audio processing failed")

            should_retry = False
            try:
                with lease:
                    # The main process may have started between our first check
                    # and acquiring the microphone mutex.
                    if named_mutex_is_owned(MAIN_INSTANCE_MUTEX):
                        self._set_status("Paused — KAREN owns the microphone")
                        continue

                    stream = self._open_stream(callback)
                    with stream:
                        self._set_status("Listening for double claps")
                        backoff = 1.0
                        while not self.stop_event.is_set():
                            if clap_event.wait(0.05):
                                break
                            if self.stop_event.is_set():
                                break
                            if named_mutex_is_owned(MAIN_INSTANCE_MUTEX):
                                self._set_status("Handing microphone to KAREN")
                                break
                            try:
                                current = _load_settings()
                                current_launch_when_closed = bool(
                                    current.get("launch_when_closed", False)
                                )
                                self._sync_startup(
                                    bool(current.get("enabled", True)),
                                    bool(current.get("autostart", False))
                                    and current_launch_when_closed,
                                )
                                current_enabled = bool(current.get("enabled", True))
                                current_settings = (
                                    current_enabled,
                                    str(current.get("sensitivity", 7)),
                                    str(current.get("interval_seconds", 0.5)),
                                    current_launch_when_closed,
                                )
                                if current_settings != last_settings:
                                    detector.configure(
                                        enabled=current_enabled,
                                        sensitivity=current.get("sensitivity", 7),
                                        interval=current.get("interval_seconds", 0.5),
                                    )
                                    last_settings = current_settings
                                if not current_enabled:
                                    self._set_status("Disabled — microphone idle")
                                    break
                            except Exception:
                                self.logger.exception("Could not refresh wake settings")
                                self._set_status("Settings unavailable — microphone idle")
                                break
            except Exception:
                self.logger.exception("Microphone stream failed")
                self._set_status("Microphone unavailable — retrying")
                should_retry = True

            if detector is not None:
                detector.reset()

            if clap_event.is_set() and not self.stop_event.is_set():
                try:
                    current = _load_settings()
                    if not bool(current.get("launch_when_closed", False)):
                        self.logger.info(
                            "Double clap ignored while KAREN is closed; "
                            "manual launch is required"
                        )
                        self._set_status("Clap ignored — open KAREN manually")
                    elif named_mutex_is_owned(MAIN_INSTANCE_MUTEX):
                        self.logger.info("Double clap detected; restoring KAREN")
                        restore_main_window(self.project_root)
                    else:
                        self.logger.info("Double clap detected; launching KAREN")
                        launch_or_restore_main(self.project_root)
                except Exception:
                    self.logger.exception("Could not open or restore KAREN")
                    self._set_status("Could not launch KAREN — retrying")
                    should_retry = True
                self.stop_event.wait(0.6)

            if should_retry:
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2.0, 20.0)


def run_service(project_root: Path = PROJECT_ROOT) -> int:
    if os.name != "nt":
        return 2

    root = Path(project_root).resolve()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    logger = _logger(root)
    service_lease = try_acquire_mutex(SERVICE_INSTANCE_MUTEX)
    if service_lease is None:
        return 0

    try:
        from PyQt6.QtCore import QTimer
        from PyQt6.QtGui import QAction, QIcon
        from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
        from memory.config_manager import get_plugin_config, save_plugin_config

        app = QApplication([])
        app.setQuitOnLastWindowClosed(False)
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.error("Windows system tray is unavailable; microphone monitoring not started")
            return 3

        icon_path = root / "config" / "karen.ico"
        icon = QIcon(str(icon_path)) if icon_path.is_file() else QIcon()
        tray = QSystemTrayIcon(icon)
        tray.setToolTip("KAREN Wake: Starting")

        menu = QMenu()
        status_action = QAction("Status: Starting", menu)
        status_action.setEnabled(False)
        menu.addAction(status_action)
        menu.addSeparator()

        open_action = QAction("Open KAREN", menu)
        open_action.triggered.connect(lambda: launch_or_restore_main(root))
        menu.addAction(open_action)

        def toggle_wake():
            if named_mutex_is_owned(MAIN_INSTANCE_MUTEX):
                launch_or_restore_main(root)
                return
            try:
                settings = get_plugin_config("double_clap_wake")
                enabled = not bool(settings.get("enabled", True))
                save_plugin_config("double_clap_wake", {"enabled": enabled})
                set_startup_registration(
                    enabled
                    and bool(settings.get("autostart", False))
                    and bool(settings.get("launch_when_closed", False)),
                    project_root=root,
                )
            except Exception:
                logger.exception("Could not change double-clap wake setting")

        toggle_action = QAction(menu)
        toggle_action.triggered.connect(toggle_wake)
        menu.addAction(toggle_action)

        def exit_service():
            if named_mutex_is_owned(MAIN_INSTANCE_MUTEX):
                launch_or_restore_main(root)
                return
            try:
                save_plugin_config(
                    "double_clap_wake", {"enabled": False, "autostart": False}
                )
                set_startup_registration(False, project_root=root)
            except Exception:
                logger.exception("Could not disable the wake service before exit")
            app.quit()

        quit_action = QAction("Disable and exit wake service", menu)
        quit_action.triggered.connect(exit_service)
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.show()

        worker = WakeMonitor(root, logger=logger)
        timer = QTimer()

        def refresh_status():
            status = worker.status
            status_action.setText(f"Status: {status}")
            try:
                enabled = bool(get_plugin_config("double_clap_wake").get("enabled", True))
            except Exception:
                enabled = False
            main_active = named_mutex_is_owned(MAIN_INSTANCE_MUTEX)
            toggle_action.setEnabled(not main_active)
            toggle_action.setText(
                "Change wake setting in KAREN"
                if main_active
                else "Disable double-clap wake"
                if enabled
                else "Enable double-clap wake"
            )
            quit_action.setEnabled(not main_active)
            if main_active:
                quit_action.setText("Use KAREN's tray to exit or disable wake")
            else:
                quit_action.setText("Disable and exit wake service")
            tray.setToolTip(f"KAREN Wake: {status}"[:127])

        timer.timeout.connect(refresh_status)
        timer.start(500)
        refresh_status()
        app.aboutToQuit.connect(worker.stop)
        monitor_thread = threading.Thread(
            target=worker.run, daemon=True, name="karen-wake-monitor"
        )
        monitor_thread.start()
        result = app.exec()
        worker.stop()
        monitor_thread.join(timeout=3.0)
        if monitor_thread.is_alive():
            logger.error("Wake monitor did not stop within 3 seconds")
        tray.hide()
        return int(result)
    except Exception:
        logger.exception("Background wake service failed")
        return 1
    finally:
        service_lease.release()


if __name__ == "__main__":
    raise SystemExit(run_service())
