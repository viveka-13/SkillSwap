import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import test_support  # noqa: F401

from agent.memory import (
    SQLITE_PATH,
    create_user_with_skills,
    delete_user_cascade,
    fetch_query,
    profiles_collection,
    run_query,
    skills_collection,
)


def _create_user(name: str, email: str) -> str:
    user_id = str(uuid.uuid4())
    return create_user_with_skills(
        user_id=user_id,
        name=name,
        email=email,
        password_hash="test-password-hash",
        city="Hyderabad",
        lat=17.385,
        lon=78.4867,
        bio="Temporary cascade test account",
        preferred_language="English",
        skills_offered=[
            {
                "skill_name": "Python",
                "description": "Build small scripts",
                "level": "intermediate",
                "category": "Programming",
            }
        ],
        offered_level="beginner",
        skills_needed=[
            {
                "skill_name": "UI design",
                "description": "Practice accessible layouts",
                "level": "beginner",
                "category": "Design",
            }
        ],
        needed_level="beginner",
    )


def test_delete_user_cascade_removes_related_rows_and_embeddings():
    target_id = _create_user("Cascade Target", f"{uuid.uuid4()}@cascade.test")
    partner_id = _create_user("Cascade Partner", f"{uuid.uuid4()}@cascade.test")
    match_id = str(uuid.uuid4())
    target_event_id = str(uuid.uuid4())
    partner_event_id = str(uuid.uuid4())
    badge_id = str(uuid.uuid4())
    starts_at = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()

    try:
        run_query(
            "INSERT INTO Matches (id,user1_id,user2_id,status,credits_held) VALUES (?,?,?,'in_progress',5)",
            (match_id, partner_id, target_id),
        )
        run_query("UPDATE Users SET wallet_balance=5 WHERE id=?", (partner_id,))
        run_query(
            "INSERT INTO ExchangeHistory (id,match_id,credits_transferred) VALUES (?,?,5)",
            (str(uuid.uuid4()), match_id),
        )
        run_query(
            "INSERT INTO Ratings (id,exchange_id,reviewer_id,reviewee_id,rating,skill_rating,reliability_rating) VALUES (?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), match_id, partner_id, target_id, 4, 5, 3),
        )
        run_query(
            "INSERT INTO Messages (id,match_id,sender_id,content) VALUES (?,?,?,?)",
            (str(uuid.uuid4()), match_id, target_id, "temporary message"),
        )
        run_query(
            "INSERT INTO VoiceMessages (id,match_id,sender_id,filename) VALUES (?,?,?,?)",
            (str(uuid.uuid4()), match_id, target_id, "temporary.webm"),
        )
        run_query(
            "INSERT INTO YoutubeLinks (id,match_id,sender_id,url,video_id) VALUES (?,?,?,?,?)",
            (str(uuid.uuid4()), match_id, target_id, "https://youtu.be/12345678901", "12345678901"),
        )
        run_query(
            "INSERT INTO Calls (id,match_id,caller_id,receiver_id,call_type) VALUES (?,?,?,?,?)",
            (str(uuid.uuid4()), match_id, target_id, partner_id, "audio"),
        )
        run_query(
            "INSERT INTO LearningPaths (id,match_id,generated_for_user_id,skill_name,plan_json) VALUES (?,?,?,?,?)",
            (str(uuid.uuid4()), match_id, target_id, "Python", json.dumps({"steps": []})),
        )
        run_query(
            "INSERT INTO SharedNotes (id,match_id,content,last_edited_by) VALUES (?,?,?,?)",
            (str(uuid.uuid4()), match_id, "temporary note", target_id),
        )
        run_query(
            "INSERT INTO Notifications (id,user_id,content) VALUES (?,?,?)",
            (str(uuid.uuid4()), target_id, "temporary notification"),
        )
        run_query(
            "INSERT INTO CommunityFeed (id,user_id,content,post_type) VALUES (?,?,?,?)",
            (str(uuid.uuid4()), target_id, "temporary post", "update"),
        )
        run_query(
            "INSERT INTO PushSubscriptions (id,user_id,endpoint,p256dh_key,auth_key) VALUES (?,?,?,?,?)",
            (str(uuid.uuid4()), target_id, "endpoint", "key", "auth"),
        )
        run_query(
            "INSERT INTO FraudFlags (id,user_id,flag_type,detail,severity) VALUES (?,?,?,?,?)",
            (str(uuid.uuid4()), target_id, "test", "temporary", "low"),
        )
        run_query(
            "INSERT INTO TrustHistory (id,user_id,reason) VALUES (?,?,?)",
            (str(uuid.uuid4()), target_id, "temporary"),
        )
        run_query(
            "INSERT INTO UserStreaks (user_id,current_streak,longest_streak,last_completed_period) VALUES (?,1,1,'2026-W01')",
            (target_id,),
        )
        run_query(
            "INSERT INTO Badges (id,code,name) VALUES (?,?,?)",
            (badge_id, f"cascade-{uuid.uuid4()}", "Cascade test badge"),
        )
        run_query(
            "INSERT INTO UserBadges (id,user_id,badge_id) VALUES (?,?,?)",
            (str(uuid.uuid4()), target_id, badge_id),
        )

        run_query(
            """
            INSERT INTO Events
                (id,host_id,title,description,skill_name,mode,city,starts_at,capacity,credit_cost)
            VALUES (?,?,?,'Temporary event','Python','in_person','Hyderabad',?,4,2)
            """,
            (target_event_id, target_id, "Target-hosted event", starts_at),
        )
        run_query(
            """
            INSERT INTO Events
                (id,host_id,title,description,skill_name,mode,city,starts_at,capacity,credit_cost)
            VALUES (?,?,?,'Temporary event','Python','online','Hyderabad',?,4,0)
            """,
            (partner_event_id, partner_id, "Partner-hosted event", starts_at),
        )
        run_query("UPDATE Users SET wallet_balance=wallet_balance-2 WHERE id=?", (partner_id,))
        run_query(
            "INSERT INTO EventParticipants (id,event_id,user_id,status,credits_held) VALUES (?,?,?,'confirmed',2)",
            (str(uuid.uuid4()), target_event_id, partner_id),
        )
        run_query(
            "INSERT INTO EventParticipants (id,event_id,user_id,status,credits_held) VALUES (?,?,?,'confirmed',0)",
            (str(uuid.uuid4()), partner_event_id, target_id),
        )
        run_query(
            "INSERT INTO EventMessages (id,event_id,sender_id,content) VALUES (?,?,?,?)",
            (str(uuid.uuid4()), target_event_id, partner_id, "target event message"),
        )
        run_query(
            "INSERT INTO EventMessages (id,event_id,sender_id,content) VALUES (?,?,?,?)",
            (str(uuid.uuid4()), partner_event_id, target_id, "partner event message"),
        )
        run_query(
            "INSERT INTO EventRatings (id,event_id,reviewer_id,reviewee_id,rating) VALUES (?,?,?,?,5)",
            (str(uuid.uuid4()), target_event_id, partner_id, target_id),
        )

        assert fetch_query("SELECT wallet_balance FROM Users WHERE id=?", (partner_id,))[0]["wallet_balance"] == 3
        assert skills_collection.get(where={"user_id": target_id}, include=["metadatas"])["ids"]

        assert delete_user_cascade(target_id) is True
        assert delete_user_cascade(target_id) is False

        assert fetch_query("SELECT id FROM Users WHERE id=?", (target_id,)) == []
        assert fetch_query("SELECT id FROM Matches WHERE id=?", (match_id,)) == []
        assert fetch_query("SELECT id FROM Events WHERE id=?", (target_event_id,)) == []
        assert fetch_query("SELECT id FROM Events WHERE id=?", (partner_event_id,))
        assert fetch_query(
            "SELECT id FROM EventParticipants WHERE event_id=? AND user_id=?",
            (partner_event_id, target_id),
        ) == []
        assert fetch_query("SELECT id FROM EventMessages WHERE sender_id=?", (target_id,)) == []
        assert fetch_query("SELECT id FROM EventRatings WHERE reviewee_id=?", (target_id,)) == []
        assert fetch_query("SELECT id FROM Ratings WHERE reviewer_id=? OR reviewee_id=?", (target_id, target_id)) == []
        assert fetch_query("SELECT id FROM TrustHistory WHERE user_id=?", (target_id,)) == []
        assert fetch_query("SELECT id FROM UserBadges WHERE user_id=?", (target_id,)) == []
        assert fetch_query("SELECT id FROM Badges WHERE id=?", (badge_id,))
        assert fetch_query("SELECT wallet_balance FROM Users WHERE id=?", (partner_id,))[0]["wallet_balance"] == 10
        assert skills_collection.get(where={"user_id": target_id}, include=["metadatas"])["ids"] == []
        assert profiles_collection.get(where={"user_id": target_id}, include=["metadatas"])["ids"] == []

        with sqlite3.connect(SQLITE_PATH) as conn:
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        delete_user_cascade(target_id)
        delete_user_cascade(partner_id)


def test_recompute_all_can_be_limited_to_seed_users(monkeypatch):
    from agent import trust

    seed_id = _create_user("Scoped Seed", f"{uuid.uuid4()}@cascade.test")
    existing_id = _create_user("Existing User", f"{uuid.uuid4()}@cascade.test")
    calls = []

    def fake_recompute(user_id, reason="recompute all"):
        calls.append(user_id)
        return {"trust_score": 0.0}

    monkeypatch.setattr(trust, "recompute_trust", fake_recompute)
    try:
        assert trust.recompute_all(user_ids=[seed_id]) == 1
        assert calls == [seed_id]
        assert existing_id not in calls
    finally:
        delete_user_cascade(seed_id)
        delete_user_cascade(existing_id)
