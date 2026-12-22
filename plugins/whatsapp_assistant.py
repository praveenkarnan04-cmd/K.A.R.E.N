"""Supported, manual WhatsApp links for KAREN's personal-account workflow."""
from __future__ import annotations

import re
import threading
import webbrowser
from urllib.parse import quote


_WEB_URL = "https://web.whatsapp.com/"

PLUGIN = {
    "name": "whatsapp_assistant",
    "description": (
        "Use for WhatsApp status, opening WhatsApp, preparing a personal-account "
        "message or reply, preparing a voice-message audio file, and WhatsApp "
        "call/Busy Mode requests. The supported "
        "personal-account path only opens official WhatsApp Web or a wa.me draft; "
        "the user must review and press Send. It cannot inspect contacts, chats, "
        "login state, messages, call state, or call audio, and it cannot send voice "
        "notes as WhatsApp voice notes, place or answer calls, or monitor incoming "
        "calls. Voice audio preparation is available only when KAREN's local "
        "Pipeline TTS is active, and must be attached and sent manually. Busy Mode "
        "is only a local notification-only preference; it does not monitor calls. "
        "Never claim a message was sent, a call was started/connected, or a call "
        "was handled. The separate send_message WhatsApp path is experimental "
        "desktop automation; use it only for an explicit send request and never "
        "describe it as an official WhatsApp integration."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": [
                    "open",
                    "reconnect",
                    "status",
                    "search_contacts",
                    "read_messages",
                    "prepare_message",
                    "reply",
                    "prepare_voice_message",
                    "send_voice_message",
                    "call",
                    "incoming_call",
                    "answer_call",
                    "decline_call",
                    "busy_mode",
                ],
                "description": "WhatsApp operation to perform or explain.",
            },
            "phone_number": {
                "type": "STRING",
                "description": (
                    "Recipient's international phone number (E.164, e.g. +14155550123). "
                    "KAREN cannot resolve names from the personal contacts list."
                ),
            },
            "message": {
                "type": "STRING",
                "description": "Exact message text to place in the WhatsApp draft.",
            },
            "recipient": {
                "type": "STRING",
                "description": (
                    "Recipient name or number for a prepared voice-message file. "
                    "KAREN does not resolve or send to personal contacts."
                ),
            },
            "enabled": {
                "type": "BOOLEAN",
                "description": (
                    "For busy_mode only: true to enable the local notification-only "
                    "preference, false to disable it."
                ),
            },
        },
        "required": ["action"],
    },
    "tier": "core",
}

PLUGIN_SETTINGS = {
    "namespace": "whatsapp_assistant",
    "title": "WHATSAPP",
    "fields": [
        {
            "key": "allow_experimental_desktop_sending",
            "label": "Allow experimental desktop sending",
            "type": "toggle",
            "default": True,
            "placeholder": (
                "Compatibility default; uses UI automation and may be unverified"
            ),
        },
        {
            "key": "busy_mode_enabled",
            "label": "Busy Mode (notification-only preference)",
            "type": "toggle",
            "default": False,
            "placeholder": (
                "KAREN cannot monitor personal WhatsApp calls; keep WhatsApp/Windows notifications on"
            ),
        },
    ],
}


def _phone_digits(phone_number: str) -> str | None:
    value = str(phone_number or "").strip()
    compact = re.sub(r"[\s().-]", "", value)
    if compact.startswith("00"):
        compact = "+" + compact[2:]
    if not re.fullmatch(r"\+?[1-9][0-9]{6,14}", compact):
        return None
    return compact.lstrip("+")


def _chat_url(phone_number: str, message: str | None = None) -> str:
    digits = _phone_digits(phone_number)
    if not digits:
        raise ValueError("use an international number with country code, such as +14155550123")
    url = f"https://wa.me/{digits}"
    if message is not None:
        url += f"?text={quote(message, safe='')}"
    return url


def _show_status(player, text: str) -> None:
    if player is None:
        return
    try:
        player.show_content("WHATSAPP — MANUAL MODE", text)
    except Exception as exc:
        print(f"[WhatsApp] Could not update the status panel: {type(exc).__name__}: {exc}")


def _open_url(url: str) -> bool:
    return bool(webbrowser.open(url, new=2))


def _prepare_voice_message(player, recipient: str, message: str) -> str:
    prepare = getattr(player, "prepare_whatsapp_voice", None)
    if not callable(prepare):
        result = (
            "Voice audio export is unavailable. The active Gemini Live voice cannot "
            "be saved as a file; switch to the Pipeline engine and configure TTS first."
        )
        _show_status(player, result)
        return result

    initial = (
        f"Preparing a voice-message audio file for {recipient}. It will not be sent; "
        "I will report when the file is ready."
    )
    _show_status(player, initial)

    def work() -> None:
        try:
            path = prepare(message)
            if not path:
                raise RuntimeError("the active TTS provider returned no audio file")
            result = (
                f"Prepared a WAV audio file for {recipient}: {path}. It has not been "
                "sent. In WhatsApp, open the intended conversation and attach this "
                "file manually; it may appear as an audio/document attachment, not "
                "a native voice note."
            )
            spoken = (
                "The WhatsApp audio file is ready. It was not sent; show the user "
                "the file location and tell them to attach it manually in WhatsApp."
            )
        except Exception as exc:
            result = (
                "Could not prepare the WhatsApp audio file. Nothing was sent. "
                f"Reason: {type(exc).__name__}: {exc}"
            )
            spoken = (
                "The WhatsApp audio file could not be prepared, and nothing was "
                "sent. Explain the reported error briefly."
            )
        _show_status(player, result)
        request_say = getattr(player, "request_say", None)
        if callable(request_say):
            try:
                request_say(spoken)
            except Exception as exc:
                print(
                    "[WhatsApp] Could not announce voice preparation result: "
                    f"{type(exc).__name__}: {exc}"
                )

    threading.Thread(
        target=work, daemon=True, name="whatsapp-voice-preparation"
    ).start()
    return initial


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        params = parameters if isinstance(parameters, dict) else {}
        action = str(params.get("action") or "status").strip().casefold()
        phone_number = str(params.get("phone_number") or "").strip()
        message = str(params.get("message") or "").strip()

        if action == "status":
            from memory.config_manager import get_plugin_config

            settings = get_plugin_config("whatsapp_assistant")
            experimental = bool(
                settings.get("allow_experimental_desktop_sending", True)
            )
            result = (
                "WhatsApp account and login status are not visible to KAREN. "
                "Official manual links are available. Experimental desktop sending is "
                f"{'enabled' if experimental else 'disabled'}. Reading chats, voice notes, "
                "calls, and automatic Busy Mode are unavailable."
            )
            _show_status(player, result)
            return result

        if action in ("open", "reconnect", "search_contacts", "read_messages"):
            if not _open_url(_WEB_URL):
                result = "Could not open official WhatsApp Web; no account status was checked."
            elif action == "reconnect":
                result = (
                    "Opened official WhatsApp Web. Sign in or scan its QR code there if "
                    "needed; KAREN cannot verify the session."
                )
            elif action == "search_contacts":
                result = (
                    "Opened official WhatsApp Web. Search for the contact there; KAREN "
                    "cannot read or search your personal contacts."
                )
            elif action == "read_messages":
                result = (
                    "Opened official WhatsApp Web. You can read and reply there; KAREN "
                    "cannot access private chat contents."
                )
            else:
                result = (
                    "Opened official WhatsApp Web. Account connection status is not "
                    "available to KAREN."
                )
            _show_status(player, result)
            return result

        if action in ("prepare_message", "reply"):
            if not phone_number:
                result = (
                    "I cannot look up personal contacts. Provide the recipient's "
                    "international phone number, or choose the contact directly in WhatsApp."
                )
                _show_status(player, result)
                return result
            digits = _phone_digits(phone_number)
            if not digits:
                result = (
                    "I cannot look up personal contacts. Provide the recipient's "
                    "international phone number, or choose the contact directly in WhatsApp."
                )
                _show_status(player, result)
                return result
            if not message:
                result = "No message text was provided; nothing was opened."
                _show_status(player, result)
                return result
            url = f"https://wa.me/{digits}?text={quote(message, safe='')}"
            if not _open_url(url):
                result = "Could not open the WhatsApp draft; no message was sent."
            else:
                result = (
                    f"Opened an official WhatsApp draft for a number ending in {digits[-4:]}. "
                    "The message is not sent; review the recipient and text in WhatsApp, "
                    "then press Send yourself."
                )
            _show_status(player, result)
            return result

        if action in ("prepare_voice_message", "send_voice_message"):
            recipient = str(params.get("recipient") or phone_number).strip()
            if not recipient:
                result = "Name the intended WhatsApp recipient; no audio was prepared."
                _show_status(player, result)
                return result
            if not message:
                result = "No voice-message text was provided; no audio was prepared."
                _show_status(player, result)
                return result
            if len(message) > 2000:
                result = "Voice-message text is too long to prepare; keep it under 2,000 characters."
                _show_status(player, result)
                return result
            return _prepare_voice_message(player, recipient, message)

        if action == "call":
            try:
                url = _chat_url(phone_number) if phone_number else _WEB_URL
            except ValueError as exc:
                result = f"No call was placed: {exc}."
                _show_status(player, result)
                return result
            if not _open_url(url):
                result = "Could not open WhatsApp; no call was started."
            else:
                result = (
                    "Opened WhatsApp only; no call was placed or connected. Select the "
                    "contact and start the call yourself."
                )
            _show_status(player, result)
            return result

        if action == "busy_mode":
            enabled = params.get("enabled", True)
            if not isinstance(enabled, bool):
                result = "Busy Mode needs an enabled true/false setting; no setting was changed."
                _show_status(player, result)
                return result
            from memory.config_manager import save_plugin_config

            save_plugin_config("whatsapp_assistant", {"busy_mode_enabled": enabled})
            state = "enabled" if enabled else "disabled"
            result = (
                f"Local Busy Mode preference {state}. KAREN cannot detect or monitor "
                "personal WhatsApp calls, so it cannot notify you about callers or "
                "assist them. Keep WhatsApp and Windows notifications enabled and "
                "check them directly. No call was answered or recorded."
            )
            _show_status(player, result)
            return result

        unsupported = {
            "incoming_call": (
                "KAREN cannot detect personal WhatsApp incoming or missed calls; no "
                "call event was detected because there is no supported call-event "
                "interface or background listener. Keep WhatsApp and Windows "
                "notifications enabled and check them directly."
            ),
            "answer_call": (
                "KAREN cannot answer WhatsApp calls or access their audio. No call was answered."
            ),
            "decline_call": (
                "KAREN cannot decline or control WhatsApp calls. No call state was changed."
            ),
            "busy_mode": (
                "WhatsApp Busy Mode automatic assistance is unavailable for personal "
                "accounts. KAREN did not enable auto-answer or speak to any caller."
            ),
        }
        result = unsupported.get(
            action, "Choose a supported WhatsApp action: open, status, or prepare_message."
        )
        _show_status(player, result)
        return result
    except Exception as exc:
        message_text = f"WhatsApp operation failed: {type(exc).__name__}: {exc}"
        print(f"[WhatsApp] {message_text}")
        return message_text
