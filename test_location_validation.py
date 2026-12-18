import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

import test_support  # noqa: F401
from agent.events import create_event, get_events
from agent.location import INVALID_LOCATION_MESSAGE, is_valid_location
from agent.tools import haversine
from agent.workflow import build_deterministic_reasoning, semantic_matching


class LocationValidationTests(unittest.TestCase):
    def test_location_range_and_zero_origin(self):
        self.assertFalse(is_valid_location(15084, 19.8))
        self.assertFalse(is_valid_location(0, 0))
        self.assertFalse(is_valid_location(None, 77.5))
        self.assertTrue(is_valid_location(12.9716, 77.5946))

    def test_haversine_skips_invalid_or_missing_coordinates(self):
        self.assertIsNone(haversine(15084, 19.8, 12.9, 77.5))
        self.assertIsNone(haversine(0, 0, 12.9, 77.5))
        self.assertIsNone(haversine(None, 77.5, 12.9, 77.5))
        distance = haversine(12.9716, 77.5946, 12.972, 77.595)
        self.assertAlmostEqual(distance, 0.06, delta=0.02)

    def test_matching_keeps_candidate_with_unknown_distance(self):
        state = {
            "user_id": "nearby-user",
            "lat": 12.9716,
            "lon": 77.5946,
            "needed_skill": "Python",
            "offered_skill": "Design",
            "user_skills_offered": [],
            "user_skills_needed": [],
            "matched_users": [],
        }
        broken_candidate = {
            "id": "bad-location-user",
            "name": "Bad Location",
            "lat": 15084,
            "lon": 19856,
            "trust_score": 0,
        }
        mocked_match_skills = SimpleNamespace(invoke=lambda _: ["bad-location-user"])
        with patch("agent.workflow.match_skills", mocked_match_skills):
            with patch("agent.workflow.fetch_query", return_value=[broken_candidate]):
                result = semantic_matching(state)

        self.assertEqual(len(result["matched_users"]), 1)
        self.assertIsNone(result["matched_users"][0]["distance"])
        self.assertIn(
            "Distance unknown.",
            build_deterministic_reasoning(["Design"], ["Python"], None, "Bad"),
        )

    def test_event_listing_returns_unknown_distance_for_invalid_coords(self):
        event_row = {
            "id": "event-1",
            "host_id": "host-1",
            "host_name": "Host",
            "host_trust_score": 0,
            "host_skill_quality_score": None,
            "host_reliability_score": None,
            "host_skill_rating_count": 0,
            "host_reliability_event_count": 0,
            "title": "Python practice",
            "skill_name": "Python",
            "mode": "in_person",
            "lat": 15084,
            "lon": 19856,
            "starts_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "capacity": 5,
            "status": "open",
        }

        def fake_query(query, params=()):
            if "SELECT e.*" in query:
                return [event_row]
            if "COUNT(*) as cnt" in query:
                return [{"cnt": 0}]
            return []

        with patch("agent.events.auto_abandon_stale_events"):
            with patch("agent.events.check_and_send_event_reminders"):
                with patch("agent.events.get_user_profile", return_value={"lat": 12.9, "lon": 77.5}):
                    with patch("agent.events.fetch_query", side_effect=fake_query):
                        result = get_events("viewer")

        self.assertIsNone(result["events"][0]["distance_km"])

    def test_in_person_event_rejects_bad_host_coordinates(self):
        payload = {
            "title": "Python practice",
            "description": "A valid event description.",
            "skill_name": "Python",
            "mode": "in_person",
            "starts_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "capacity": 5,
        }
        with patch("agent.events.get_user_profile", return_value={"lat": 0, "lon": 0}):
            with self.assertRaises(HTTPException) as raised:
                create_event("host", payload)
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail, INVALID_LOCATION_MESSAGE)


if __name__ == "__main__":
    unittest.main()
