"""Small, persistent helpers for KAREN's greetings and daily briefing."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def greeting_for(now: datetime | None = None) -> str:
    """Return KAREN's fixed startup greeting."""
    return "wellcome home ,boss. karen at your service...."


def is_morning_briefing_request(text: str) -> bool:
    """Recognize direct briefing requests so they count against today's auto-run."""
    words = re.sub(r"[^\w\s]", " ", str(text or "").casefold())
    words = " ".join(words.split())
    words = re.sub(r"^(?:karen|jarvis)\s+", "", words)
    return bool(re.fullmatch(
        r"(?:please\s+)?(?:(?:can|could|would)\s+you\s+)?"
        r"(?:(?:give|prepare|start|run|read|show|deliver)\s+"
        r"(?:me\s+)?(?:(?:my|a|the)\s+)?(?:morning\s+)?briefing|"
        r"(?:morning\s+)?briefing)(?:\s+please)?",
        words,
    ))


class DailyBriefingTracker:
    """Persist the date of the last automatic or explicitly requested briefing."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else (
            Path.home() / ".karen" / "state" / "daily_briefing.json"
        )
        self._lock = threading.Lock()

    @staticmethod
    def _day(now: datetime | None = None) -> str:
        return (now or datetime.now().astimezone()).date().isoformat()

    def delivered_today(self, now: datetime | None = None) -> bool:
        day = self._day(now)
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return False
            if not isinstance(data, dict):
                raise ValueError("daily briefing state is not a JSON object")
            return data.get("delivered_date") == day

    def mark_delivered(self, now: datetime | None = None) -> None:
        payload = json.dumps({"delivered_date": self._day(now)}, indent=2)
        temp_path = None
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=self.path.parent,
                    prefix=self.path.name + ".", suffix=".tmp", delete=False,
                ) as temp:
                    temp_path = Path(temp.name)
                    temp.write(payload)
                    temp.flush()
                    os.fsync(temp.fileno())
                os.replace(temp_path, self.path)
            except Exception:
                if temp_path is not None:
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                raise


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def home_assistant_state(settings: dict) -> str:
    """Read one configured Home Assistant person/device_tracker state.

    Redirects are rejected so a configured endpoint cannot forward its bearer
    token to another host.
    """
    settings = settings if isinstance(settings, dict) else {}
    base_url = str(settings.get("base_url") or "").strip().rstrip("/")
    token = str(settings.get("access_token") or "").strip()
    entity_id = str(settings.get("entity_id") or "").strip()
    parsed = urlsplit(base_url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("set a valid Home Assistant HTTP(S) URL")
    if not token:
        raise ValueError("set a Home Assistant long-lived access token")
    if not re.fullmatch(r"[A-Za-z0-9_]+\.[A-Za-z0-9_]+", entity_id):
        raise ValueError("set a valid Home Assistant entity ID")

    request = Request(
        f"{base_url}/api/states/{entity_id}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"Home Assistant returned HTTP {exc.code}") from None
    except URLError as exc:
        raise RuntimeError(f"Home Assistant request failed: {exc.reason}") from None
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Home Assistant returned invalid state data: {exc}") from None

    if not isinstance(payload, dict) or not str(payload.get("state") or "").strip():
        raise RuntimeError("Home Assistant returned no entity state")
    state = str(payload["state"]).strip()
    if state.casefold() in {"unknown", "unavailable"}:
        raise RuntimeError("Home Assistant entity state is unavailable")
    return state


def is_home_state(state: str | None, home_state: str = "home") -> bool:
    expected = " ".join(str(home_state or "home").split()).casefold()
    actual = " ".join(str(state or "").split()).casefold()
    return bool(expected and actual == expected and actual not in {"unknown", "unavailable"})


def entered_home(previous: str | None, current: str | None,
                 home_state: str = "home") -> bool:
    """Only a confirmed away-to-home transition is an arrival."""
    return (previous is not None and current is not None
            and not is_home_state(previous, home_state)
            and is_home_state(current, home_state))
