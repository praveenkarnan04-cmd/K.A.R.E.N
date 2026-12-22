
import json
import threading
from pathlib import Path
from datetime import datetime, timezone

DATA_DIR = Path(__file__).resolve().parent
REGISTRY_FILE = DATA_DIR / "devices.json"

_lock = threading.Lock()


def _load():
    if not REGISTRY_FILE.exists():
        return {"devices": []}

    try:
        with REGISTRY_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, dict) and isinstance(data.get("devices"), list):
            return data

    except (OSError, json.JSONDecodeError):
        pass

    return {"devices": []}


def list_devices():
    with _lock:
        return list(_load()["devices"])


def register_device(device_id, name, device_type):
    device_id = str(device_id).strip()
    name = str(name).strip()
    device_type = str(device_type).strip().lower()

    if not device_id or len(device_id) > 80:
        return False, "Invalid device ID."

    if not name or len(name) > 80:
        return False, "Invalid device name."

    if device_type not in {"windows", "android", "smart_home"}:
        return False, "Unsupported device type."

    with _lock:
        data = _load()
        devices = data["devices"]

        if any(d.get("device_id") == device_id for d in devices):
            return False, "That device is already registered."

        devices.append({
            "device_id": device_id,
            "name": name,
            "device_type": device_type,
            "status": "registered",
            "registered_at": datetime.now(timezone.utc).isoformat()
        })

        REGISTRY_FILE.parent.mkdir(parents=True, exist_ok=True)

        temporary = REGISTRY_FILE.with_suffix(".tmp")

        with temporary.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        temporary.replace(REGISTRY_FILE)

    return True, f"{name} registered successfully."


def remove_device(device_id):
    with _lock:
        data = _load()
        original = len(data["devices"])

        data["devices"] = [
            d for d in data["devices"]
            if d.get("device_id") != device_id
        ]

        if len(data["devices"]) == original:
            return False, "Device not found."

        REGISTRY_FILE.parent.mkdir(parents=True, exist_ok=True)

        temporary = REGISTRY_FILE.with_suffix(".tmp")

        with temporary.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        temporary.replace(REGISTRY_FILE)

    return True, "Device removed."
