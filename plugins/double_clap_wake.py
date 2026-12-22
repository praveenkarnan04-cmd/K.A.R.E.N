"""Settings and voice controls for double-clap wake activation."""
from __future__ import annotations

import os

PLUGIN = {
    "name": "double_clap_wake",
    "description": (
        "Check or enable/disable double-clap wake activation. On Windows, the "
        "visible background tray service can launch KAREN when it is closed."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["status", "enable", "disable"],
                "description": "Check the setting or enable/disable double-clap wake.",
            },
        },
        "required": ["action"],
    },
    "tier": "core",
}

PLUGIN_SETTINGS = {
    "namespace": "double_clap_wake",
    "title": "DOUBLE-CLAP WAKE",
    "fields": [
        {
            "key": "enabled",
            "label": "Double-clap wake",
            "type": "toggle",
            "default": True,
        },
        {
            "key": "autostart",
            "label": "Start wake listener at Windows login",
            "type": "toggle",
            "default": False,
        },
        {
            "key": "launch_when_closed",
            "label": "Allow double-clap to open KAREN when it is closed",
            "type": "toggle",
            "default": False,
        },
        {
            "key": "sensitivity",
            "label": "Sensitivity (1 = low, 10 = high)",
            "type": "choice",
            "options": [str(value) for value in range(1, 11)],
            "default": "7",
        },
        {
            "key": "interval_seconds",
            "label": "Maximum time between claps (seconds, 0.35–1.5)",
            "type": "text",
            "default": "0.5",
            "placeholder": "0.5",
        },
    ],
    "action": {
        "label": "APPLY & START WAKE SERVICE",
        "run": lambda values: _apply_settings(values),
    },
}


def _apply_settings(values: dict) -> tuple[bool, str]:
    try:
        from memory.config_manager import save_plugin_config
        from core.wake_service import apply_background_wake_settings

        values = dict(values or {})
        save_plugin_config("double_clap_wake", values)
        enabled = bool(values.get("enabled", True))
        autostart = bool(values.get("autostart", False))
        launch_when_closed = bool(values.get("launch_when_closed", False))
        apply_background_wake_settings(
            enabled, autostart, launch_when_closed=launch_when_closed
        )
        if os.name == "nt":
            return True, (
                "Wake listener will start at login and may open KAREN on a clap."
                if enabled and autostart and launch_when_closed
                else "Double-clap wake is available while KAREN is open."
                if enabled
                else "Wake service disabled; login startup removed."
            )
        return True, (
            "Double-clap wake is available while KAREN runs; background launch "
            "is Windows-only."
        )
    except Exception as exc:
        return False, f"Could not apply wake-service settings: {exc}"


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        from memory.config_manager import get_plugin_config, save_plugin_config
        from core.wake_service import apply_background_wake_settings

        action = str((parameters or {}).get("action") or "status").strip().lower()
        settings = get_plugin_config("double_clap_wake")
        if action in ("enable", "disable"):
            enabled = action == "enable"
            save_plugin_config("double_clap_wake", {"enabled": enabled})
            settings["enabled"] = enabled
            apply_background_wake_settings(
                enabled,
                bool(settings.get("autostart", False)),
                launch_when_closed=bool(settings.get("launch_when_closed", False)),
            )
            return (
                "Double-clap wake enabled."
                if enabled else "Double-clap wake disabled; login startup removed."
            )
        if action != "status":
            return "Choose status, enable, or disable."

        enabled = bool(settings.get("enabled", True))
        autostart = bool(settings.get("autostart", False))
        return (
            "Double-clap wake is enabled; the Windows background service starts "
            "at login."
            if enabled and autostart and os.name == "nt"
            else f"Double-clap wake is {'enabled' if enabled else 'disabled'}."
        )
    except Exception as exc:
        return f"Double-clap wake settings error: {type(exc).__name__}: {exc}"
