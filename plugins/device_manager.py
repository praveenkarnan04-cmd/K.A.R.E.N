
from device_network.registry import list_devices

PLUGIN = {
    "name": "device_manager",
    "description": (
        "Use this tool when the user asks Karen to show, list, "
        "or check devices registered in her device manager. "
        "This tool only displays registered devices. It does not "
        "connect to or control remote devices."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["list"],
                "description": "Use list to show registered devices."
            }
        },
        "required": ["action"]
    },
    "tier": "core"
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = str(parameters.get("action", "")).strip().lower()

        if action != "list":
            return "Unsupported device manager action."

        devices = list_devices()

        if not devices:
            return (
                "No devices are registered yet. "
                "The device manager is ready for setup."
            )

        lines = ["Registered devices:"]

        for device in devices:
            name = device.get("name", "Unknown")
            device_type = device.get("device_type", "Unknown")
            status = device.get("status", "Unknown")

            lines.append(
                f"{name} ({device_type}) - {status}"
            )

        result = "\n".join(lines)

        if player:
            try:
                player.write_log(f"KAREN: {result}")
            except Exception:
                pass

        return result

    except Exception as exc:
        return f"Device manager error: {type(exc).__name__}: {exc}"
