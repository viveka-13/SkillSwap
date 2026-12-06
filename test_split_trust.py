"""
Comprehensive Test Suite for Split Trust Score (Skill Quality vs Reliability)
Covers unit formula invariants, HTTP endpoints, concurrency/idempotency,
exception resilience, backfill, and live-flow verification.
"""
import os
import sys
import uuid
import jwt
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient
from main import app
from agent.memory import run_query, fetch_query
from agent.trust import (
    PRIOR_MEAN,
    PRIOR_WEIGHT,
    recompute_trust,
    recompute_all,
    get_trust_breakdown,
)

client = TestClient(app)
SECRET_KEY = os.getenv("JWT_SECRET", "super-secret-hackathon-key")

CREATED_USER_IDS = []
CREATED_MATCH_IDS = []
CREATED_EVENT_IDS = []


def make_jwt(user_id: str) -> str:
    return jwt.encode(
        {"sub": user_id, "exp": datetime.utcnow() + timedelta(days=1)},
        SECRET_KEY,
        algorithm="HS256",
    )


def create_user(name: str, wallet: int = 50) -> str:
    uid = f"trust_test_{uuid.uuid4().hex[:8]}"
    run_query(
        """
        INSERT INTO Users (id, name, email, password_hash, city, lat, lon, trust_score, wallet_balance)
        VALUES (?, ?, ?, 'hash', 'Bangalore', 12.9716, 77.5946, 0.0, ?)
        """,
        (uid, name, f"{uid}@test.local", wallet),
    )
    CREATED_USER_IDS.append(uid)
    return uid


def create_match(u1: str, u2: str, status: str = "completed", cancelled_by: str = None) -> str:
    mid = f"trust_m_{uuid.uuid4().hex[:8]}"
    run_query(
        """
        INSERT INTO Matches (id, user1_id, user2_id, compatibility_score, ai_reasoning, status, credits_held, requester_confirmed, acceptor_confirmed, cancelled_by)
        VALUES (?, ?, ?, 90.0, 'test', ?, 0, 1, 1, ?)
        """,
        (mid, u1, u2, status, cancelled_by),
    )
    CREATED_MATCH_IDS.append(mid)
    return mid


def cleanup():
    for eid in CREATED_EVENT_IDS:
        for tbl in ("EventRatings", "EventMessages", "EventParticipants"):
            run_query(f"DELETE FROM {tbl} WHERE event_id = ?", (eid,))
        run_query("DELETE FROM Events WHERE id = ?", (eid,))
    for mid in CREATED_MATCH_IDS:
        run_query("DELETE FROM Ratings WHERE exchange_id = ?", (mid,))
        run_query("DELETE FROM ExchangeHistory WHERE match_id = ?", (mid,))
        run_query("DELETE FROM Matches WHERE id = ?", (mid,))
    for uid in CREATED_USER_IDS:
        for tbl in ("TrustHistory", "UserBadges", "UserStreaks", "Notifications", "FraudFlags", "Skills"):
            run_query(f"DELETE FROM {tbl} WHERE user_id = ?", (uid,))
        run_query("DELETE FROM Ratings WHERE reviewer_id = ? OR reviewee_id = ?", (uid, uid))
        run_query("DELETE FROM Users WHERE id = ?", (uid,))


def run_tests():
    print("=== Running Split Trust Score Test Suite ===")
    try:
        # 1. Brand-new user: NULL scores, is_new = True, trust_score unchanged (0.0)
        u_new = create_user("Fresh User")
        recompute_trust(u_new, "init")
        r_new = client.get(f"/api/users/{u_new}/trust", headers={"Authorization": f"Bearer {make_jwt(u_new)}"})
        assert r_new.status_code == 200
        d_new = r_new.json()
        assert d_new["skill_quality"]["score"] is None
        assert d_new["reliability"]["score"] is None
        assert d_new["is_new"] is True
        assert d_new["overall"] == 0.0
        print("✓ 1. Brand-new user has NULL split scores, is_new=True, default trust_score")

        # 2. One 5-star skill rating does NOT give 5.0 (Bayesian smoothing)
        u_peer = create_user("Peer Rater")
        u_one = create_user("One Rating User")
        m_one = create_match(u_peer, u_one, status="completed")
        r_rate_one = client.post(
            f"/api/exchange/{m_one}/rate",
            headers={"Authorization": f"Bearer {make_jwt(u_peer)}"},
            json={"rating": 5},  # legacy single rating -> skill_rating=5, reliability_rating=NULL
        )
        assert r_rate_one.status_code == 201, r_rate_one.text
        expected_one = round((PRIOR_WEIGHT * PRIOR_MEAN + 5) / (PRIOR_WEIGHT + 1), 2)
        assert expected_one == 3.88
        u_one_row = fetch_query("SELECT skill_quality_score, skill_rating_count FROM Users WHERE id = ?", (u_one,))[0]
        assert u_one_row["skill_quality_score"] == expected_one
        assert u_one_row["skill_rating_count"] == 1
        print(f"✓ 2. Single 5-star skill rating smoothed to {expected_one} (< 5.0), count=1")

        # 3. High skill ratings + cancelling accepted exchanges -> skill stays high, reliability drops, overall in between
        u_flaky = create_user("Brilliant Flaky")
        m_done = create_match(u_peer, u_flaky, status="completed")
        assert client.post(
            f"/api/exchange/{m_done}/rate",
            headers={"Authorization": f"Bearer {make_jwt(u_peer)}"},
            json={"skill_rating": 5, "reliability_rating": 2, "review_text": "Great teacher, showed up late"},
        ).status_code == 201
        # Two cancellations initiated BY u_flaky
        create_match(u_peer, u_flaky, status="cancelled", cancelled_by=u_flaky)
        create_match(u_peer, u_flaky, status="cancelled", cancelled_by=u_flaky)
        res_flaky = recompute_trust(u_flaky, "cancelled after accept")
        assert res_flaky["skill_quality_score"] == 3.88
        assert res_flaky["reliability_score"] < res_flaky["skill_quality_score"]
        expected_blend = round(0.5 * res_flaky["skill_quality_score"] + 0.5 * res_flaky["reliability_score"], 2)
        assert res_flaky["trust_score"] == expected_blend
        print(f"✓ 3. Flaky user: skill={res_flaky['skill_quality_score']}, rel={res_flaky['reliability_score']}, overall={res_flaky['trust_score']}")

        # 4. User cancelled on by OTHER party is NOT penalised
        u_innocent = create_user("Innocent User")
        create_match(u_innocent, u_flaky, status="cancelled", cancelled_by=u_flaky)
        res_inn = recompute_trust(u_innocent, "other cancelled")
        assert res_inn["reliability_score"] is None
        b_inn = get_trust_breakdown(u_innocent, u_innocent)
        assert b_inn["reliability"]["completion"]["not_completed"] == 0
        print("✓ 4. User cancelled on by other party is NOT penalised")

        # 5. Event no_show lowers attendee reliability; completing events raises it
        u_host = create_user("Event Host")
        u_att = create_user("Event Attendee")
        u_noshow = create_user("Event NoShow")
        ev_id = client.post(
            "/api/events",
            headers={"Authorization": f"Bearer {make_jwt(u_host)}"},
            json={
                "title": "Trust Test Event",
                "description": "Testing reliability on event completion.",
                "skill_name": "Python",
                "mode": "online",
                "starts_at": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
                "capacity": 5,
                "credit_cost": 0,
            },
        ).json()["id"]
        CREATED_EVENT_IDS.append(ev_id)
        assert client.post(f"/api/events/{ev_id}/join", headers={"Authorization": f"Bearer {make_jwt(u_att)}"}).status_code == 200
        assert client.post(f"/api/events/{ev_id}/join", headers={"Authorization": f"Bearer {make_jwt(u_noshow)}"}).status_code == 200
        run_query("UPDATE Events SET starts_at = ? WHERE id = ?", ((datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(), ev_id))
        r_comp = client.post(
            f"/api/events/{ev_id}/complete",
            headers={"Authorization": f"Bearer {make_jwt(u_host)}"},
            json={"attendee_ids_present": [u_att]},
        )
        assert r_comp.status_code == 200
        host_rel = fetch_query("SELECT reliability_score FROM Users WHERE id = ?", (u_host,))[0]["reliability_score"]
        att_rel = fetch_query("SELECT reliability_score FROM Users WHERE id = ?", (u_att,))[0]["reliability_score"]
        ns_rel = fetch_query("SELECT reliability_score FROM Users WHERE id = ?", (u_noshow,))[0]["reliability_score"]
        assert host_rel == 3.75 and att_rel == 3.75 and ns_rel == 2.5
        print(f"✓ 5. Event completion reliability: host={host_rel}, att={att_rel}, no_show={ns_rel}")

        # 6. Legacy rating backfill & 422 validation
        m_leg = create_match(u_peer, u_innocent, status="completed")
        rid_leg = str(uuid.uuid4())
        run_query(
            "INSERT INTO Ratings (id, exchange_id, reviewer_id, reviewee_id, rating, review_text) VALUES (?, ?, ?, ?, 4, 'legacy')",
            (rid_leg, m_leg, u_peer, u_innocent),
        )
        run_query("UPDATE Ratings SET skill_rating = rating WHERE id = ? AND skill_rating IS NULL", (rid_leg,))
        res_leg = recompute_trust(u_innocent, "legacy backfill")
        assert res_leg["skill_quality_score"] == round((PRIOR_WEIGHT * PRIOR_MEAN + 4) / (PRIOR_WEIGHT + 1), 2)
        assert client.post(
            f"/api/exchange/{m_leg}/rate",
            headers={"Authorization": f"Bearer {make_jwt(u_innocent)}"},
            json={"skill_rating": 6, "reliability_rating": 5},
        ).status_code == 422
        print("✓ 6. Legacy rating backfill works & out-of-range rating returns 422")

        # 7. Idempotency & concurrency on recompute_trust
        recompute_trust(u_flaky, "sync before idempotency")
        hist_before = fetch_query("SELECT COUNT(*) as cnt FROM TrustHistory WHERE user_id = ?", (u_flaky,))[0]["cnt"]
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(lambda _: recompute_trust(u_flaky, "idempotent"), range(4)))
        hist_after = fetch_query("SELECT COUNT(*) as cnt FROM TrustHistory WHERE user_id = ?", (u_flaky,))[0]["cnt"]
        assert hist_before == hist_after, f"Expected no new history rows on idempotent calls: {hist_before} -> {hist_after}"
        print("✓ 7. recompute_trust is idempotent and concurrent-safe")

        # 8. Exception resilience: forcing error in recompute_trust does NOT fail rating/completion/cancel
        m_res = create_match(u_att, u_innocent, status="completed")
        with patch("agent.trust.recompute_trust", side_effect=RuntimeError("Trust DB error")):
            r_ok = client.post(
                f"/api/exchange/{m_res}/rate",
                headers={"Authorization": f"Bearer {make_jwt(u_att)}"},
                json={"skill_rating": 5, "reliability_rating": 5},
            )
            assert r_ok.status_code == 201
        print("✓ 8. Exception inside recompute_trust does not break rating action")

        # 9. Privacy of TrustHistory & Admin recompute-all + Dashboard/Leaderboard fields
        r_self = client.get(f"/api/users/{u_flaky}/trust", headers={"Authorization": f"Bearer {make_jwt(u_flaky)}"})
        r_other = client.get(f"/api/users/{u_flaky}/trust", headers={"Authorization": f"Bearer {make_jwt(u_peer)}"})
        assert "history" in r_self.json() and "history" not in r_other.json()

        r_adm = client.post("/api/admin/trust/recompute-all", headers={"Authorization": f"Bearer {make_jwt(u_host)}"})
        assert r_adm.status_code == 200 and r_adm.json()["users_recomputed"] >= 1

        r_dash = client.get("/api/dashboard", headers={"Authorization": f"Bearer {make_jwt(u_flaky)}"})
        assert r_dash.status_code == 200
        assert "skill_quality_score" in r_dash.json()["user"] and "reliability_score" in r_dash.json()["user"]

        r_lb = client.get("/api/gamification/leaderboard?city=Bangalore", headers={"Authorization": f"Bearer {make_jwt(u_flaky)}"})
        assert r_lb.status_code == 200
        if r_lb.json()["leaderboard"]:
            assert "skill_quality_score" in r_lb.json()["leaderboard"][0]
        print("✓ 9. TrustHistory privacy, admin recompute-all, dashboard & leaderboard payloads verified")

        print("\nALL SPLIT TRUST TESTS PASSED!")
    finally:
        cleanup()


if __name__ == "__main__":
    run_tests()
