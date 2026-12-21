"""Seed eight fictional local demo accounts; their shared demo-only password is printed on success."""

import argparse
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

DEMO_PASSWORD = "SkillSwapDemo-2026!"
EMAIL_DOMAIN = "@seed.skillswap.demo"

PROFILES = [
    {
        "key": "aster01",
        "name": "Ananya Reddy",
        "city": "Hyderabad",
        "lat": 17.3850,
        "lon": 78.4867,
        "language": "English",
        "bio": "Enjoys practical software projects and collaborative design sessions.",
        "offered": [
            {"skill_name": "Python", "description": "Small automation and data scripts", "level": "intermediate", "category": "Programming"},
            {"skill_name": "FastAPI", "description": "Build and test compact web APIs", "level": "intermediate", "category": "Programming"},
        ],
        "needed": [
            {"skill_name": "UI design", "description": "Accessible layouts and visual hierarchy", "level": "beginner", "category": "Design"},
            {"skill_name": "Java", "description": "Core language fundamentals", "level": "beginner", "category": "Programming"},
        ],
    },
    {
        "key": "beryl02",
        "name": "Rohit Verma",
        "city": "Secunderabad",
        "lat": 17.4399,
        "lon": 78.4983,
        "language": "Telugu",
        "bio": "Likes making clear interfaces and learning through short projects.",
        "offered": [
            {"skill_name": "UI design", "description": "Wireframes and responsive page layouts", "level": "intermediate", "category": "Design"},
            {"skill_name": "Web development", "description": "Responsive HTML and CSS foundations", "level": "intermediate", "category": "Programming"},
        ],
        "needed": [
            {"skill_name": "Python", "description": "Functions, files, and small scripts", "level": "beginner", "category": "Programming"},
            {"skill_name": "Excel", "description": "Formulas and spreadsheet organization", "level": "beginner", "category": "Business"},
        ],
    },
    {
        "key": "cinder03",
        "name": "Sneha Kulkarni",
        "city": "Warangal",
        "lat": 17.9689,
        "lon": 79.5941,
        "language": "Hindi",
        "bio": "Interested in music practice, simple recipes, and patient skill sharing.",
        "offered": [
            {"skill_name": "Guitar", "description": "Beginner chords and steady rhythm practice", "level": "intermediate", "category": "Music"},
        ],
        "needed": [
            {"skill_name": "Cooking", "description": "Everyday vegetarian meals", "level": "beginner", "category": "Cooking"},
            {"skill_name": "Python", "description": "A gentle introduction to programming", "level": "beginner", "category": "Programming"},
        ],
    },
    {
        "key": "dapple04",
        "name": "Arjun Rao",
        "city": "Karimnagar",
        "lat": 18.4386,
        "lon": 79.1288,
        "language": "Telugu",
        "bio": "Enjoys food experiments and conversational language practice.",
        "offered": [
            {"skill_name": "Cooking", "description": "Simple regional dishes and kitchen basics", "level": "intermediate", "category": "Cooking"},
            {"skill_name": "Spoken English", "description": "Friendly conversation and pronunciation practice", "level": "intermediate", "category": "Languages"},
        ],
        "needed": [
            {"skill_name": "Guitar", "description": "Basic chords and song practice", "level": "beginner", "category": "Music"},
            {"skill_name": "Excel", "description": "Useful formulas and clean tables", "level": "beginner", "category": "Business"},
        ],
    },
    {
        "key": "ember05",
        "name": "Kavya Nair",
        "city": "Hyderabad",
        "lat": 17.4065,
        "lon": 78.4772,
        "language": "English",
        "bio": "Likes tidy spreadsheets, gentle movement, and structured practice.",
        "offered": [
            {"skill_name": "Excel", "description": "Formulas, sorting, and practical templates", "level": "intermediate", "category": "Business"},
            {"skill_name": "Yoga", "description": "Beginner-friendly mobility and breathing", "level": "intermediate", "category": "Fitness"},
        ],
        "needed": [
            {"skill_name": "Spoken English", "description": "Build confidence in everyday conversation", "level": "beginner", "category": "Languages"},
            {"skill_name": "Python", "description": "Introductory programming practice", "level": "beginner", "category": "Programming"},
        ],
    },
    {
        "key": "fable06",
        "name": "Ishaan Mehta",
        "city": "Warangal",
        "lat": 17.9750,
        "lon": 79.6010,
        "language": "Urdu",
        "bio": "Enjoys photography walks, stretching routines, and learning code.",
        "offered": [
            {"skill_name": "Photography", "description": "Composition and natural-light basics", "level": "intermediate", "category": "Photography"},
            {"skill_name": "Yoga", "description": "Foundational poses and safe movement", "level": "beginner", "category": "Fitness"},
        ],
        "needed": [
            {"skill_name": "Java", "description": "Classes and object-oriented basics", "level": "beginner", "category": "Programming"},
            {"skill_name": "Python", "description": "Hands-on beginner exercises", "level": "beginner", "category": "Programming"},
        ],
    },
    {
        "key": "glimmer07",
        "name": "Meera Joshi",
        "city": "Karimnagar",
        "lat": 18.4400,
        "lon": 79.1300,
        "language": "Telugu",
        "bio": "Enjoys explaining language patterns and building small applications.",
        "offered": [
            {"skill_name": "Java", "description": "Core syntax and object-oriented practice", "level": "intermediate", "category": "Programming"},
            {"skill_name": "Telugu tutoring", "description": "Reading, vocabulary, and conversation", "level": "advanced", "category": "Languages"},
        ],
        "needed": [
            {"skill_name": "Photography", "description": "Camera settings and composition", "level": "beginner", "category": "Photography"},
            {"skill_name": "Web development", "description": "Modern page structure and styling", "level": "beginner", "category": "Programming"},
        ],
    },
    {
        "key": "harbor08",
        "name": "Aditya Iyer",
        "city": "Hyderabad",
        "lat": 17.3900,
        "lon": 78.4900,
        "language": "Hindi",
        "bio": "Enjoys collaborative web projects and sharing approachable recipes.",
        "offered": [
            {"skill_name": "Web development", "description": "Responsive pages and accessible structure", "level": "intermediate", "category": "Programming"},
            {"skill_name": "Cooking", "description": "Simple home-style meals and preparation", "level": "intermediate", "category": "Cooking"},
        ],
        "needed": [
            {"skill_name": "Telugu tutoring", "description": "Useful phrases and conversation practice", "level": "beginner", "category": "Languages"},
            {"skill_name": "Guitar", "description": "Introductory chords and strumming", "level": "beginner", "category": "Music"},
        ],
    },
]

COMPLETED_EXCHANGES = [
    ("aster01", "beryl02", "Python", "UI design", (5, 5), 4),
    ("cinder03", "dapple04", "Guitar", "Cooking", (4, 5), 11),
    ("dapple04", "ember05", "Spoken English", "Excel", (3, 4), 18),
    ("fable06", "glimmer07", "Photography", "Java", (5, 4), 25),
    ("glimmer07", "harbor08", "Telugu tutoring", "Web development", (4, 3), 32),
    ("harbor08", "cinder03", "Cooking", "Guitar", (5, 5), 39),
    ("aster01", "fable06", "Python", "Photography", (3, 3), 47),
    ("ember05", "beryl02", "Excel", "UI design", (4, 4), 55),
]


def _email(profile: dict) -> str:
    return profile["key"] + EMAIL_DOMAIN


def _require_success(response, expected_status: int, action: str) -> dict:
    if response.status_code != expected_status:
        raise RuntimeError(
            f"{action} failed ({response.status_code}): {response.text}"
        )
    return response.json()


def _run_demo(target_path: Path, args) -> None:
    from agent.memory import (
        SQLITE_PATH,
        create_user_with_skills,
        delete_user_cascade,
        fetch_query,
        run_query,
    )

    if Path(SQLITE_PATH).resolve() != target_path:
        raise RuntimeError(f"Imported database path differs from printed path: {SQLITE_PATH}")

    emails = [_email(profile) for profile in PROFILES]
    existing = fetch_query(
        "SELECT id, email FROM Users WHERE lower(email) IN ("
        + ",".join("?" for _ in emails)
        + ")",
        tuple(emails),
    )
    existing_by_email = {row["email"].lower(): row["id"] for row in existing}
    unknown_seed_emails = sorted(set(existing_by_email) - set(email.lower() for email in emails))
    if unknown_seed_emails:
        raise RuntimeError("Unexpected demo email rows found; refusing to alter them.")

    if args.reset:
        print(f"Would remove {len(existing)} demo users.")
        if args.dry_run:
            return
        for row in existing:
            delete_user_cascade(row["id"])
        print(f"Removed {len(existing)} demo users and their related records.")
        return

    if existing:
        if len(existing) == len(PROFILES) and set(existing_by_email) == {
            email.lower() for email in emails
        }:
            print("All eight demo users already exist; no changes made.")
            print(f"Demo password: {DEMO_PASSWORD}")
            return
        raise RuntimeError(
            "A partial demo set exists. Run with --reset --yes before seeding again."
        )

    print("Would create eight users, eight completed exchanges, two in progress,")
    print("two pending requests, one cancelled request, and two upcoming events.")
    print("Demo emails:", ", ".join(emails))
    if args.dry_run:
        return

    os.environ["SKILLSWAP_SKIP_STARTUP_MUTATIONS"] = "1"
    os.environ.setdefault("SECRET_KEY", "skillswap-demo-seed-local-key-2026")
    from fastapi.testclient import TestClient
    from main import app, hash_password

    client = TestClient(app)
    seed_ids = {}
    created_ids = []
    try:
        password_hash = hash_password(DEMO_PASSWORD)
        for profile in PROFILES:
            user_id = str(uuid.uuid4())
            created = create_user_with_skills(
                user_id=user_id,
                name=profile["name"],
                email=_email(profile),
                password_hash=password_hash,
                city=profile["city"],
                lat=profile["lat"],
                lon=profile["lon"],
                bio=profile["bio"],
                preferred_language=profile["language"],
                skills_offered=profile["offered"],
                offered_level="beginner",
                skills_needed=profile["needed"],
                needed_level="beginner",
            )
            seed_ids[profile["key"]] = created
            created_ids.append(created)

        tokens = {}
        for profile in PROFILES:
            response = client.post(
                "/api/auth/login",
                json={"email": _email(profile), "password": DEMO_PASSWORD},
            )
            tokens[profile["key"]] = _require_success(response, 200, "Demo login")["token"]

        initial_wallets = fetch_query(
            f"SELECT wallet_balance FROM Users WHERE id IN ({','.join('?' for _ in created_ids)})",
            tuple(created_ids),
        )
        if len(initial_wallets) != 8 or any(row["wallet_balance"] != 10 for row in initial_wallets):
            raise RuntimeError("Seed registration did not initialize every wallet to 10 credits.")

        def request_exchange(requester: str, receiver: str, offer: str, need: str) -> str:
            response = client.post(
                "/api/exchange/request",
                headers={"Authorization": f"Bearer {tokens[requester]}"},
                json={
                    "matched_user_id": seed_ids[receiver],
                    "compatibility_score": 90.0,
                    "ai_reasoning": (
                        f"You can share {offer} with this member, while they can help you "
                        f"with {need}."
                    ),
                },
            )
            return _require_success(response, 200, "Create exchange request")["match_id"]

        def accept_exchange(match_id: str, acceptor: str) -> None:
            response = client.post(
                f"/api/exchange/accept/{match_id}",
                headers={"Authorization": f"Bearer {tokens[acceptor]}"},
            )
            _require_success(response, 200, "Accept exchange")

        def complete_exchange(requester: str, acceptor: str, match_id: str) -> None:
            first = client.post(
                f"/api/exchange/{match_id}/confirm",
                headers={"Authorization": f"Bearer {tokens[requester]}"},
            )
            _require_success(first, 200, "First exchange confirmation")
            second = client.post(
                f"/api/exchange/{match_id}/confirm",
                headers={"Authorization": f"Bearer {tokens[acceptor]}"},
            )
            _require_success(second, 200, "Second exchange confirmation")

        for requester, acceptor, offer, need, ratings, days_ago in COMPLETED_EXCHANGES:
            match_id = request_exchange(requester, acceptor, offer, need)
            accept_exchange(match_id, acceptor)
            complete_exchange(requester, acceptor, match_id)
            reviewer = acceptor if days_ago % 2 else requester
            rating = client.post(
                f"/api/exchange/{match_id}/rate",
                headers={"Authorization": f"Bearer {tokens[reviewer]}"},
                json={
                    "skill_rating": ratings[0],
                    "reliability_rating": ratings[1],
                    "review_text": f"Helpful {offer.lower()} practice and a clear plan.",
                },
            )
            _require_success(rating, 201, "Rate completed exchange")
            completed_at = (
                datetime.now(timezone.utc) - timedelta(days=days_ago)
            ).isoformat()
            created_at = (
                datetime.now(timezone.utc) - timedelta(days=days_ago + 2)
            ).isoformat()
            run_query(
                "UPDATE Matches SET created_at=?,completed_at=? WHERE id=?",
                (created_at, completed_at, match_id),
            )
            run_query(
                "UPDATE ExchangeHistory SET completed_at=? WHERE match_id=?",
                (completed_at, match_id),
            )
            run_query(
                "UPDATE Ratings SET created_at=? WHERE exchange_id=?",
                (completed_at, match_id),
            )

        in_progress = []
        for requester, acceptor, offer, need in (
            ("ember05", "aster01", "Excel", "Python"),
            ("glimmer07", "aster01", "Java", "Java"),
        ):
            match_id = request_exchange(requester, acceptor, offer, need)
            accept_exchange(match_id, acceptor)
            in_progress.append((requester, acceptor, match_id))

        for requester, acceptor, match_id in in_progress:
            for sender, content in (
                (requester, "I have outlined a short practice plan for our first session."),
                (acceptor, "Great, I can bring a small example to work through together."),
            ):
                response = client.post(
                    f"/api/chat/{match_id}/send",
                    headers={"Authorization": f"Bearer {tokens[sender]}"},
                    json={"content": content},
                )
                _require_success(response, 200, "Send demo exchange message")

        for requester, acceptor, offer, need in (
            ("harbor08", "fable06", "Web development", "Photography"),
            ("cinder03", "ember05", "Guitar", "Yoga"),
        ):
            request_exchange(requester, acceptor, offer, need)

        cancelled_id = request_exchange("harbor08", "beryl02", "Cooking", "Web development")
        accept_exchange(cancelled_id, "beryl02")
        cancelled = client.post(
            f"/api/exchange/{cancelled_id}/cancel",
            headers={"Authorization": f"Bearer {tokens['beryl02']}"},
        )
        _require_success(cancelled, 200, "Cancel demo exchange")

        from agent.events import create_event, join_event

        starts_at = (datetime.now(timezone.utc) + timedelta(days=6)).isoformat()
        in_person_event = create_event(
            seed_ids["aster01"],
            {
                "title": "Community UI Sketching Session",
                "description": "A friendly practice session for interface sketches and feedback.",
                "skill_name": "UI design",
                "category": "Design",
                "level": "all",
                "mode": "in_person",
                "city": "Hyderabad",
                "venue_name": "Public library community room",
                "venue_address": "Hyderabad",
                "lat": 17.3850,
                "lon": 78.4867,
                "starts_at": starts_at,
                "duration_minutes": 75,
                "capacity": 6,
                "credit_cost": 0,
            },
        )
        join_event(in_person_event["id"], seed_ids["beryl02"])
        join_event(in_person_event["id"], seed_ids["cinder03"])

        online_event = create_event(
            seed_ids["dapple04"],
            {
                "title": "Online Spoken English Practice",
                "description": "A relaxed video-call session for everyday conversation practice.",
                "skill_name": "Spoken English",
                "category": "Languages",
                "level": "all",
                "mode": "online",
                "city": "Karimnagar",
                "starts_at": (
                    datetime.now(timezone.utc) + timedelta(days=12)
                ).isoformat(),
                "duration_minutes": 60,
                "capacity": 6,
                "credit_cost": 0,
            },
        )
        join_event(online_event["id"], seed_ids["ember05"])
        join_event(online_event["id"], seed_ids["fable06"])

        from agent.gamification import (
            award_event_badges,
            check_and_award_badges,
            seed_badges,
            update_streak,
        )
        from agent.trust import recompute_all

        seed_badges()
        recomputed = recompute_all(user_ids=created_ids)
        for user_id in created_ids:
            update_streak(user_id)
            check_and_award_badges(user_id)
            award_event_badges(user_id)

        placeholders = ",".join("?" for _ in created_ids)
        fraud_rows = fetch_query(
            f"SELECT id,user_id,flag_type FROM FraudFlags WHERE user_id IN ({placeholders})",
            tuple(created_ids),
        )
        if fraud_rows:
            raise RuntimeError(f"Unexpected fraud flags for demo users: {fraud_rows}")

        users = fetch_query(
            f"SELECT id,wallet_balance,fraud_flag FROM Users WHERE id IN ({placeholders})",
            tuple(created_ids),
        )
        if len(users) != 8 or any(user["wallet_balance"] < 0 for user in users):
            raise RuntimeError("Unexpected demo user or wallet data.")
        held_matches = fetch_query(
            f"""
            SELECT COALESCE(SUM(credits_held),0) AS held FROM Matches
            WHERE status='in_progress'
              AND (user1_id IN ({placeholders}) OR user2_id IN ({placeholders}))
            """,
            tuple(created_ids) * 2,
        )[0]["held"]
        wallet_total = sum(user["wallet_balance"] for user in users)
        held_events = fetch_query(
            f"SELECT COALESCE(SUM(credits_held),0) AS held FROM EventParticipants WHERE user_id IN ({placeholders})",
            tuple(created_ids),
        )[0]["held"]
        if wallet_total + held_matches + held_events != 80:
            raise RuntimeError(
                "Demo credit ledger is unbalanced: "
                f"wallets={wallet_total}, match escrow={held_matches}, event escrow={held_events}"
            )

        print("Created 8 demo users with 31 described skills.")
        print("Created 8 completed exchanges, 2 in progress, 2 pending, and 1 cancelled.")
        print("Created 2 upcoming events, each with 2 confirmed attendees.")
        print(f"Recomputed trust for {recomputed} demo users; badges and streaks updated.")
        print(f"Demo password: {DEMO_PASSWORD}")
    except Exception:
        for user_id in created_ids:
            delete_user_cascade(user_id)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="Remove only this script's demo users.")
    parser.add_argument("--dry-run", action="store_true", help="Print the planned operation without changing data.")
    parser.add_argument("--yes", action="store_true", help="Confirm changes to the printed target database.")
    args = parser.parse_args()

    target_path = Path(
        os.environ.get(
            "SKILLSWAP_SQLITE_PATH",
            REPOSITORY_ROOT / "data" / "hyperlocal.db",
        )
    ).resolve()
    print(f"Target database: {target_path}", flush=True)
    if not args.yes:
        raise SystemExit("Refusing to run without --yes after printing the target database path.")

    _run_demo(target_path, args)


if __name__ == "__main__":
    main()
