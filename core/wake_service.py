"""Windows startup, single-instance, and microphone handoff helpers."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SERVICE_SCRIPT = Path(__file__).resolve().parent / "background_wake_service.py"
MAIN_SCRIPT = PROJECT_ROOT / "main.py"

MAIN_INSTANCE_MUTEX = r"Local\KAREN.Main.Instance.v1"
MICROPHONE_MUTEX = r"Local\KAREN.Microphone.Owner.v1"
SERVICE_INSTANCE_MUTEX = r"Local\KAREN.WakeService.Instance.v1"
SERVICE_LAUNCH_MUTEX = r"Local\KAREN.WakeService.Launch.v1"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "KARENBackgroundWake"

_WAIT_OBJECT_0 = 0x00000000
_WAIT_ABANDONED = 0x00000080
_WAIT_TIMEOUT = 0x00000102
_SYNCHRONIZE = 0x00100000
_MUTEX_MODIFY_STATE = 0x00000001


def _kernel32():
    if os.name != "nt":
        raise OSError("KAREN background wake requires Windows.")
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    api.CreateMutexW.restype = ctypes.c_void_p
    api.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    api.OpenMutexW.restype = ctypes.c_void_p
    api.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    api.WaitForSingleObject.restype = ctypes.c_uint32
    api.ReleaseMutex.argtypes = [ctypes.c_void_p]
    api.ReleaseMutex.restype = ctypes.c_int
    api.CloseHandle.argtypes = [ctypes.c_void_p]
    api.CloseHandle.restype = ctypes.c_int
    return api


class MutexLease:
    """Own a named Windows mutex until released or the process exits."""

    def __init__(self, handle, api=None, owned: bool = True):
        self._handle = handle
        self._api = api
        self._owned = owned

    def release(self) -> None:
        if self._handle is None:
            return
        if self._owned:
            self._api.ReleaseMutex(self._handle)
            self._owned = False
        self._api.CloseHandle(self._handle)
        self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.release()


class _NoopLease:
    def release(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.release()


def try_acquire_mutex(name: str):
    """Acquire a named mutex without waiting; return None when another process owns it."""
    if os.name != "nt":
        return _NoopLease()
    api = _kernel32()
    handle = api.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    result = api.WaitForSingleObject(handle, 0)
    if result in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
        return MutexLease(handle, api)
    api.CloseHandle(handle)
    if result == _WAIT_TIMEOUT:
        return None
    raise ctypes.WinError(ctypes.get_last_error())


def named_mutex_is_owned(name: str) -> bool:
    """Check another process's mutex ownership without leaving it acquired."""
    if os.name != "nt":
        return False
    api = _kernel32()
    handle = api.OpenMutexW(_SYNCHRONIZE | _MUTEX_MODIFY_STATE, False, name)
    if not handle:
        return False
    try:
        result = api.WaitForSingleObject(handle, 0)
        if result == _WAIT_TIMEOUT:
            return True
        if result in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
            api.ReleaseMutex(handle)
            return False
        return False
    finally:
        api.CloseHandle(handle)


def startup_command(project_root: Path = PROJECT_ROOT, executable: str | None = None) -> str:
    """Build the quoted per-user login command for the wake-service script."""
    root = Path(project_root).resolve()
    if executable is None:
        candidate = Path(sys.executable).with_name("pythonw.exe")
        executable = str(candidate if candidate.is_file() else Path(sys.executable))
    return subprocess.list2cmdline(
        [str(executable), str(root / "core" / "background_wake_service.py")]
    )


def set_startup_registration(
    enabled: bool,
    *,
    project_root: Path = PROJECT_ROOT,
    registry=None,
    executable: str | None = None,
) -> None:
    """Create or remove the current user's Windows Run entry (no elevation)."""
    if os.name != "nt" and registry is None:
        raise OSError("Automatic wake-service startup is available on Windows only.")
    if registry is None:
        import winreg as registry

    key = registry.CreateKeyEx(
        registry.HKEY_CURRENT_USER,
        RUN_KEY,
        0,
        registry.KEY_SET_VALUE | registry.KEY_QUERY_VALUE,
    )
    try:
        if enabled:
            command = startup_command(project_root, executable)
            try:
                existing = registry.QueryValueEx(key, RUN_VALUE)[0]
            except FileNotFoundError:
                existing = None
            if existing != command:
                registry.SetValueEx(key, RUN_VALUE, 0, registry.REG_SZ, command)
        else:
            try:
                registry.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass
    finally:
        registry.CloseKey(key)


def startup_is_registered(*, registry=None) -> bool:
    if os.name != "nt" and registry is None:
        return False
    if registry is None:
        import winreg as registry
    try:
        key = registry.OpenKey(
            registry.HKEY_CURRENT_USER, RUN_KEY, 0, registry.KEY_QUERY_VALUE
        )
    except FileNotFoundError:
        return False
    try:
        registry.QueryValueEx(key, RUN_VALUE)
        return True
    except FileNotFoundError:
        return False
    finally:
        registry.CloseKey(key)


def _pythonw_executable() -> Path:
    current = Path(sys.executable)
    candidate = current.with_name("pythonw.exe")
    return candidate if candidate.is_file() else current


def _launch_log(project_root: Path) -> Path:
    log_path = Path.home() / "AppData" / "Local" / "KAREN" / "background-wake.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and log_path.stat().st_size > 1_000_000:
        old = log_path.with_suffix(".log.1")
        if old.exists():
            old.unlink()
        log_path.replace(old)
    return log_path


def ensure_service_running(project_root: Path = PROJECT_ROOT) -> bool:
    """Start one visible tray service if none currently owns its singleton mutex."""
    if os.name != "nt":
        return False
    if named_mutex_is_owned(SERVICE_INSTANCE_MUTEX):
        return False
    launch_lease = try_acquire_mutex(SERVICE_LAUNCH_MUTEX)
    if launch_lease is None:
        return False
    try:
        if named_mutex_is_owned(SERVICE_INSTANCE_MUTEX):
            return False
        root = Path(project_root).resolve()
        log_path = _launch_log(root)
        with log_path.open("ab") as log:
            subprocess.Popen(
                [str(_pythonw_executable()), str(root / "core" / "background_wake_service.py")],
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                close_fds=True,
            )
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            if named_mutex_is_owned(SERVICE_INSTANCE_MUTEX):
                break
            time.sleep(0.05)
        return True
    finally:
        launch_lease.release()


def apply_background_wake_settings(
    enabled: bool,
    autostart: bool = False,
    project_root: Path = PROJECT_ROOT,
    launch_when_closed: bool = False,
) -> None:
    """Synchronize opt-in settings, startup registration, and the service process."""
    if os.name != "nt":
        return
    set_startup_registration(
        bool(enabled and autostart and launch_when_closed),
        project_root=project_root,
    )
    if enabled and launch_when_closed:
        ensure_service_running(project_root)


def _find_main_pid(project_root: Path = PROJECT_ROOT) -> int | None:
    try:
        import psutil
    except ImportError:
        return None
    target = str((Path(project_root).resolve() / "main.py")).casefold()
    for process in psutil.process_iter(("pid", "cmdline", "cwd")):
        try:
            args = process.info.get("cmdline") or []
            process_cwd = Path(process.info.get("cwd") or project_root)
            for arg in args:
                try:
                    candidate = Path(str(arg))
                    if not candidate.is_absolute():
                        candidate = process_cwd / candidate
                    if str(candidate.resolve()).casefold() == target:
                        return int(process.info["pid"])
                except (OSError, RuntimeError, ValueError):
                    continue
        except (psutil.Error, OSError, TypeError, ValueError):
            continue
    return None


def restore_main_window(project_root: Path = PROJECT_ROOT) -> bool:
    """Raise and maximize the existing KAREN top-level window on Windows."""
    if os.name != "nt":
        return False
    pid = _find_main_pid(project_root)
    if pid is None:
        return False

    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    found = []

    def visit(hwnd, _lparam):
        window_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value == pid:
            user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE also restores a minimized window.
            user32.SetForegroundWindow(hwnd)
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(enum_proc(visit), 0)
    return bool(found)


def launch_main_process(project_root: Path = PROJECT_ROOT) -> None:
    if os.name != "nt":
        raise OSError("KAREN background launch is supported on Windows only.")
    root = Path(project_root).resolve()
    log_path = _launch_log(root)
    with log_path.open("ab") as log:
        subprocess.Popen(
            [str(_pythonw_executable()), str(root / "main.py")],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
        )


def launch_or_restore_main(project_root: Path = PROJECT_ROOT) -> bool:
    """Restore a running KAREN instance or start exactly one new process."""
    if named_mutex_is_owned(MAIN_INSTANCE_MUTEX):
        restore_main_window(project_root)
        return False
    launch_main_process(project_root)
    return True
