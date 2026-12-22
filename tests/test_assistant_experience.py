import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from core.assistant_experience import (
    DailyBriefingTracker,
    entered_home,
    greeting_for,
    home_assistant_state,
    is_home_state,
    is_morning_briefing_request,
)


class GreetingTests(unittest.TestCase):
    def test_fixed_startup_greeting(self):
        expected = "wellcome home ,boss. karen at your service...."
        self.assertEqual(greeting_for(), expected)
        self.assertEqual(greeting_for(datetime(2026, 1, 1, 8)), expected)
        self.assertEqual(greeting_for(datetime(2026, 1, 1, 23)), expected)

    def test_daily_briefing_state_persists_per_local_date(self):
        with tempfile.TemporaryDirectory() as directory:
            tracker = DailyBriefingTracker(Path(directory) / "briefing.json")
            today = datetime(2026, 12, 21, 8)
            tomorrow = datetime(2026, 12, 22, 8)
            self.assertFalse(tracker.delivered_today(today))
            tracker.mark_delivered(today)
            self.assertTrue(tracker.delivered_today(today))
            self.assertFalse(tracker.delivered_today(tomorrow))
            self.assertEqual(
                json.loads(tracker.path.read_text(encoding="utf-8")),
                {"delivered_date": "2026-12-21"},
            )

    def test_direct_briefing_request_detection(self):
        self.assertTrue(is_morning_briefing_request(
            "KAREN, give me my morning briefing."
        ))
        self.assertTrue(is_morning_briefing_request(
            "Could you give me a morning briefing?"
        ))
        self.assertTrue(is_morning_briefing_request("Please show the briefing"))
        self.assertFalse(is_morning_briefing_request(
            "What was in my briefing yesterday?"
        ))


class WelcomeHomeTests(unittest.TestCase):
    def test_only_away_to_home_transition_counts_as_arrival(self):
        self.assertFalse(entered_home(None, "home"))
        self.assertFalse(entered_home("home", "home"))
        self.assertFalse(entered_home("not_home", "unavailable"))
        self.assertTrue(entered_home("not_home", "home"))
        self.assertTrue(entered_home("Away", "Apartment", "Apartment"))
        self.assertTrue(is_home_state(" Apartment ", "Apartment"))
        self.assertFalse(is_home_state("unavailable", "home"))

    def test_home_assistant_state_uses_bearer_auth_and_validates_response(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self):
                return b'{"state":"home"}'

        opener = type("Opener", (), {"open": lambda *_args, **_kwargs: Response()})()
        settings = {
            "base_url": "http://homeassistant.local:8123",
            "access_token": "local-test-token",
            "entity_id": "person.boss",
        }
        with patch("core.assistant_experience.build_opener", return_value=opener):
            self.assertEqual(home_assistant_state(settings), "home")
            with self.assertRaisesRegex(ValueError, "entity ID"):
                home_assistant_state({**settings, "entity_id": "person/boss"})


if __name__ == "__main__":
    unittest.main()
