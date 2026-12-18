"""
Comprehensive HTTP-level Test Suite for Group Skill Events (Part B + Part A Regression)
Uses FastAPI TestClient against the real app and database, and cleans up all test rows afterwards.
"""
import os
import sys
import uuid
import jwt
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_support  # noqa: F401

from fastapi.testclient import TestClient
from main import app
from agent.memory import run_query, fetch_query

client = TestClient(app)
SECRET_KEY = os.getenv("JWT_SECRET", "super-secret-hackathon-key")

CREATED_USER_IDS = []
CREATED_EVENT_IDS = []


def make_jwt(user_id: str) -> str:
    return jwt.encode(
        {"sub": user_id, "exp": datetime.utcnow() + timedelta(days=1)},
        SECRET_KEY,
        algorithm="HS256",
    )


def create_test_user(name: str, wallet_balance: int = 50, trust_score: float = 5.0) -> str:
    uid = f"test_partb_{uuid.uuid4().hex[:8]}"
    run_query(
        """
        INSERT INTO Users (id, name, email, password_hash, city, lat, lon, trust_score, wallet_balance)
        VALUES (?, ?, ?, 'hash', 'Bangalore', 12.9716, 77.5946, ?, ?)
        """,
        (uid, name, f"{uid}@test.local", trust_score, wallet_balance),
    )
    CREATED_USER_IDS.append(uid)
    return uid


def total_system_money(user_ids) -> int:
    placeholders = ",".join("?" for _ in user_ids)
    bal_rows = fetch_query(f"SELECT COALESCE(SUM(wallet_balance), 0) as s FROM Users WHERE id IN ({placeholders})", tuple(user_ids))
    held_rows = fetch_query(f"SELECT COALESCE(SUM(credits_held), 0) as s FROM EventParticipants WHERE user_id IN ({placeholders})", tuple(user_ids))
    return (bal_rows[0]["s"] or 0) + (held_rows[0]["s"] or 0)


def cleanup():
    for eid in CREATED_EVENT_IDS:
        run_query("DELETE FROM EventRatings WHERE event_id = ?", (eid,))
        run_query("DELETE FROM EventMessages WHERE event_id = ?", (eid,))
        run_query("DELETE FROM EventParticipants WHERE event_id = ?", (eid,))
        run_query("DELETE FROM Events WHERE id = ?", (eid,))
    for uid in CREATED_USER_IDS:
        run_query("DELETE FROM FraudFlags WHERE user_id = ?", (uid,))
        run_query("DELETE FROM UserBadges WHERE user_id = ?", (uid,))
        run_query("DELETE FROM UserStreaks WHERE user_id = ?", (uid,))
        run_query("DELETE FROM Notifications WHERE user_id = ?", (uid,))
        run_query("DELETE FROM Ratings WHERE reviewer_id = ? OR reviewee_id = ?", (uid, uid))
        run_query("DELETE FROM Skills WHERE user_id = ?", (uid,))
        run_query("DELETE FROM Users WHERE id = ?", (uid,))


def run_all_tests():
    print("=== Running Part B HTTP Test Suite ===")
    try:
        # Clean any leftover http_* users from aborted runs
        run_query("DELETE FROM Skills WHERE user_id LIKE 'http_%'")
        run_query("DELETE FROM Users WHERE id LIKE 'http_%'")

        host_id = create_test_user("PartB Host", wallet_balance=100, trust_score=5.0)
        att1_id = create_test_user("PartB Attendee 1", wallet_balance=40)
        att2_id = create_test_user("PartB NoShow", wallet_balance=40)
        wait_id = create_test_user("PartB Waitlisted", wallet_balance=40)
        outsider_id = create_test_user("PartB Outsider", wallet_balance=40)

        h_host = {"Authorization": f"Bearer {make_jwt(host_id)}"}
        h_att1 = {"Authorization": f"Bearer {make_jwt(att1_id)}"}
        h_att2 = {"Authorization": f"Bearer {make_jwt(att2_id)}"}
        h_wait = {"Authorization": f"Bearer {make_jwt(wait_id)}"}
        h_out = {"Authorization": f"Bearer {make_jwt(outsider_id)}"}

        # ------------------------------------------------------------------
        # 1. Create Event (capacity 2, cost 10 credits, starts in 12 hours)
        # ------------------------------------------------------------------
        starts_soon = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
        res = client.post(
            "/api/events",
            headers=h_host,
            json={
                "title": "Part B Python Concurrency Workshop",
                "description": "Deep dive into async and threading.",
                "skill_name": "Python",
                "category": "Technology",
                "level": "intermediate",
                "mode": "online",
                "starts_at": starts_soon,
                "duration_minutes": 90,
                "capacity": 2,
                "credit_cost": 10,
            },
        )
        assert res.status_code == 201, f"Create event failed: {res.status_code} {res.text}"
        ev_id = res.json()["id"]
        CREATED_EVENT_IDS.append(ev_id)
        print("✓ 1. Created event (201)")

        # Join att1, att2 (confirmed), wait (waitlisted)
        assert client.post(f"/api/events/{ev_id}/join", headers=h_att1).json()["status"] == "confirmed"
        assert client.post(f"/api/events/{ev_id}/join", headers=h_att2).json()["status"] == "confirmed"
        assert client.post(f"/api/events/{ev_id}/join", headers=h_wait).json()["status"] == "waitlisted"

        # ------------------------------------------------------------------
        # 2. Reminder Check (starts within 24h)
        # ------------------------------------------------------------------
        res = client.get("/api/events/mine", headers=h_att1)
        assert res.status_code == 200
        part_row = fetch_query(
            "SELECT reminder_sent FROM EventParticipants WHERE event_id = ? AND user_id = ?",
            (ev_id, att1_id),
        )
        assert part_row and part_row[0]["reminder_sent"] == 1, "Expected reminder_sent = 1"
        notif_rows = fetch_query("SELECT content FROM Notifications WHERE user_id = ?", (att1_id,))
        assert any("Reminder:" in n["content"] for n in notif_rows), "Expected reminder notification"
        print("✓ 2. Lightweight 24h reminder triggered once")

        # ------------------------------------------------------------------
        # 3. Group Chat Permissions, Moderation, Polling, Rate Limit
        # ------------------------------------------------------------------
        # Outsider & waitlisted get 403 on read and write
        for hdr, label in [(h_out, "outsider"), (h_wait, "waitlisted")]:
            r_get = client.get(f"/api/events/{ev_id}/messages", headers=hdr)
            assert r_get.status_code == 403, f"Expected 403 GET for {label}, got {r_get.status_code}"
            r_post = client.post(f"/api/events/{ev_id}/messages", headers=hdr, json={"content": "hi"})
            assert r_post.status_code == 403, f"Expected 403 POST for {label}, got {r_post.status_code}"

        # Host and confirmed attendee can post & read
        r1 = client.post(f"/api/events/{ev_id}/messages", headers=h_host, json={"content": "Welcome everyone!"})
        assert r1.status_code == 201, f"Host post failed: {r1.status_code} {r1.text}"
        msg1_id = r1.json()["id"]

        r2 = client.post(f"/api/events/{ev_id}/messages", headers=h_att1, json={"content": "Excited to join!"})
        assert r2.status_code == 201

        # after_id polling returns only newer messages
        r_poll = client.get(f"/api/events/{ev_id}/messages?after_id={msg1_id}", headers=h_host)
        assert r_poll.status_code == 200
        msgs_after = r_poll.json()["messages"]
        assert len(msgs_after) == 1 and msgs_after[0]["content"] == "Excited to join!", f"Polling failed: {msgs_after}"

        # Moderation rejection -> 422 and not stored
        with patch("agent.events.run_moderation", return_value={"is_flagged": True, "reason": "Toxic content"}):
            r_mod = client.post(f"/api/events/{ev_id}/messages", headers=h_att1, json={"content": "bad words"})
            assert r_mod.status_code == 422, f"Expected 422 on moderated msg, got {r_mod.status_code}"
        stored_bad = fetch_query("SELECT id FROM EventMessages WHERE event_id = ? AND content = 'bad words'", (ev_id,))
        assert len(stored_bad) == 0, "Moderated message must not be stored"

        # Max length > 1000 -> 422
        r_long = client.post(f"/api/events/{ev_id}/messages", headers=h_att1, json={"content": "x" * 1001})
        assert r_long.status_code == 422

        # Rate limit (20/min/user -> 21st returns 429)
        for i in range(19):  # att1 already sent 1 message
            rl = client.post(f"/api/events/{ev_id}/messages", headers=h_att1, json={"content": f"msg {i}"})
            assert rl.status_code == 201, f"Unexpected failure at msg {i}: {rl.status_code} {rl.text}"
        r_limit = client.post(f"/api/events/{ev_id}/messages", headers=h_att1, json={"content": "21st msg"})
        assert r_limit.status_code == 429, f"Expected 429 on 21st msg, got {r_limit.status_code}"
        print("✓ 3. Group chat permissions (403), polling (after_id), moderation (422), length (422), rate limit (429)")

        # ------------------------------------------------------------------
        # 4. Attendance & Completion Guards + Money Conservation Invariant
        # ------------------------------------------------------------------
        # Before starts_at -> 409
        r_early = client.post(f"/api/events/{ev_id}/complete", headers=h_host, json={"attendee_ids_present": [att1_id]})
        assert r_early.status_code == 409, f"Expected 409 before start time, got {r_early.status_code}"

        # Move starts_at into the past (1 hour ago)
        past_start = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        run_query("UPDATE Events SET starts_at = ? WHERE id = ?", (past_start, ev_id))

        # Non-host -> 403
        r_nonhost = client.post(f"/api/events/{ev_id}/complete", headers=h_att1, json={"attendee_ids_present": [att1_id]})
        assert r_nonhost.status_code == 403

        # Invalid/non-confirmed attendee ID -> 422
        r_bad_att = client.post(f"/api/events/{ev_id}/complete", headers=h_host, json={"attendee_ids_present": [outsider_id]})
        assert r_bad_att.status_code == 422

        # Rating before completion -> 409
        r_rate_early = client.post(f"/api/events/{ev_id}/rate", headers=h_att1, json={"rating": 5})
        assert r_rate_early.status_code == 409

        # Money invariant check before completion
        tracked_users = [host_id, att1_id, att2_id, wait_id, outsider_id]
        money_before = total_system_money(tracked_users)
        host_bal_before = fetch_query("SELECT wallet_balance FROM Users WHERE id = ?", (host_id,))[0]["wallet_balance"]

        # Complete event (att1 attended, att2 no_show; both paid 10 credits = 20 total to host)
        # Also test that integration failure does NOT break completion!
        with patch("agent.gamification.award_event_badges", side_effect=RuntimeError("Gamification boom")):
            r_comp = client.post(f"/api/events/{ev_id}/complete", headers=h_host, json={"attendee_ids_present": [att1_id]})
            assert r_comp.status_code == 200, f"Complete failed: {r_comp.status_code} {r_comp.text}"
            comp_data = r_comp.json()
            assert comp_data["attended_count"] == 1
            assert comp_data["no_show_count"] == 1
            assert comp_data["total_credits_released"] == 20

        money_after = total_system_money(tracked_users)
        assert money_before == money_after, f"Money invariant violated! before={money_before}, after={money_after}"

        host_bal_after = fetch_query("SELECT wallet_balance FROM Users WHERE id = ?", (host_id,))[0]["wallet_balance"]
        assert host_bal_after == host_bal_before + 20, f"Host balance mismatch: {host_bal_before} -> {host_bal_after}"

        # Idempotent second call -> 409 and no extra payout
        r_comp2 = client.post(f"/api/events/{ev_id}/complete", headers=h_host, json={"attendee_ids_present": [att1_id]})
        assert r_comp2.status_code == 409
        host_bal_after2 = fetch_query("SELECT wallet_balance FROM Users WHERE id = ?", (host_id,))[0]["wallet_balance"]
        assert host_bal_after2 == host_bal_after
        print("✓ 4. Completion guards, idempotency (409), no-show payout, money invariant, integration resilience")

        # ------------------------------------------------------------------
        # 5. Ratings & Trust Score Recalculation
        # ------------------------------------------------------------------
        # No-show (att2) & outsider get 403
        assert client.post(f"/api/events/{ev_id}/rate", headers=h_att2, json={"rating": 4}).status_code == 403
        assert client.post(f"/api/events/{ev_id}/rate", headers=h_out, json={"rating": 4}).status_code == 403

        # Invalid rating -> 422
        assert client.post(f"/api/events/{ev_id}/rate", headers=h_att1, json={"rating": 6}).status_code == 422

        # Attended user rates 3 stars -> Bayesian skill_quality = (3*3.5+3)/4 = 3.38, host reliability = 3.75
        r_rate = client.post(f"/api/events/{ev_id}/rate", headers=h_att1, json={"rating": 3, "review_text": "Good session!"})
        assert r_rate.status_code == 201, f"Rate failed: {r_rate.status_code} {r_rate.text}"
        assert r_rate.json()["host_skill_quality_score"] == 3.38
        assert r_rate.json()["host_trust_score"] == round(0.5 * 3.38 + 0.5 * 3.75, 2)

        # Repeat rating -> 409
        assert client.post(f"/api/events/{ev_id}/rate", headers=h_att1, json={"rating": 5}).status_code == 409
        print("✓ 5. Event ratings (403/409/422) & unified trust_score update")

        # ------------------------------------------------------------------
        # 6. Auto-Abandon Concurrency Test (>48h past start, no completion)
        # ------------------------------------------------------------------
        res_ab = client.post(
            "/api/events",
            headers=h_host,
            json={
                "title": "Stale Event for Auto-Abandon",
                "description": "Will be abandoned.",
                "skill_name": "Go",
                "mode": "online",
                "starts_at": (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat(),
                "capacity": 5,
                "credit_cost": 8,
            },
        )
        assert res_ab.status_code == 201, f"Auto-abandon create failed: {res_ab.status_code} {res_ab.text}"
        ab_ev_id = res_ab.json()["id"]
        CREATED_EVENT_IDS.append(ab_ev_id)

        assert client.post(f"/api/events/{ab_ev_id}/join", headers=h_att1).status_code == 200
        att1_bal_before_ab = fetch_query("SELECT wallet_balance FROM Users WHERE id = ?", (att1_id,))[0]["wallet_balance"]

        # Set starts_at to 50 hours ago
        stale_start = (datetime.now(timezone.utc) - timedelta(hours=50)).isoformat()
        run_query("UPDATE Events SET starts_at = ? WHERE id = ?", (stale_start, ab_ev_id))

        # Trigger two concurrent reads
        with ThreadPoolExecutor(max_workers=2) as ex:
            f1 = ex.submit(client.get, f"/api/events/{ab_ev_id}", headers=h_att1)
            f2 = ex.submit(client.get, f"/api/events/{ab_ev_id}", headers=h_host)
            r_c1, r_c2 = f1.result(), f2.result()

        assert r_c1.status_code == 200 and r_c2.status_code == 200
        assert r_c1.json()["status"] == "cancelled"
        assert r_c1.json()["cancel_reason"] == "host did not confirm completion"

        att1_bal_after_ab = fetch_query("SELECT wallet_balance FROM Users WHERE id = ?", (att1_id,))[0]["wallet_balance"]
        assert att1_bal_after_ab == att1_bal_before_ab + 8, f"Expected single refund of 8, got {att1_bal_before_ab} -> {att1_bal_after_ab}"

        fraud_rows = fetch_query("SELECT flag_type, severity FROM FraudFlags WHERE user_id = ?", (host_id,))
        assert any(f["flag_type"] == "host_abandonment" and f["severity"] == "watch" for f in fraud_rows)
        print("✓ 6. Auto-abandon (>48h) concurrent requests refunded attendee exactly once + fraud watch flag")

        # ------------------------------------------------------------------
        # 7. Integration Failure Resilience on Cancel + Part A / 1-to-1 Regression
        # ------------------------------------------------------------------
        res_c = client.post(
            "/api/events",
            headers=h_host,
            json={
                "title": "Cancel Resilience Test",
                "description": "Testing fraud error resilience.",
                "skill_name": "Rust",
                "mode": "online",
                "starts_at": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
                "capacity": 5,
                "credit_cost": 5,
            },
        )
        c_ev_id = res_c.json()["id"]
        CREATED_EVENT_IDS.append(c_ev_id)
        assert client.post(f"/api/events/{c_ev_id}/join", headers=h_att1).status_code == 200

        with patch("agent.fraud.record_host_cancellation", side_effect=RuntimeError("Fraud DB error")):
            r_can = client.post(f"/api/events/{c_ev_id}/cancel", headers=h_host, json={"cancel_reason": "Schedule conflict"})
            assert r_can.status_code == 200

        # Part A & 1-to-1 endpoints smoke check
        assert client.get("/api/events?sort=starts_at&limit=40", headers=h_att1).status_code == 200
        assert client.get("/api/events/recommended", headers=h_att1).status_code == 200
        assert client.get("/api/dashboard", headers=h_att1).status_code == 200
        assert client.get("/api/exchange/pending", headers=h_att1).status_code == 200
        assert client.get("/api/exchange/history", headers=h_att1).status_code == 200
        assert client.get("/api/chat/rooms", headers=h_att1).status_code == 200
        print("✓ 7. Cancel integration resilience & Part A / 1-to-1 regression passed")

        print("\nALL PART B + REGRESSION TESTS PASSED!")
    finally:
        cleanup()


if __name__ == "__main__":
    run_all_tests()
