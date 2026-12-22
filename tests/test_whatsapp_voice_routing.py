import asyncio
import json
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import main
from core.plugin_loader import discover_plugins


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class EmptyActionRegistry:
    def get_tool_declarations(self):
        return []

    def has(self, name):
        return False

    def scheduling(self, name):
        return None


def _plugin_registry():
    return discover_plugins(
        PROJECT_ROOT / "plugins",
        set(),
        logger=lambda _message: None,
        notify=lambda _message: None,
    )


class WhatsAppVoiceRoutingTests(unittest.TestCase):
    def test_whatsapp_is_in_the_actual_live_model_declarations(self):
        assistant = SimpleNamespace(
            _action_registry=EmptyActionRegistry(),
            _plugin_registry=_plugin_registry(),
            _engine_caps=None,
            _resume_handle=None,
            _enhanced_live=False,
            _tuned_live=False,
        )
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "api_keys.json"
            config_path.write_text("{}", encoding="utf-8")
            with (
                patch.object(main, "API_CONFIG_PATH", str(config_path)),
                patch.object(main, "load_memory", return_value={}),
                patch.object(main, "format_memory_for_prompt", return_value=""),
                patch.object(main, "_load_system_prompt", return_value=""),
                patch.object(main, "get_voice", return_value="Aoede"),
                patch("core.plugin_loader.get_plugin_enabled", return_value=True),
            ):
                live_config = main.JarvisLive._build_config(assistant)

        declarations = live_config.tools[0].function_declarations
        matching = [item for item in declarations if item.name == "whatsapp_assistant"]
        self.assertEqual(len(matching), 1)
        params = matching[0].parameters
        self.assertEqual(params.required, ["action"])
        self.assertIn("prepare_message", params.properties["action"].enum)
        self.assertIn("prepare_voice_message", params.properties["action"].enum)
        self.assertIn("busy_mode", params.properties["action"].enum)

    def test_tool_catalog_exposes_whatsapp_schema_to_plugins(self):
        assistant = SimpleNamespace(
            _action_registry=EmptyActionRegistry(),
            _plugin_registry=_plugin_registry(),
        )
        with patch("core.plugin_loader.get_plugin_enabled", return_value=True):
            declarations = main.JarvisLive._tool_catalog(assistant)

        whatsapp = [item for item in declarations if item["name"] == "whatsapp_assistant"]
        self.assertEqual(len(whatsapp), 1)
        self.assertEqual(whatsapp[0]["parameters"]["required"], ["action"])

    def test_plugin_tool_parameters_and_result_pass_through(self):
        assistant = SimpleNamespace(
            _action_registry=EmptyActionRegistry(),
            _plugin_registry=_plugin_registry(),
            ui=Mock(),
        )
        params = {
            "action": "prepare_message",
            "phone_number": "+14155550123",
            "message": "I will arrive soon.",
        }
        with (
            patch("core.plugin_loader.get_plugin_enabled", return_value=True),
            patch("webbrowser.open", return_value=True) as open_browser,
        ):
            result = main.JarvisLive._run_tool_for_plugin(
                assistant, "whatsapp_assistant", params
            )

        self.assertIn("not sent", result)
        url = open_browser.call_args.args[0]
        self.assertIn("14155550123", url)
        self.assertEqual(
            parse_qs(urlsplit(url).query)["text"], ["I will arrive soon."]
        )
        assistant.ui.show_content.assert_called_once()

    def test_plugin_tool_errors_return_the_standard_failure_result(self):
        class FailingPlugins:
            def has(self, name):
                return name == "whatsapp_assistant"

            def run(self, *args, **kwargs):
                raise RuntimeError("simulated plugin failure")

        assistant = SimpleNamespace(
            _action_registry=EmptyActionRegistry(),
            _plugin_registry=FailingPlugins(),
            ui=Mock(),
        )
        result = main.JarvisLive._run_tool_for_plugin(
            assistant, "whatsapp_assistant", {"action": "status"}
        )
        self.assertTrue(result.startswith("status=failed "))
        self.assertIn("simulated plugin failure", result)


class WhatsAppVoiceExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_pipeline_tts_is_exported_as_a_wav_file(self):
        class FakeTTS:
            def __init__(self):
                self.text = ""

            async def speak(self, text):
                self.text = text
                yield b"\x01\x00" * 120

        tts = FakeTTS()
        assistant = object.__new__(main.JarvisLive)
        assistant._engine = SimpleNamespace(_tts=tts, _stt=None)
        assistant._loop = asyncio.get_running_loop()

        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "core.user_dirs.folder", return_value=Path(directory)
            ):
                path = await asyncio.to_thread(
                    main.JarvisLive._prepare_whatsapp_voice,
                    assistant,
                    "I will come home late.",
                )

            self.assertTrue(Path(path).is_file())
            self.assertEqual(tts.text, "I will come home late.")
            with wave.open(path, "rb") as audio_file:
                self.assertEqual(audio_file.getnchannels(), 1)
                self.assertEqual(audio_file.getsampwidth(), 2)
                self.assertEqual(audio_file.getframerate(), 24000)
                self.assertGreater(audio_file.getnframes(), 0)

    async def test_live_voice_without_pipeline_tts_cannot_export_audio(self):
        assistant = object.__new__(main.JarvisLive)
        assistant._engine = None
        assistant._loop = asyncio.get_running_loop()

        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "core.user_dirs.folder", return_value=Path(directory)
            ):
                with self.assertRaisesRegex(RuntimeError, "Gemini Live voice"):
                    await asyncio.to_thread(
                        main.JarvisLive._prepare_whatsapp_voice,
                        assistant,
                        "I will come home late.",
                    )

            self.assertEqual(list(Path(directory).iterdir()), [])

    async def test_voice_tool_runs_off_loop_and_returns_a_spoken_result(self):
        assistant = SimpleNamespace(
            _action_registry=EmptyActionRegistry(),
            _plugin_registry=_plugin_registry(),
            ui=Mock(),
        )
        assistant.ui.muted = False
        function_call = SimpleNamespace(
            id="whatsapp-call-1",
            name="whatsapp_assistant",
            args={"action": "open"},
        )
        started = threading.Event()
        worker_ids = []
        loop_thread = threading.get_ident()

        def slow_browser_open(url, new=0):
            worker_ids.append(threading.get_ident())
            started.set()
            time.sleep(0.08)
            return url == "https://web.whatsapp.com/" and new == 2

        with (
            patch("core.plugin_loader.get_plugin_enabled", return_value=True),
            patch("webbrowser.open", side_effect=slow_browser_open),
            patch("builtins.print"),
        ):
            task = asyncio.create_task(
                main.JarvisLive._execute_tool(assistant, function_call)
            )
            await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=1)
            self.assertFalse(task.done(), "plugin work blocked or bypassed the executor")
            response = await task

        self.assertNotEqual(worker_ids[0], loop_thread)
        self.assertEqual(response.id, function_call.id)
        self.assertEqual(response.name, function_call.name)
        self.assertIn("Opened official WhatsApp Web", response.response["result"])
        assistant.ui.show_content.assert_called_once()


if __name__ == "__main__":
    unittest.main()
