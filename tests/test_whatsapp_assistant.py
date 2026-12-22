import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from plugins import whatsapp_assistant


class WhatsAppAssistantTests(unittest.TestCase):
    def test_prepare_message_opens_official_draft_without_sending(self):
        player = Mock()
        with patch.object(whatsapp_assistant.webbrowser, "open", return_value=True) as opened:
            result = whatsapp_assistant.run(
                {
                    "action": "prepare_message",
                    "phone_number": "+1 (415) 555-0123",
                    "message": "I will arrive soon & bring coffee",
                },
                player=player,
            )

        opened.assert_called_once()
        url = opened.call_args.args[0]
        self.assertEqual(urlsplit(url).netloc, "wa.me")
        self.assertEqual(
            parse_qs(urlsplit(url).query)["text"],
            ["I will arrive soon & bring coffee"],
        )
        self.assertIn("not sent", result)
        player.show_content.assert_called_once()

    def test_contact_name_is_not_treated_as_a_resolved_contact(self):
        with patch.object(whatsapp_assistant.webbrowser, "open") as opened:
            result = whatsapp_assistant.run(
                {"action": "prepare_message", "phone_number": "Mom", "message": "Hi"}
            )
        opened.assert_not_called()
        self.assertIn("cannot look up personal contacts", result)

    def test_open_and_reconnect_use_only_the_official_web_page(self):
        for action in ("open", "reconnect"):
            with self.subTest(action=action):
                with patch.object(
                    whatsapp_assistant.webbrowser, "open", return_value=True
                ) as opened:
                    result = whatsapp_assistant.run({"action": action})
                opened.assert_called_once_with("https://web.whatsapp.com/", new=2)
                expected = (
                    "cannot verify" if action == "reconnect"
                    else "status is not available"
                )
                self.assertIn(expected, result.casefold())

    def test_call_and_busy_mode_never_claim_to_handle_calls(self):
        with patch.object(whatsapp_assistant.webbrowser, "open", return_value=True) as opened:
            result = whatsapp_assistant.run({"action": "call"})
        opened.assert_called_once()
        self.assertIn("no call was placed or connected", result)

        with (
            patch.object(whatsapp_assistant.webbrowser, "open") as opened,
            patch(
                "memory.config_manager.save_plugin_config"
            ) as save_config,
        ):
            result = whatsapp_assistant.run(
                {"action": "busy_mode", "enabled": True}
            )
        opened.assert_not_called()
        save_config.assert_called_once_with(
            "whatsapp_assistant", {"busy_mode_enabled": True}
        )
        self.assertIn("cannot detect or monitor", result)
        self.assertIn("No call was answered or recorded", result)

    def test_voice_message_prepares_audio_but_never_sends_it(self):
        class ImmediateThread:
            def __init__(self, target, **_kwargs):
                self.target = target

            def start(self):
                self.target()

        player = SimpleNamespace(
            prepare_whatsapp_voice=Mock(return_value="C:\\Music\\note.wav"),
            show_content=Mock(),
            request_say=Mock(),
        )
        with patch.object(
            whatsapp_assistant.threading, "Thread", ImmediateThread
        ):
            result = whatsapp_assistant.run(
                {
                    "action": "prepare_voice_message",
                    "recipient": "Amma",
                    "message": "I will come home late.",
                },
                player=player,
            )

        player.prepare_whatsapp_voice.assert_called_once_with(
            "I will come home late."
        )
        self.assertIn("will not be sent", result)
        self.assertIn("not been sent", player.show_content.call_args.args[1])
        self.assertIn("C:\\Music\\note.wav", player.show_content.call_args.args[1])
        player.request_say.assert_called_once()

    def test_voice_message_preparation_failure_is_reported_without_sending(self):
        class ImmediateThread:
            def __init__(self, target, **_kwargs):
                self.target = target

            def start(self):
                self.target()

        player = SimpleNamespace(
            prepare_whatsapp_voice=Mock(
                side_effect=RuntimeError("no local TTS provider")
            ),
            show_content=Mock(),
            request_say=Mock(),
        )
        with patch.object(
            whatsapp_assistant.threading, "Thread", ImmediateThread
        ):
            whatsapp_assistant.run(
                {
                    "action": "send_voice_message",
                    "recipient": "Amma",
                    "message": "I will come home late.",
                },
                player=player,
            )

        result = player.show_content.call_args.args[1]
        self.assertIn("Could not prepare", result)
        self.assertIn("Nothing was sent", result)
        self.assertIn("RuntimeError", result)

    def test_voice_audio_requires_the_active_pipeline_tts_callback(self):
        player = SimpleNamespace(show_content=Mock())
        result = whatsapp_assistant.run(
            {
                "action": "prepare_voice_message",
                "recipient": "Amma",
                "message": "I will come home late.",
            },
            player=player,
        )
        self.assertIn("Pipeline engine", result)
        player.show_content.assert_called_once()

    def test_busy_mode_disable_is_persisted_without_call_monitoring(self):
        with patch(
            "memory.config_manager.save_plugin_config"
        ) as save_config:
            result = whatsapp_assistant.run(
                {"action": "busy_mode", "enabled": False}
            )
        save_config.assert_called_once_with(
            "whatsapp_assistant", {"busy_mode_enabled": False}
        )
        self.assertIn("preference disabled", result)
        self.assertIn("cannot detect or monitor", result)

    def test_incoming_call_action_does_not_fake_detection(self):
        with patch.object(whatsapp_assistant.webbrowser, "open") as opened:
            result = whatsapp_assistant.run({"action": "incoming_call"})
        opened.assert_not_called()
        self.assertIn("no call event was detected", result)

    def test_voice_notes_and_incoming_call_controls_are_explicitly_unavailable(self):
        for action in (
            "incoming_call",
            "answer_call",
            "decline_call",
        ):
            with self.subTest(action=action):
                with patch.object(whatsapp_assistant.webbrowser, "open") as opened:
                    result = whatsapp_assistant.run({"action": action})
                opened.assert_not_called()
                self.assertIn("cannot", result.casefold())

    def test_status_panel_does_not_claim_to_know_login_state(self):
        player = Mock()
        with patch(
            "memory.config_manager.get_plugin_config",
            return_value={"allow_experimental_desktop_sending": False},
        ):
            result = whatsapp_assistant.run({"action": "status"}, player=player)
        self.assertIn("not visible", result)
        self.assertIn("disabled", result)
        player.show_content.assert_called_once()


class ExperimentalSendGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.action = importlib.import_module("actions.send_message")

    def test_whatsapp_direct_send_is_blocked_when_experimental_mode_is_off(self):
        with (
            patch.object(self.action, "_experimental_whatsapp_sending_enabled",
                         return_value=False),
            patch.object(self.action, "_PYAUTOGUI", True),
            patch.object(self.action.threading, "Thread") as thread,
        ):
            result = self.action.send_message(
                {
                    "receiver": "John",
                    "message_text": "I will arrive soon.",
                    "platform": "WhatsApp",
                }
            )

        self.assertTrue(result.startswith("status=failed "))
        self.assertIn("no message was sent", result)
        thread.assert_not_called()

    def test_existing_whatsapp_send_behavior_remains_enabled_by_default(self):
        with patch("memory.config_manager.get_plugin_config", return_value={}):
            self.assertTrue(
                self.action._experimental_whatsapp_sending_enabled()
            )

    def test_experimental_path_remains_available_after_opt_in(self):
        with (
            patch.object(self.action, "_experimental_whatsapp_sending_enabled",
                         return_value=True),
            patch.object(self.action, "_PYAUTOGUI", True),
            patch.object(self.action.threading, "Thread") as thread,
            patch("core.confirm.pending_title", return_value=""),
            patch(
                "core.confirm.request",
                return_value="[CONFIRMATION_PENDING]",
            ) as request,
            patch("builtins.print"),
        ):
            result = self.action.send_message(
                {
                    "receiver": "John",
                    "message_text": "I will arrive soon.",
                    "platform": "WhatsApp",
                }
            )

        self.assertEqual(result, "[CONFIRMATION_PENDING]")
        request.assert_called_once()
        self.assertIn("I will arrive soon.", request.call_args.kwargs["detail"])
        self.assertEqual(request.call_args.kwargs["title"], "Send WhatsApp text message")
        thread.assert_not_called()

    def test_whatsapp_send_runs_only_after_the_confirmation_is_accepted(self):
        with (
            patch.object(self.action, "_experimental_whatsapp_sending_enabled",
                         return_value=True),
            patch.object(self.action, "_PYAUTOGUI", True),
            patch("core.confirm.pending_title", return_value=""),
            patch(
                "core.confirm.request",
                return_value="[CONFIRMATION_PENDING]",
            ) as request,
            patch("builtins.print"),
        ):
            result = self.action.send_message(
                {
                    "receiver": "Amma",
                    "message_text": "I will come home late.",
                    "platform": "WhatsApp",
                }
            )

        self.assertEqual(result, "[CONFIRMATION_PENDING]")
        run = request.call_args.kwargs["run"]
        with patch.object(
            self.action, "_send_and_report", return_value="status=unverified "
        ) as send:
            self.assertEqual(run(), "status=unverified ")
        send.assert_called_once()


if __name__ == "__main__":
    unittest.main()
