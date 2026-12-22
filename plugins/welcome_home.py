"""Opt-in Welcome Home mode, driven by a configured Home Assistant tracker."""
from __future__ import annotations

PLUGIN = {
    "name": "welcome_home",
    "description": (
        "Check or enable/disable Welcome Home mode. KAREN only announces an "
        "arrival after the configured Home Assistant person/device tracker "
        "changes from away to the configured home-zone state."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["status", "enable", "disable"],
                "description": "Check the setting or enable/disable Welcome Home mode.",
            },
        },
        "required": ["action"],
    },
    "tier": "core",
}

PLUGIN_SETTINGS = {
    "namespace": "welcome_home",
    "title": "WELCOME HOME",
    "fields": [
        {
            "key": "enabled",
            "label": "Welcome Home mode",
            "type": "toggle",
            "default": False,
        },
        {
            "key": "base_url",
            "label": "Home Assistant URL",
            "type": "text",
            "placeholder": "http://homeassistant.local:8123",
        },
        {
            "key": "access_token",
            "label": "Long-lived access token",
            "type": "password",
            "placeholder": "Stored in KAREN's local settings",
        },
        {
            "key": "entity_id",
            "label": "Person or device tracker entity",
            "type": "text",
            "placeholder": "person.boss",
        },
        {
            "key": "home_state",
            "label": "Home-zone state (usually home)",
            "type": "text",
            "default": "home",
            "placeholder": "home",
        },
    ],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        from memory.config_manager import get_plugin_config, save_plugin_config

        action = str((parameters or {}).get("action") or "status").strip().lower()
        settings = get_plugin_config("welcome_home")
        if action in ("enable", "disable"):
            enabled = action == "enable"
            save_plugin_config("welcome_home", {"enabled": enabled})
            return "Welcome Home mode enabled." if enabled else "Welcome Home mode disabled."
        if action != "status":
            return "Choose status, enable, or disable."

        configured = all(str(settings.get(key) or "").strip()
                         for key in ("base_url", "access_token", "entity_id"))
        enabled = bool(settings.get("enabled", False))
        return (
            f"Welcome Home mode is {'enabled' if enabled else 'disabled'}; "
            f"Home Assistant is {'configured' if configured else 'not configured'}."
        )
    except Exception as exc:
        return f"Welcome Home settings error: {type(exc).__name__}: {exc}"
