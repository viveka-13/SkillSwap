import uuid
import json
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import test_support  # noqa: F401

from agent.memory import (
    create_user_with_skills,
    delete_user_cascade,
    fetch_query,
    run_query,
)
from main import SECRET_KEY, app, hash_password


@pytest.fixture
def api():
    return TestClient(app)


@pytest.fixture
def accounts(monkeypatch):
    created = []

    def create(name, offered=None, needed=None, moderation_status=None):
        user_id = str(uuid.uuid4())
        email = f"{user_id}@safety.test"
        create_user_with_skills(
            user_id=user_id,
            name=name,
            email=email,
            password_hash=hash_password("safety-test-password"),
            city="Hyderabad",
            lat=17.385,
            lon=78.4867,
            bio="Temporary safety integration test user",
            preferred_language="English",
            skills_offered=offered or [],
            offered_level="beginner",
            skills_needed=needed or [],
            needed_level="beginner",
        )
        if moderation_status:
            run_query(
                "UPDATE Users SET moderation_status = ? WHERE id = ?",
                (moderation_status, user_id),
            )
        created.append((user_id, email))
        return user_id, email

    yield create
    for user_id, _ in reversed(created):
        delete_user_cascade(user_id)


def auth(user_id):
    token = jwt.encode(
        {"sub": user_id, "jti": str(uuid.uuid4()), "exp": datetime.utcnow() + timedelta(minutes=30)},
        SECRET_KEY,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


def add_match(user1, user2, status="in_progress", held=0):
    match_id = str(uuid.uuid4())
    run_query(
        "INSERT INTO Matches (id,user1_id,user2_id,status,credits_held) VALUES (?,?,?,?,?)",
        (match_id, user1, user2, status, held),
    )
    return match_id


def add_event(host_id, title="Safety test event", credit_cost=0, status="open"):
    event_id = str(uuid.uuid4())
    starts_at = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()
    run_query(
        """
        INSERT INTO Events
            (id,host_id,title,description,skill_name,mode,city,starts_at,capacity,credit_cost,status)
        VALUES (?,?,?,'Temporary test event','Testing','online','Hyderabad',?,5,?,?)
        """,
        (event_id, host_id, title, starts_at, credit_cost, status),
    )
    return event_id


def add_participant(event_id, user_id, status="confirmed", held=0):
    run_query(
        "INSERT INTO EventParticipants (id,event_id,user_id,status,credits_held) VALUES (?,?,?,?,?)",
        (str(uuid.uuid4()), event_id, user_id, status, held),
    )


def test_report_validation_snapshot_deduplication_and_server_resolved_user(api, accounts):
    reporter, _ = accounts("Reporter")
    target, _ = accounts("Reported")
    stranger, _ = accounts("Stranger")
    match_id = add_match(reporter, target, "completed")
    message_id = str(uuid.uuid4())
    run_query(
        "INSERT INTO Messages (id,match_id,sender_id,content) VALUES (?,?,?,?)",
        (message_id, match_id, target, "Evidence that survives message deletion"),
    )

    spoofed = api.post(
        "/api/reports",
        headers=auth(reporter),
        json={
            "target_type": "message",
            "target_id": message_id,
            "reported_user_id": stranger,
            "reason": "harassment",
            "details": "Please review this.",
        },
    )
    assert spoofed.status_code == 201
    report_id = spoofed.json()["report_id"]
    row = fetch_query("SELECT * FROM Reports WHERE id = ?", (report_id,))[0]
    assert row["reported_user_id"] == target
    assert row["evidence_snapshot"] == "Evidence that survives message deletion"

    duplicate = api.post(
        "/api/reports",
        headers=auth(reporter),
        json={"target_type": "message", "target_id": message_id, "reason": "spam"},
    )
    assert duplicate.status_code == 409
    assert api.post(
        "/api/reports",
        headers=auth(reporter),
        json={"target_type": "user", "target_id": reporter, "reason": "other"},
    ).status_code == 422
    assert api.post(
        "/api/reports",
        headers=auth(reporter),
        json={"target_type": "user", "target_id": "missing-user", "reason": "other"},
    ).status_code == 404
    assert api.post(
        "/api/reports",
        headers=auth(stranger),
        json={"target_type": "message", "target_id": message_id, "reason": "other"},
    ).status_code == 403

    event_id = add_event(target, "Evidence event title")
    event_report = api.post(
        "/api/reports",
        headers=auth(reporter),
        json={"target_type": "event", "target_id": event_id, "reason": "unsafe_meetup"},
    )
    assert event_report.status_code == 201
    assert fetch_query(
        "SELECT evidence_snapshot FROM Reports WHERE id=?",
        (event_report.json()["report_id"],),
    )[0]["evidence_snapshot"] == "Evidence event title"
    add_participant(event_id, reporter)
    event_message_id = str(uuid.uuid4())
    run_query(
        "INSERT INTO EventMessages (id,event_id,sender_id,content) VALUES (?,?,?,?)",
        (event_message_id, event_id, target, "Group chat evidence snapshot"),
    )
    event_message_report = api.post(
        "/api/reports",
        headers=auth(reporter),
        json={
            "target_type": "event_message",
            "target_id": event_message_id,
            "reason": "inappropriate_content",
        },
    )
    assert event_message_report.status_code == 201
    assert fetch_query(
        "SELECT evidence_snapshot FROM Reports WHERE id=?",
        (event_message_report.json()["report_id"],),
    )[0]["evidence_snapshot"] == "Group chat evidence snapshot"
    assert api.post(
        "/api/reports",
        headers=auth(stranger),
        json={
            "target_type": "event_message",
            "target_id": event_message_id,
            "reason": "other",
        },
    ).status_code == 403


def test_websocket_requires_matching_authenticated_identity(api, accounts):
    user_id, _ = accounts("WebSocket owner")
    other_id, _ = accounts("WebSocket other")
    token = jwt.encode(
        {"sub": user_id, "jti": str(uuid.uuid4()), "exp": datetime.utcnow() + timedelta(minutes=30)},
        SECRET_KEY,
        algorithm="HS256",
    )

    with pytest.raises(WebSocketDisconnect) as unauthenticated:
        with api.websocket_connect(f"/api/ws/calls/{user_id}"):
            pass
    assert unauthenticated.value.code == 1008

    with pytest.raises(WebSocketDisconnect) as mismatched:
        with api.websocket_connect(
            f"/api/ws/calls/{other_id}?token={token}"
        ):
            pass
    assert mismatched.value.code == 1008

    with api.websocket_connect(f"/api/ws/calls/{user_id}?token={token}") as socket:
        socket.close()


def test_file_download_requires_match_participation_and_rejects_traversal(
    api, accounts, monkeypatch, tmp_path
):
    import main

    owner, _ = accounts("File owner")
    participant, _ = accounts("File participant")
    stranger, _ = accounts("File stranger")
    match_id = add_match(owner, participant, status="accepted")
    monkeypatch.setattr(main, "UPLOAD_DIR", str(tmp_path))

    stored_name = f"{uuid.uuid4()}.txt"
    (tmp_path / stored_name).write_text("private match file", encoding="utf-8")
    run_query(
        "INSERT INTO Messages (id,match_id,sender_id,content) VALUES (?,?,?,?)",
        (
            str(uuid.uuid4()),
            match_id,
            owner,
            json.dumps(
                {
                    "type": "file",
                    "stored_as": stored_name,
                    "filename": "notes.txt",
                    "ext": ".txt",
                }
            ),
        ),
    )

    owner_response = api.get(f"/api/files/{stored_name}", headers=auth(owner))
    assert owner_response.status_code == 200
    assert owner_response.content == b"private match file"
    assert owner_response.headers["content-disposition"].startswith("attachment;")
    assert owner_response.headers["x-content-type-options"] == "nosniff"
    assert api.get(
        f"/api/files/{stored_name}", headers=auth(participant)
    ).status_code == 200
    assert api.get(
        f"/api/files/{stored_name}", headers=auth(stranger)
    ).status_code == 403
    assert api.get(
        "/api/files/..%5C..%5Cmain.py", headers=auth(stranger)
    ).status_code == 404
    assert api.get("/api/files/not-a-generated-name.txt", headers=auth(owner)).status_code == 404
    assert api.get(f"/api/files/{stored_name}").status_code == 401


def test_event_detail_hides_exact_coordinates_and_learning_path_requires_match_member(
    api, accounts
):
    host, _ = accounts("Private event host")
    viewer, _ = accounts("Private event viewer")
    outsider, _ = accounts("Private event outsider")
    event_id = add_event(host)
    run_query(
        "UPDATE Events SET mode='in_person',lat=17.385,lon=78.4867,venue_name='Public hall' WHERE id=?",
        (event_id,),
    )
    match_id = add_match(host, viewer, status="accepted")
    run_query(
        "INSERT INTO LearningPaths (id,match_id,generated_for_user_id,skill_name,plan_json) VALUES (?,?,?,?,?)",
        (str(uuid.uuid4()), match_id, host, "Testing", "{}"),
    )

    public_detail = api.get(f"/api/events/{event_id}", headers=auth(viewer))
    assert public_detail.status_code == 200
    assert public_detail.json()["lat"] is None
    assert public_detail.json()["lon"] is None
    host_detail = api.get(f"/api/events/{event_id}", headers=auth(host))
    assert host_detail.status_code == 200
    assert host_detail.json()["lat"] == 17.385
    assert host_detail.json()["lon"] == 78.4867

    assert api.get(
        f"/api/matches/{match_id}/learning-path", headers=auth(outsider)
    ).status_code == 403
    assert api.get(
        f"/api/matches/{match_id}/learning-path", headers=auth(viewer)
    ).status_code == 200


def test_dismissed_reports_become_low_priority(api, accounts, monkeypatch):
    reporter, _ = accounts("Frequent Reporter")
    target_ids = [accounts(f"Target {i}")[0] for i in range(7)]
    admin, _ = accounts("Safety Admin")
    monkeypatch.setenv("SKILLSWAP_ADMIN_USER_IDS", admin)

    for index in range(5):
        report = api.post(
            "/api/reports",
            headers=auth(reporter),
            json={"target_type": "user", "target_id": target_ids[index], "reason": "other"},
        )
        assert report.status_code == 201
        resolved = api.post(
            f"/api/admin/reports/{report.json()['report_id']}/resolve",
            headers=auth(admin),
            json={"action": "dismiss"},
        )
        assert resolved.status_code == 200

    low_priority = api.post(
        "/api/reports",
        headers=auth(reporter),
        json={"target_type": "user", "target_id": target_ids[5], "reason": "spam"},
    )
    assert low_priority.status_code == 201
    assert fetch_query(
        "SELECT priority FROM Reports WHERE id=?",
        (low_priority.json()["report_id"],),
    )[0]["priority"] == "low"

def test_blocking_hides_matches_blocks_requests_messages_and_refunds(api, accounts, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    blocker, _ = accounts(
        "Blocker",
        offered=[{"skill_name": "Safety Guitar"}],
        needed=[{"skill_name": "Safety Cooking"}],
    )
    blocked, _ = accounts(
        "Blocked",
        offered=[{"skill_name": "Safety Cooking"}],
        needed=[{"skill_name": "Safety Guitar"}],
    )
    match_id = add_match(blocker, blocked, held=5)
    run_query("UPDATE Users SET wallet_balance=5 WHERE id=?", (blocker,))
    from agent.trust import recompute_trust

    recompute_trust(blocker, "block test baseline")
    recompute_trust(blocked, "block test baseline")
    reliability_before = fetch_query(
        "SELECT reliability_score FROM Users WHERE id=?", (blocker,)
    )[0]["reliability_score"]
    blocked_reliability_before = fetch_query(
        "SELECT reliability_score FROM Users WHERE id=?", (blocked,)
    )[0]["reliability_score"]
    reliability_completion_before = api.get(
        f"/api/users/{blocker}/trust", headers=auth(blocker)
    ).json()["reliability"]["completion"]["not_completed"]
    blocked_completion_before = api.get(
        f"/api/users/{blocked}/trust", headers=auth(blocked)
    ).json()["reliability"]["completion"]["not_completed"]
    event_id = add_event(blocked)
    blocker_event_id = add_event(blocker, title="Blocker's own event")

    response = api.post(
        "/api/blocks",
        headers=auth(blocker),
        json={"blocked_user_id": blocked},
    )
    assert response.status_code == 201
    assert api.get("/api/blocks", headers=auth(blocker)).json()["blocks"][0]["user_id"] == blocked

    match_results = api.post(
        "/api/matches",
        headers=auth(blocker),
        json={"needed_skill": "Safety Cooking", "offered_skill": "Safety Guitar"},
    )
    assert match_results.status_code == 200
    assert blocked not in {match["id"] for match in match_results.json()["matches"]}
    reverse_match_results = api.post(
        "/api/matches",
        headers=auth(blocked),
        json={"needed_skill": "Safety Guitar", "offered_skill": "Safety Cooking"},
    )
    assert reverse_match_results.status_code == 200
    assert blocker not in {match["id"] for match in reverse_match_results.json()["matches"]}

    exchange_request = api.post(
        "/api/exchange/request",
        headers=auth(blocker),
        json={"matched_user_id": blocked, "compatibility_score": 80, "ai_reasoning": "test"},
    )
    assert exchange_request.status_code == 403
    assert exchange_request.json()["detail"] == "This action is unavailable."
    message = api.post(
        f"/api/chat/{match_id}/send",
        headers=auth(blocker),
        json={"content": "blocked"},
    )
    assert message.status_code == 403
    assert message.json()["detail"] == "This action is unavailable."
    assert event_id not in {
        event["id"]
        for event in api.get("/api/events", headers=auth(blocker)).json()["events"]
    }
    assert blocker_event_id not in {
        event["id"]
        for event in api.get("/api/events", headers=auth(blocked)).json()["events"]
    }
    assert api.post(
        f"/api/events/{event_id}/join", headers=auth(blocker)
    ).status_code == 403
    assert api.post(
        f"/api/events/{blocker_event_id}/join", headers=auth(blocked)
    ).status_code == 403

    state = fetch_query(
        "SELECT status,credits_held,cancelled_by,cancel_reason FROM Matches WHERE id=?",
        (match_id,),
    )[0]
    assert state == {
        "status": "cancelled",
        "credits_held": 0,
        "cancelled_by": blocker,
        "cancel_reason": "user blocked",
    }
    assert fetch_query("SELECT wallet_balance FROM Users WHERE id=?", (blocker,))[0][
        "wallet_balance"
    ] == 10
    assert fetch_query(
        "SELECT wallet_balance FROM Users WHERE id=?", (blocker,)
    )[0]["wallet_balance"] + state["credits_held"] == 10
    reliability_after = recompute_trust(blocker, "block test")["reliability_score"]
    blocked_reliability_after = recompute_trust(blocked, "block test")["reliability_score"]
    assert reliability_after == reliability_before
    assert blocked_reliability_after == blocked_reliability_before
    assert api.get(
        f"/api/users/{blocker}/trust", headers=auth(blocker)
    ).json()["reliability"]["completion"]["not_completed"] == reliability_completion_before
    assert api.get(
        f"/api/users/{blocked}/trust", headers=auth(blocked)
    ).json()["reliability"]["completion"]["not_completed"] == blocked_completion_before
    assert api.delete(f"/api/blocks/{blocked}", headers=auth(blocker)).status_code == 200


def test_auto_warn_three_reporters_and_hook_failures_are_non_blocking(api, accounts, monkeypatch):
    target, _ = accounts("Three Reporter Target")
    reporters = [accounts(f"Reporter {index}")[0] for index in range(3)]
    admin, _ = accounts("Hook Failure Admin")
    monkeypatch.setenv("SKILLSWAP_ADMIN_USER_IDS", admin)
    import agent.fraud
    import agent.push

    def fail(*args, **kwargs):
        raise RuntimeError("simulated optional integration failure")

    monkeypatch.setattr(agent.fraud, "create_fraud_flag", fail)
    monkeypatch.setattr(agent.push, "send_push_to_user", fail)
    report_ids = []
    for reporter in reporters:
        response = api.post(
            "/api/reports",
            headers=auth(reporter),
            json={"target_type": "user", "target_id": target, "reason": "spam"},
        )
        assert response.status_code == 201
        report_ids.append(response.json()["report_id"])

    assert fetch_query(
        "SELECT moderation_status FROM Users WHERE id=?", (target,)
    )[0]["moderation_status"] == "warned"
    assert fetch_query(
        "SELECT COUNT(*) AS count FROM Reports WHERE id IN (?,?,?)",
        tuple(report_ids),
    )[0]["count"] == 3
    assert fetch_query(
        "SELECT COUNT(*) AS count FROM FraudFlags WHERE user_id=? AND flag_type='multiple_independent_reports'",
        (target,),
    )[0]["count"] == 0
    resolved = api.post(
        f"/api/admin/reports/{report_ids[0]}/resolve",
        headers=auth(admin),
        json={"action": "warn", "admin_note": "Reviewed"},
    )
    assert resolved.status_code == 200
    assert fetch_query(
        "SELECT resolution_action FROM Reports WHERE id=?", (report_ids[0],)
    )[0]["resolution_action"] == "warn"


def test_three_independent_reporters_create_watch_flag_and_priority(api, accounts, monkeypatch):
    target, _ = accounts("Watch Target")
    reporters = [accounts(f"Independent Reporter {index}")[0] for index in range(3)]
    for reporter in reporters:
        response = api.post(
            "/api/reports",
            headers=auth(reporter),
            json={"target_type": "user", "target_id": target, "reason": "spam"},
        )
        assert response.status_code == 201

    user = fetch_query(
        "SELECT moderation_status,fraud_flag FROM Users WHERE id=?", (target,)
    )[0]
    assert user == {"moderation_status": "warned", "fraud_flag": "watch"}
    assert user["moderation_status"] != "suspended"
    assert fetch_query(
        "SELECT COUNT(*) AS count FROM FraudFlags WHERE user_id=? AND flag_type='multiple_independent_reports' AND severity='watch' AND resolved_at IS NULL",
        (target,),
    )[0]["count"] == 1
    admin, _ = accounts("Watch Review Admin")
    monkeypatch.setenv("SKILLSWAP_ADMIN_USER_IDS", admin)
    queue = api.get("/api/admin/reports?status=open&reason=spam", headers=auth(admin))
    assert queue.status_code == 200
    assert sum(report["priority"] == "high" for report in queue.json()["reports"]) >= 3
    assert fetch_query(
        "SELECT moderation_status FROM Users WHERE id=?", (target,)
    )[0]["moderation_status"] == "warned"


def test_admin_actions_and_suspended_enforcement_refund_event_credits(api, accounts, monkeypatch):
    reporter, _ = accounts("Suspension Reporter")
    admin, _ = accounts("Moderation Admin")
    suspended, suspended_email = accounts("Suspended User")
    attendee, _ = accounts("Event Attendee")
    event_host, _ = accounts("Independent Event Host")
    other, _ = accounts("Exchange Partner")
    monkeypatch.setenv("SKILLSWAP_ADMIN_USER_IDS", admin)

    event_id = add_event(suspended, credit_cost=3)
    add_participant(event_id, attendee, held=3)
    second_event_id = add_event(event_host, "Suspended attendee chat event")
    add_participant(second_event_id, suspended)
    run_query("UPDATE Users SET wallet_balance=7 WHERE id=?", (attendee,))
    assert fetch_query(
        "SELECT wallet_balance FROM Users WHERE id=?", (attendee,)
    )[0]["wallet_balance"] + fetch_query(
        "SELECT credits_held FROM EventParticipants WHERE event_id=? AND user_id=?",
        (event_id, attendee),
    )[0]["credits_held"] == 10
    match_id = add_match(suspended, other, "completed")
    report = api.post(
        "/api/reports",
        headers=auth(reporter),
        json={"target_type": "user", "target_id": suspended, "reason": "fake_profile"},
    ).json()["report_id"]

    assert api.get("/api/admin/reports", headers=auth(reporter)).status_code == 403
    assert api.get("/api/admin/reports", headers=auth(admin)).status_code == 200
    assert api.get(
        f"/api/admin/reports/{report}", headers=auth(admin)
    ).json()["reporter_id"] == reporter
    assert api.post(
        f"/api/admin/reports/{report}/resolve",
        headers=auth(admin),
        json={"action": "suspend", "admin_note": "Repeated impersonation reports"},
    ).status_code == 200

    login = api.post(
        "/api/auth/login",
        json={"email": suspended_email, "password": "safety-test-password"},
    )
    assert login.status_code == 200
    suspended_headers = {"Authorization": f"Bearer {login.json()['token']}"}
    dashboard = api.get("/api/dashboard", headers=suspended_headers)
    assert dashboard.status_code == 200
    assert dashboard.json()["user"]["moderation_status"] == "suspended"
    assert reporter not in str(dashboard.json())

    assert api.post(
        "/api/exchange/request",
        headers=suspended_headers,
        json={"matched_user_id": other, "compatibility_score": 50, "ai_reasoning": "test"},
    ).status_code == 403
    create_event = api.post(
        "/api/events",
        headers=suspended_headers,
        json={
            "title": "Blocked event",
            "description": "Suspension event check",
            "skill_name": "Cooking",
            "mode": "online",
            "starts_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            "capacity": 4,
        },
    )
    assert create_event.status_code == 403
    assert api.post(
        f"/api/events/{event_id}/join", headers=suspended_headers
    ).status_code == 403
    assert api.post(
        f"/api/events/{second_event_id}/messages",
        headers=suspended_headers,
        json={"content": "should be blocked"},
    ).status_code == 403
    assert api.post(
        f"/api/chat/{match_id}/send",
        headers=suspended_headers,
        json={"content": "should be blocked"},
    ).status_code == 403
    assert api.post(
        f"/api/exchange/{match_id}/rate",
        headers=suspended_headers,
        json={"skill_rating": 5},
    ).status_code == 403

    event_state = fetch_query(
        "SELECT status FROM Events WHERE id=?", (event_id,)
    )[0]["status"]
    attendee_state = fetch_query(
        "SELECT status,credits_held FROM EventParticipants WHERE event_id=? AND user_id=?",
        (event_id, attendee),
    )[0]
    attendee_balance = fetch_query(
        "SELECT wallet_balance FROM Users WHERE id=?", (attendee,)
    )[0]["wallet_balance"]
    assert event_state == "cancelled"
    assert attendee_state == {"status": "cancelled", "credits_held": 0}
    assert attendee_balance == 10
    assert attendee_balance + attendee_state["credits_held"] == 10
    assert api.post(
        f"/api/admin/reports/{report}/resolve",
        headers=auth(admin),
        json={"action": "suspend", "admin_note": "Repeated impersonation reports"},
    ).status_code == 409
    assert fetch_query(
        "SELECT wallet_balance FROM Users WHERE id=?", (attendee,)
    )[0]["wallet_balance"] == 10
    target_notifications = fetch_query(
        "SELECT content FROM Notifications WHERE user_id=?", (suspended,)
    )
    assert reporter not in str(target_notifications)
    assert "reporter" not in str(target_notifications).lower()
    assert api.post(
        f"/api/admin/users/{suspended}/unsuspend", headers=auth(reporter)
    ).status_code == 403
    assert api.post(
        f"/api/admin/users/{suspended}/unsuspend", headers=auth(admin)
    ).status_code == 200
    assert fetch_query(
        "SELECT moderation_status FROM Users WHERE id=?", (suspended,)
    )[0]["moderation_status"] is None


def test_warn_and_suspend_never_expose_reporter_to_reported_user(
    api, accounts, monkeypatch
):
    reporter, reporter_email = accounts("Private Reporter")
    target, target_email = accounts("Private Report Target")
    admin, _ = accounts("Privacy Review Admin")
    monkeypatch.setenv("SKILLSWAP_ADMIN_USER_IDS", admin)

    def report_and_resolve(action):
        created = api.post(
            "/api/reports",
            headers=auth(reporter),
            json={"target_type": "user", "target_id": target, "reason": "other"},
        )
        assert created.status_code == 201
        resolved = api.post(
            f"/api/admin/reports/{created.json()['report_id']}/resolve",
            headers=auth(admin),
            json={"action": action, "admin_note": "Reviewed by administration"},
        )
        assert resolved.status_code == 200

    report_and_resolve("warn")
    report_and_resolve("suspend")

    notifications = fetch_query(
        "SELECT content FROM Notifications WHERE user_id=?", (target,)
    )
    notification_text = str(notifications)
    assert reporter not in notification_text
    assert reporter_email not in notification_text
    assert "private reporter" not in notification_text.lower()
    assert "we reviewed your report" not in notification_text.lower()

    target_login = api.post(
        "/api/auth/login",
        json={"email": target_email, "password": "safety-test-password"},
    )
    assert target_login.status_code == 200
    target_headers = {"Authorization": f"Bearer {target_login.json()['token']}"}
    endpoints = [
        ("/api/dashboard", "GET", None),
        ("/api/exchange/pending", "GET", None),
        ("/api/exchange/history", "GET", None),
        ("/api/chat/rooms", "GET", None),
        ("/api/events", "GET", None),
        ("/api/events/mine", "GET", None),
        ("/api/blocks", "GET", None),
        (f"/api/users/{reporter}/trust", "GET", None),
        ("/api/admin/reports", "GET", None),
    ]
    for path, method, body in endpoints:
        response = api.request(
            method, path, headers=target_headers, json=body
        )
        if path == "/api/admin/reports":
            assert response.status_code == 403
            continue
        assert response.status_code == 200, (path, response.text)
        response_text = response.text.lower()
        assert reporter.lower() not in response_text, path
        assert reporter_email.lower() not in response_text, path
        assert "private reporter" not in response_text, path


def test_report_limit_counts_rolling_day(api, accounts):
    reporter, _ = accounts("Rate Limited Reporter")
    target, _ = accounts("Rate Limit Target")
    now = datetime.utcnow().isoformat()
    for index in range(10):
        run_query(
            """
            INSERT INTO Reports
                (id,reporter_id,target_type,target_id,reported_user_id,reason,status,created_at)
            VALUES (?,?,'user',?,?, 'other','dismissed',?)
            """,
            (str(uuid.uuid4()), reporter, f"past-{index}", target, now),
        )
    response = api.post(
        "/api/reports",
        headers=auth(reporter),
        json={"target_type": "user", "target_id": target, "reason": "other"},
    )
    assert response.status_code == 429
