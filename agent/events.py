"""
Group Skill Events Module

Credit handling summary:
- join: user balance -> held on the participant row
- leave/cancel: held -> back to user
- completion (Part B): held -> host balance
"""

import os
import json
import uuid
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any
from fastapi import HTTPException

from agent.memory import SQLITE_PATH, _get_conn, fetch_query, run_query
from agent.distance import format_distance
from agent.location import INVALID_LOCATION_MESSAGE, is_valid_location
from agent.tools import haversine, chat_moderation

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Schema Initialization
# ---------------------------------------------------------------------------
def init_events_tables():
    """Ensure Events and EventParticipants tables exist."""
    conn = _get_conn()
    try:
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS Events (
                id TEXT PRIMARY KEY,
                host_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                skill_name TEXT NOT NULL,
                category TEXT,
                level TEXT DEFAULT 'all',
                mode TEXT NOT NULL,
                city TEXT,
                venue_name TEXT,
                venue_address TEXT,
                lat REAL,
                lon REAL,
                starts_at TIMESTAMP NOT NULL,
                duration_minutes INTEGER DEFAULT 60,
                capacity INTEGER NOT NULL,
                credit_cost INTEGER DEFAULT 0,
                status TEXT DEFAULT 'open',
                cancel_reason TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP,
                FOREIGN KEY (host_id) REFERENCES Users(id)
            );
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS EventParticipants (
                id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                status TEXT NOT NULL,
                credits_held INTEGER DEFAULT 0,
                waitlist_position INTEGER,
                joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                reminder_sent INTEGER DEFAULT 0,
                FOREIGN KEY (event_id) REFERENCES Events(id),
                FOREIGN KEY (user_id) REFERENCES Users(id),
                UNIQUE (event_id, user_id)
            );
        """)
        c.execute("CREATE INDEX IF NOT EXISTS idx_events_starts_at ON Events(starts_at);")
        c.execute("CREATE INDEX IF NOT EXISTS idx_events_status ON Events(status);")
        c.execute("CREATE INDEX IF NOT EXISTS idx_events_host_id ON Events(host_id);")
        c.execute("CREATE INDEX IF NOT EXISTS idx_event_parts_event ON EventParticipants(event_id, status);")
        c.execute("CREATE INDEX IF NOT EXISTS idx_event_parts_user ON EventParticipants(user_id);")
        conn.commit()
    finally:
        conn.close()


init_events_tables()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _host_trust_dict(ev: Dict[str, Any], include_bio: bool = False) -> Dict[str, Any]:
    """Build host summary dict including split trust fields."""
    from agent.trust import IS_NEW_THRESHOLD
    sc = ev.get("host_skill_rating_count") or 0
    rc = ev.get("host_reliability_event_count") or 0
    d = {
        "id": ev["host_id"],
        "name": ev["host_name"],
        "trust_score": ev.get("host_trust_score") or 0.0,
        "skill_quality_score": ev.get("host_skill_quality_score"),
        "reliability_score": ev.get("host_reliability_score"),
        "is_new": (sc + rc) < IS_NEW_THRESHOLD,
    }
    if include_bio:
        d["bio"] = ev.get("host_bio")
    return d


def parse_iso_datetime(dt_str: str) -> datetime:
    """Parse ISO string into a timezone-aware UTC datetime."""
    clean_str = dt_str.replace("Z", "+00:00").replace(" ", "T")
    dt = datetime.fromisoformat(clean_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt


def send_event_notification(user_id: str, content: str, title: str = "SkillSwap Events"):
    """Create in-app notification and trigger push alert if available."""
    try:
        notif_id = str(uuid.uuid4())
        run_query("INSERT INTO Notifications (id, user_id, content) VALUES (?, ?, ?)", (notif_id, user_id, content))
    except Exception as e:
        logger.error(f"Failed to insert event notification: {e}")

    try:
        from agent.push import send_push_to_user
        send_push_to_user(user_id, title, content, {"url": "/#events"})
    except Exception as e:
        logger.debug(f"Push notification skipped: {e}")


def get_user_profile(user_id: str) -> Optional[Dict[str, Any]]:
    rows = fetch_query(
        "SELECT id, name, city, lat, lon, trust_score, wallet_balance, fraud_flag FROM Users WHERE id = ?",
        (user_id,),
    )
    return rows[0] if rows else None


def run_moderation(text: str) -> dict:
    """Run moderation using chat_moderation tool safely."""
    try:
        from agent.tools import chat_moderation
        if hasattr(chat_moderation, "func"):
            return chat_moderation.func(text)
        elif hasattr(chat_moderation, "invoke"):
            return chat_moderation.invoke({"message": text})
        elif callable(chat_moderation):
            return chat_moderation(text)
    except Exception as e:
        logger.warning(f"Moderation check skipped: {e}")
    return {"is_flagged": False}


# ---------------------------------------------------------------------------
# Core Event Service Functions
# ---------------------------------------------------------------------------

def create_event(host_id: str, data: dict) -> dict:
    """
    POST /api/events
    Validates input, runs moderation, applies hosting guards, and creates an event.
    """
    from agent.safety import ensure_not_suspended

    ensure_not_suspended(host_id)
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    skill_name = (data.get("skill_name") or "").strip()
    category = (data.get("category") or "").strip() or None
    level = (data.get("level") or "all").strip().lower()
    mode = (data.get("mode") or "").strip().lower()
    city = (data.get("city") or "").strip() or None
    venue_name = (data.get("venue_name") or "").strip() or None
    venue_address = (data.get("venue_address") or "").strip() or None
    lat = data.get("lat")
    lon = data.get("lon")
    starts_at_raw = data.get("starts_at")
    duration_minutes = int(data.get("duration_minutes") or 60)
    capacity = int(data.get("capacity") or 0)
    credit_cost = int(data.get("credit_cost") if data.get("credit_cost") is not None else 0)

    # 1. Basic validation
    if not (3 <= len(title) <= 100):
        raise HTTPException(status_code=422, detail="Title must be between 3 and 100 characters.")
    if not (1 <= len(description) <= 1000):
        raise HTTPException(status_code=422, detail="Description is required and must not exceed 1000 characters.")
    if not skill_name:
        raise HTTPException(status_code=422, detail="Skill name is required.")
    if level not in ("beginner", "intermediate", "advanced", "all"):
        raise HTTPException(status_code=422, detail="Level must be beginner, intermediate, advanced, or all.")
    if mode not in ("in_person", "online"):
        raise HTTPException(status_code=422, detail="Mode must be in_person or online.")
    if not (2 <= capacity <= 30):
        raise HTTPException(status_code=422, detail="Capacity must be between 2 and 30 attendees.")
    if not (0 <= credit_cost <= 10):
        raise HTTPException(status_code=422, detail="Credit cost must be between 0 and 10 credits.")
    if duration_minutes < 15:
        raise HTTPException(status_code=422, detail="Duration must be at least 15 minutes.")

    # 2. Starts_at validation (at least 1 hour ahead)
    if not starts_at_raw:
        raise HTTPException(status_code=422, detail="Start time (starts_at) is required.")
    try:
        starts_at_dt = parse_iso_datetime(starts_at_raw)
    except Exception:
        raise HTTPException(status_code=422, detail="Invalid date/time format.")

    now_utc = datetime.now(timezone.utc)
    if (starts_at_dt - now_utc).total_seconds() < 3600:
        raise HTTPException(status_code=422, detail="Event start time must be at least 1 hour in the future.")

    # 3. Host lookup & guards
    host = get_user_profile(host_id)
    if not host:
        raise HTTPException(status_code=404, detail="Host user not found.")
    if host.get("fraud_flag") == "restricted":
        raise HTTPException(status_code=403, detail="Your account is restricted from hosting community events.")

    # In-person mode coordinate resolution
    if mode == "in_person":
        if lat is None and lon is None:
            lat = host.get("lat")
            lon = host.get("lon")
        if not is_valid_location(lat, lon):
            raise HTTPException(status_code=422, detail=INVALID_LOCATION_MESSAGE)
        if not city:
            city = host.get("city")
    else:
        # Online mode
        lat = None
        lon = None
        venue_address = None

    # Cap: max 3 open upcoming events per host
    upcoming_events = fetch_query(
        "SELECT id, starts_at FROM Events WHERE host_id = ? AND status = 'open'",
        (host_id,)
    )
    open_count = 0
    for ev in upcoming_events:
        try:
            if parse_iso_datetime(ev["starts_at"]) > now_utc:
                open_count += 1
        except Exception:
            pass
    if open_count >= 3:
        raise HTTPException(status_code=409, detail="Maximum 3 open upcoming events allowed per host. Complete or cancel existing events first.")

    # 4. Moderation check
    try:
        mod_result = run_moderation(f"{title}\n{description}")
        if mod_result.get("is_flagged"):
            raise HTTPException(status_code=422, detail="Event title or description was flagged by automated content moderation.")
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Moderation check skipped or failed: {e}")

    # 5. Insert event
    event_id = str(uuid.uuid4())
    starts_at_iso = starts_at_dt.isoformat()
    now_iso = now_utc.isoformat()

    run_query("""
        INSERT INTO Events (
            id, host_id, title, description, skill_name, category, level, mode,
            city, venue_name, venue_address, lat, lon, starts_at, duration_minutes,
            capacity, credit_cost, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
    """, (
        event_id, host_id, title, description, skill_name, category, level, mode,
        city, venue_name, venue_address, lat, lon, starts_at_iso, duration_minutes,
        capacity, credit_cost, now_iso
    ))

    return {
        "id": event_id,
        "host_id": host_id,
        "title": title,
        "description": description,
        "skill_name": skill_name,
        "category": category,
        "level": level,
        "mode": mode,
        "city": city,
        "venue_name": venue_name,
        "venue_address": venue_address,
        "lat": lat,
        "lon": lon,
        "starts_at": starts_at_iso,
        "duration_minutes": duration_minutes,
        "capacity": capacity,
        "credit_cost": credit_cost,
        "status": "open",
        "created_at": now_iso
    }


def auto_abandon_stale_events():
    """
    Auto-abandon fallback (lazy, no scheduler):
    When an event or "My events" is read and an open/full event started
    more than 48 hours ago without completion, treat it as abandoned:
    refund every attendee's held credits, set status 'cancelled' with
    cancel_reason 'host did not confirm completion', and record it for fraud.
    Safe against race conditions and concurrent calls (BEGIN IMMEDIATE).
    """
    try:
        now_utc = datetime.now(timezone.utc)
        candidate_rows = fetch_query("""
            SELECT id, host_id, title, starts_at
            FROM Events
            WHERE status IN ('open', 'full')
        """)
        stale_events = []
        for r in candidate_rows:
            try:
                ev_dt = parse_iso_datetime(r["starts_at"])
                if (now_utc - ev_dt).total_seconds() > 48 * 3600:
                    stale_events.append(r)
            except Exception:
                pass
    except Exception as e:
        logger.warning(f"Error checking stale events: {e}")
        return

    for ev in stale_events:
        event_id = ev["id"]
        host_id = ev["host_id"]
        conn = _get_conn()
        conn.isolation_level = None
        abandoned = False
        refunded_uids = []
        try:
            conn.execute("BEGIN IMMEDIATE")
            c = conn.cursor()
            c.execute("SELECT status FROM Events WHERE id = ?", (event_id,))
            cur_st = c.fetchone()
            if not cur_st or cur_st[0] not in ('open', 'full'):
                conn.execute("ROLLBACK")
                continue

            # Refund all confirmed participants who have credits held
            c.execute("SELECT user_id, credits_held FROM EventParticipants WHERE event_id = ? AND status = 'confirmed'", (event_id,))
            participants = c.fetchall()
            for u_id, held in participants:
                if held and held > 0:
                    c.execute("UPDATE Users SET wallet_balance = wallet_balance + ? WHERE id = ?", (held, u_id))
                refunded_uids.append(u_id)

            # Cancel all participants
            c.execute("""
                UPDATE EventParticipants
                SET status = 'cancelled', credits_held = 0, waitlist_position = NULL
                WHERE event_id = ? AND status IN ('confirmed', 'waitlisted')
            """, (event_id,))

            # Mark event cancelled
            c.execute("""
                UPDATE Events
                SET status = 'cancelled', cancel_reason = 'host did not confirm completion'
                WHERE id = ?
            """, (event_id,))
            conn.execute("COMMIT")
            abandoned = True
        except Exception as e:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            logger.error(f"Error auto-abandoning event {event_id}: {e}")
        finally:
            conn.close()

        if abandoned:
            # Fraud audit integration (watch only, never auto-restrict)
            try:
                from agent.fraud import record_host_abandonment
                record_host_abandonment(host_id, event_id)
            except Exception as e:
                logger.warning(f"Fraud record_host_abandonment failed: {e}")

            # Split trust recompute hook
            try:
                from agent.trust import recompute_trust
                recompute_trust(host_id, "event abandoned")
            except Exception as e:
                logger.warning(f"Trust recompute failed on event abandon for host {host_id}: {e}")

            # Notify attendees
            for uid in refunded_uids:
                try:
                    send_event_notification(
                        uid,
                        f"Event '{ev['title']}' was cancelled because the host did not confirm completion within 48 hours. Any held credits were refunded."
                    )
                except Exception:
                    pass


def check_and_send_event_reminders(user_id: str):
    """
    Lightweight reminder check:
    When an attendee loads their events/dashboard and an event they are confirmed for
    starts within 24 hours and reminder_sent = 0, create one in-app notification
    (and push if available) and set reminder_sent = 1.
    """
    if not user_id:
        return
    try:
        now_utc = datetime.now(timezone.utc)
        soon_limit = now_utc + timedelta(hours=24)

        rows = fetch_query("""
            SELECT p.id as part_id, e.id as event_id, e.title, e.starts_at
            FROM EventParticipants p
            JOIN Events e ON p.event_id = e.id
            WHERE p.user_id = ?
              AND p.status = 'confirmed'
              AND (p.reminder_sent = 0 OR p.reminder_sent IS NULL)
              AND e.status IN ('open', 'full')
        """, (user_id,))

        for row in rows:
            try:
                ev_dt = parse_iso_datetime(row["starts_at"])
                if now_utc <= ev_dt <= soon_limit:
                    run_query("UPDATE EventParticipants SET reminder_sent = 1 WHERE id = ?", (row["part_id"],))
                    send_event_notification(
                        user_id,
                        f"⏰ Reminder: '{row['title']}' starts in less than 24 hours!"
                    )
            except Exception as e:
                logger.warning(f"Error sending reminder for event {row.get('event_id')}: {e}")
    except Exception as e:
        logger.warning(f"Error checking reminders for user {user_id}: {e}")


def get_events(
    user_id: str,
    city: Optional[str] = None,
    category: Optional[str] = None,
    skill: Optional[str] = None,
    mode: Optional[str] = None,
    max_km: Optional[float] = None,
    free_only: bool = False,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    sort: str = "starts_at",
    limit: int = 20,
    offset: int = 0
) -> Dict[str, Any]:
    """
    GET /api/events
    Returns list of upcoming open/full events matching filters. Privacy rule: venue_address excluded.
    """
    auto_abandon_stale_events()
    check_and_send_event_reminders(user_id)
    from agent.safety import event_contains_blocked_user

    user = get_user_profile(user_id)
    user_lat = user.get("lat") if user else None
    user_lon = user.get("lon") if user else None

    # Sanitize filter values
    city = city.strip() if (city and str(city).strip()) else None
    category = category.strip() if (category and str(category).strip()) else None
    skill = skill.strip() if (skill and str(skill).strip()) else None
    mode = mode.strip() if (mode and str(mode).strip()) else None
    from_date = from_date.strip() if (from_date and str(from_date).strip()) else None
    to_date = to_date.strip() if (to_date and str(to_date).strip()) else None
    if max_km is not None and str(max_km).strip():
        try:
            max_km = float(max_km)
        except ValueError:
            max_km = None
    else:
        max_km = None

    # Fetch all candidate events
    raw_events = fetch_query("""
        SELECT e.*, u.name as host_name, u.trust_score as host_trust_score,
               u.skill_quality_score as host_skill_quality_score,
               u.reliability_score as host_reliability_score,
               u.skill_rating_count as host_skill_rating_count,
               u.reliability_event_count as host_reliability_event_count
        FROM Events e
        JOIN Users u ON e.host_id = u.id
        WHERE e.status IN ('open', 'full')
    """)

    now_utc = datetime.now(timezone.utc)
    filtered = []

    for ev in raw_events:
        if event_contains_blocked_user(ev["id"], user_id):
            continue
        # Check starts_at in future
        try:
            ev_dt = parse_iso_datetime(ev["starts_at"])
            if ev_dt <= now_utc:
                continue
        except Exception:
            continue

        # Filters
        if city and ev.get("city") and city.lower() not in ev["city"].lower():
            continue
        if category and ev.get("category") and category.lower() not in ev["category"].lower():
            continue
        if skill:
            skill_q = skill.lower()
            ev_skill = (ev.get("skill_name") or "").lower()
            ev_title = (ev.get("title") or "").lower()
            if skill_q not in ev_skill and skill_q not in ev_title:
                continue
        if mode and ev.get("mode") != mode:
            continue
        if free_only and (ev.get("credit_cost") or 0) > 0:
            continue
        if from_date:
            try:
                if ev_dt < parse_iso_datetime(from_date):
                    continue
            except Exception:
                pass
        if to_date:
            try:
                if ev_dt > parse_iso_datetime(to_date):
                    continue
            except Exception:
                pass

        # Distance calculation
        distance_km = None
        if ev.get("mode") == "in_person":
            raw_distance_km = haversine(user_lat, user_lon, ev.get("lat"), ev.get("lon"))
            if raw_distance_km is not None:
                distance_km = round(raw_distance_km, 2)

        if max_km is not None and ev.get("mode") == "in_person":
            if distance_km is None or distance_km > max_km:
                continue

        # Confirmed attendees & spots left
        c_rows = fetch_query("SELECT COUNT(*) as cnt FROM EventParticipants WHERE event_id = ? AND status = 'confirmed'", (ev["id"],))
        confirmed_count = c_rows[0]["cnt"] if c_rows else 0
        spots_left = max(0, ev["capacity"] - confirmed_count)

        # Current user's status
        p_rows = fetch_query("SELECT status FROM EventParticipants WHERE event_id = ? AND user_id = ?", (ev["id"], user_id))
        my_status = p_rows[0]["status"] if p_rows else None

        filtered.append({
            "id": ev["id"],
            "title": ev["title"],
            "skill_name": ev["skill_name"],
            "category": ev.get("category"),
            "level": ev.get("level", "all"),
            "mode": ev["mode"],
            "city": ev.get("city"),
            "venue_name": ev.get("venue_name"),
            # Privacy rule: venue_address is NEVER included in list responses
            "starts_at": ev["starts_at"],
            "duration_minutes": ev.get("duration_minutes", 60),
            "capacity": ev["capacity"],
            "confirmed_count": confirmed_count,
            "spots_left": spots_left,
            "credit_cost": ev.get("credit_cost", 0),
            "status": ev["status"],
            "host": _host_trust_dict(ev),
            "distance_km": distance_km,
            "my_status": my_status,
            "_ev_dt": ev_dt
        })

    # Sort
    if sort == "distance":
        # Put items with distance first (sorted asc), then online/unknown distance items sorted by starts_at
        filtered.sort(key=lambda x: (x["distance_km"] is None, x["distance_km"] or 0, x["_ev_dt"]))
    else:
        # Default: starts_at ascending
        filtered.sort(key=lambda x: x["_ev_dt"])

    total = len(filtered)
    limit = min(max(1, limit), 50)
    paged = filtered[offset:offset + limit]

    # Clean internal sort helper
    for item in paged:
        item.pop("_ev_dt", None)

    return {
        "events": paged,
        "total": total,
        "limit": limit,
        "offset": offset
    }


def get_recommended_events(user_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    """
    GET /api/events/recommended
    Ranks upcoming events by overlap between user's NEEDED skills and event text, boosted by proximity.
    """
    user = get_user_profile(user_id)
    user_lat = user.get("lat") if user else None
    user_lon = user.get("lon") if user else None

    # Get user's needed skills
    needed_skills_rows = fetch_query("SELECT skill_name FROM Skills WHERE user_id = ? AND type = 'needed'", (user_id,))
    needed_skills = [row["skill_name"].strip().lower() for row in needed_skills_rows if row.get("skill_name")]

    # Get all upcoming events
    events_data = get_events(user_id, limit=50)["events"]
    if not events_data:
        return []

    scored = []
    for ev in events_data:
        match_score = 0
        matched_skill = None
        ev_text = f"{ev.get('skill_name', '')} {ev.get('title', '')} {ev.get('category', '')}".lower()

        # Keyword overlap with needed skills
        for n_skill in needed_skills:
            if n_skill in ev_text:
                match_score += 15
                if not matched_skill:
                    matched_skill = n_skill

        # Distance bonus
        dist = ev.get("distance_km")
        if dist is not None:
            match_score += max(0, 10 - min(dist, 50) / 5)
        elif ev.get("mode") == "online":
            match_score += 5  # Online accessible

        # Formulate reason
        if matched_skill:
            reason = f"Matches a skill you want to learn: {matched_skill.title()}"
        elif dist is not None and dist <= 50:
            reason = f"Upcoming event near you (📍 {format_distance(dist)} away)"
        else:
            reason = "Upcoming event"

        ev_copy = dict(ev)
        ev_copy["reason"] = reason
        ev_copy["_rec_score"] = match_score
        scored.append(ev_copy)

    # Sort descending by recommendation score
    scored.sort(key=lambda x: x["_rec_score"], reverse=True)
    top_items = scored[:min(limit, 10)]
    for it in top_items:
        it.pop("_rec_score", None)

    return top_items


def get_event_detail(event_id: str, user_id: str) -> Dict[str, Any]:
    """
    GET /api/events/{id}
    Returns full details. Privacy rule: venue_address only for host and confirmed/attended attendees.
    """
    auto_abandon_stale_events()
    check_and_send_event_reminders(user_id)

    rows = fetch_query("""
        SELECT e.*, u.name as host_name, u.trust_score as host_trust_score, u.bio as host_bio,
               u.skill_quality_score as host_skill_quality_score,
               u.reliability_score as host_reliability_score,
               u.skill_rating_count as host_skill_rating_count,
               u.reliability_event_count as host_reliability_event_count
        FROM Events e
        JOIN Users u ON e.host_id = u.id
        WHERE e.id = ?
    """, (event_id,))

    if not rows:
        raise HTTPException(status_code=404, detail="Event not found.")
    ev = rows[0]
    from agent.safety import event_contains_blocked_user

    if event_contains_blocked_user(event_id, user_id):
        raise HTTPException(status_code=404, detail="Event not found.")

    # Current user's participant status
    p_rows = fetch_query("SELECT status, credits_held, waitlist_position FROM EventParticipants WHERE event_id = ? AND user_id = ?", (event_id, user_id))
    my_status = p_rows[0]["status"] if p_rows else None
    credits_held = p_rows[0]["credits_held"] if p_rows else 0
    waitlist_position = p_rows[0]["waitlist_position"] if p_rows else None

    is_host = (ev["host_id"] == user_id)

    # Privacy Rule for venue_address
    venue_address = ev.get("venue_address") if (is_host or my_status in ("confirmed", "attended")) else None

    # Attendees list
    all_participants = fetch_query("""
        SELECT p.user_id, u.name, p.status, p.waitlist_position, p.joined_at
        FROM EventParticipants p
        JOIN Users u ON p.user_id = u.id
        WHERE p.event_id = ?
        ORDER BY p.joined_at ASC
    """, (event_id,))

    participants_view = []
    for p in all_participants:
        if event_contains_blocked_user(event_id, user_id) and p["user_id"] != user_id:
            continue
        # Non-hosts only see confirmed and attended participants
        if is_host or p["status"] in ("confirmed", "attended"):
            participants_view.append({
                "user_id": p["user_id"],
                "name": p["name"],
                "status": p["status"],
                "waitlist_position": p["waitlist_position"] if is_host else None
            })

    confirmed_count = len([p for p in all_participants if p["status"] == "confirmed"])
    spots_left = max(0, ev["capacity"] - confirmed_count)

    # Distance calculation
    user = get_user_profile(user_id)
    distance_km = None
    if ev.get("mode") == "in_person":
        raw_distance_km = haversine(
            user.get("lat") if user else None,
            user.get("lon") if user else None,
            ev.get("lat"),
            ev.get("lon"),
        )
        if raw_distance_km is not None:
            distance_km = round(raw_distance_km, 2)

    # Check if user already rated
    my_rating_row = fetch_query(
        "SELECT rating, review_text FROM EventRatings WHERE event_id = ? AND reviewer_id = ?",
        (event_id, user_id)
    )
    my_rating = my_rating_row[0] if my_rating_row else None

    result = {
        "id": ev["id"],
        "title": ev["title"],
        "description": ev["description"],
        "skill_name": ev["skill_name"],
        "category": ev.get("category"),
        "level": ev.get("level", "all"),
        "mode": ev["mode"],
        "city": ev.get("city"),
        "venue_name": ev.get("venue_name"),
        "venue_address": venue_address,
        "starts_at": ev["starts_at"],
        "duration_minutes": ev.get("duration_minutes", 60),
        "capacity": ev["capacity"],
        "confirmed_count": confirmed_count,
        "spots_left": spots_left,
        "credit_cost": ev.get("credit_cost", 0),
        "status": ev["status"],
        "cancel_reason": ev.get("cancel_reason"),
        "created_at": ev.get("created_at"),
        "completed_at": ev.get("completed_at"),
        "host": _host_trust_dict(ev, include_bio=True),
        "distance_km": distance_km,
        "my_status": my_status,
        "my_credits_held": credits_held,
        "my_waitlist_position": waitlist_position,
        "my_rating": my_rating,
        "is_host": is_host,
        "participants": participants_view,
        "lat": ev.get("lat") if (is_host or my_status in ("confirmed", "attended")) else None,
        "lon": ev.get("lon") if (is_host or my_status in ("confirmed", "attended")) else None,
    }
    return result


def join_event(event_id: str, user_id: str) -> Dict[str, Any]:
    """
    POST /api/events/{id}/join
    Runs in a single BEGIN IMMEDIATE transaction to prevent race conditions on seats.
    """
    user = get_user_profile(user_id)
    from agent.safety import ensure_not_suspended, ensure_pair_not_blocked

    ensure_not_suspended(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.get("fraud_flag") == "restricted":
        raise HTTPException(status_code=403, detail="Your account is restricted from joining events.")

    conn = _get_conn()
    conn.isolation_level = None  # Autocommit off for explicit BEGIN IMMEDIATE
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = conn.cursor()

        # 1. Fetch Event
        c.execute("SELECT * FROM Events WHERE id = ?", (event_id,))
        ev_row = c.fetchone()
        if not ev_row:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="Event not found.")

        # Convert to dict
        columns = [desc[0] for desc in c.description]
        event = dict(zip(columns, ev_row))
        ensure_pair_not_blocked(user_id, event["host_id"])
        existing_users = c.execute(
            """
            SELECT user_id FROM EventParticipants
            WHERE event_id = ? AND status IN ('confirmed', 'attended', 'waitlisted')
            """,
            (event_id,),
        ).fetchall()
        for (existing_user_id,) in existing_users:
            ensure_pair_not_blocked(user_id, existing_user_id)

        # Guards
        if event["host_id"] == user_id:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=403, detail="Host cannot join their own event.")

        if event["status"] in ("cancelled", "completed"):
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail=f"Cannot join an event that is {event['status']}.")

        now_utc = datetime.now(timezone.utc)
        try:
            ev_starts = parse_iso_datetime(event["starts_at"])
            if ev_starts <= now_utc:
                conn.execute("ROLLBACK")
                raise HTTPException(status_code=409, detail="Event has already started.")
        except HTTPException:
            raise
        except Exception:
            pass

        # 2. Check existing active participation
        c.execute("SELECT status FROM EventParticipants WHERE event_id = ? AND user_id = ?", (event_id, user_id))
        existing_part = c.fetchone()
        if existing_part and existing_part[0] in ("confirmed", "waitlisted"):
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="You are already joined or waitlisted for this event.")

        # 3. Check capacity & confirmed seats
        c.execute("SELECT COUNT(*) FROM EventParticipants WHERE event_id = ? AND status = 'confirmed'", (event_id,))
        confirmed_count = c.fetchone()[0]
        capacity = event["capacity"]
        credit_cost = event["credit_cost"] or 0

        # Check current user available wallet balance
        c.execute("SELECT wallet_balance FROM Users WHERE id = ?", (user_id,))
        user_balance = c.fetchone()[0]

        if confirmed_count < capacity:
            # Confirmed seat available!
            if credit_cost > 0:
                if user_balance < credit_cost:
                    conn.execute("ROLLBACK")
                    raise HTTPException(
                        status_code=400,
                        detail=f"Insufficient credits. You need {credit_cost} credits to join (Available balance: {user_balance})."
                    )
                # Deduct credits from user
                c.execute("UPDATE Users SET wallet_balance = wallet_balance - ? WHERE id = ?", (credit_cost, user_id))

            # Upsert participant row as confirmed
            part_id = str(uuid.uuid4())
            c.execute("""
                INSERT INTO EventParticipants (id, event_id, user_id, status, credits_held, waitlist_position, joined_at)
                VALUES (?, ?, ?, 'confirmed', ?, NULL, CURRENT_TIMESTAMP)
                ON CONFLICT(event_id, user_id) DO UPDATE SET
                    status = 'confirmed',
                    credits_held = excluded.credits_held,
                    waitlist_position = NULL,
                    joined_at = CURRENT_TIMESTAMP
            """, (part_id, event_id, user_id, credit_cost))

            # If capacity is now full, update event status
            if confirmed_count + 1 >= capacity:
                c.execute("UPDATE Events SET status = 'full' WHERE id = ?", (event_id,))

            conn.execute("COMMIT")
            status_res = "confirmed"
            waitlist_pos = None
            held_res = credit_cost
        else:
            # Event is full: add to Waitlist (do not take credits yet!)
            c.execute("SELECT COALESCE(MAX(waitlist_position), 0) + 1 FROM EventParticipants WHERE event_id = ? AND status = 'waitlisted'", (event_id,))
            next_pos = c.fetchone()[0]

            part_id = str(uuid.uuid4())
            c.execute("""
                INSERT INTO EventParticipants (id, event_id, user_id, status, credits_held, waitlist_position, joined_at)
                VALUES (?, ?, ?, 'waitlisted', 0, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(event_id, user_id) DO UPDATE SET
                    status = 'waitlisted',
                    credits_held = 0,
                    waitlist_position = excluded.waitlist_position,
                    joined_at = CURRENT_TIMESTAMP
            """, (part_id, event_id, user_id, next_pos))

            # Ensure event status is marked full
            c.execute("UPDATE Events SET status = 'full' WHERE id = ?", (event_id,))

            conn.execute("COMMIT")
            status_res = "waitlisted"
            waitlist_pos = next_pos
            held_res = 0

    except HTTPException:
        raise
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        logger.exception("Error in join_event for event %s", event_id)
        raise HTTPException(status_code=500, detail="Unable to join event.")
    finally:
        conn.close()

    # Post-transaction notification
    host_id = event["host_id"]
    user_name = user.get("name", "An attendee")
    if status_res == "confirmed":
        msg = f"👤 {user_name} joined your event: '{event['title']}'."
    else:
        msg = f"⏳ {user_name} joined the waitlist (#{waitlist_pos}) for your event: '{event['title']}'."
    send_event_notification(host_id, msg)

    return {
        "status": status_res,
        "event_id": event_id,
        "credits_held": held_res,
        "waitlist_position": waitlist_pos
    }


def leave_event(event_id: str, user_id: str) -> Dict[str, Any]:
    """
    POST /api/events/{id}/leave
    Attendee cancels spot. Allowed until 2 hours before starts_at.
    Refunds held credits and promotes earliest eligible waitlisted user in one transaction.
    """
    conn = _get_conn()
    conn.isolation_level = None
    promoted_user_id = None
    skipped_user_ids = []
    refunded_credits = 0

    try:
        conn.execute("BEGIN IMMEDIATE")
        c = conn.cursor()

        # 1. Fetch Event
        c.execute("SELECT * FROM Events WHERE id = ?", (event_id,))
        ev_row = c.fetchone()
        if not ev_row:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="Event not found.")

        columns = [desc[0] for desc in c.description]
        event = dict(zip(columns, ev_row))

        # Check 2-hour cutoff rule
        now_utc = datetime.now(timezone.utc)
        ev_starts = parse_iso_datetime(event["starts_at"])
        if (ev_starts - now_utc).total_seconds() < 2 * 3600:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="Cannot leave an event within 2 hours of start time.")

        # 2. Check participant row
        c.execute("SELECT id, status, credits_held FROM EventParticipants WHERE event_id = ? AND user_id = ?", (event_id, user_id))
        part_row = c.fetchone()
        if not part_row or part_row[1] not in ("confirmed", "waitlisted"):
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="You are not an active participant in this event.")

        part_id, part_status, credits_held = part_row

        if part_status == "confirmed":
            # Refund attendee's held credits
            if credits_held > 0:
                c.execute("UPDATE Users SET wallet_balance = wallet_balance + ? WHERE id = ?", (credits_held, user_id))
                refunded_credits = credits_held

            # Mark row as cancelled
            c.execute("UPDATE EventParticipants SET status = 'cancelled', credits_held = 0, waitlist_position = NULL WHERE id = ?", (part_id,))

            # Promote earliest eligible waitlisted user
            credit_cost = event["credit_cost"] or 0
            c.execute("""
                SELECT p.id, p.user_id, u.wallet_balance
                FROM EventParticipants p
                JOIN Users u ON p.user_id = u.id
                WHERE p.event_id = ? AND p.status = 'waitlisted'
                ORDER BY p.waitlist_position ASC
            """, (event_id,))
            waitlist_entries = c.fetchall()

            seat_filled = False
            for wl_id, wl_user_id, wl_balance in waitlist_entries:
                if credit_cost > 0 and wl_balance < credit_cost:
                    # Cannot afford: skip and mark waitlist entry cancelled
                    c.execute("UPDATE EventParticipants SET status = 'cancelled', waitlist_position = NULL WHERE id = ?", (wl_id,))
                    skipped_user_ids.append(wl_user_id)
                else:
                    # Promote!
                    if credit_cost > 0:
                        c.execute("UPDATE Users SET wallet_balance = wallet_balance - ? WHERE id = ?", (credit_cost, wl_user_id))
                    c.execute("UPDATE EventParticipants SET status = 'confirmed', credits_held = ?, waitlist_position = NULL WHERE id = ?", (credit_cost, wl_id))
                    promoted_user_id = wl_user_id
                    seat_filled = True
                    break

            # Renumber remaining waitlist
            c.execute("SELECT id FROM EventParticipants WHERE event_id = ? AND status = 'waitlisted' ORDER BY waitlist_position ASC", (event_id,))
            rem_wl = c.fetchall()
            for idx, (rw_id,) in enumerate(rem_wl):
                c.execute("UPDATE EventParticipants SET waitlist_position = ? WHERE id = ?", (idx + 1, rw_id))

            # If no waitlist candidate filled the seat, set event status back to open
            if not seat_filled:
                c.execute("UPDATE Events SET status = 'open' WHERE id = ?", (event_id,))

        else:
            # Waitlisted user leaves
            c.execute("UPDATE EventParticipants SET status = 'cancelled', credits_held = 0, waitlist_position = NULL WHERE id = ?", (part_id,))
            # Renumber remaining waitlist
            c.execute("SELECT id FROM EventParticipants WHERE event_id = ? AND status = 'waitlisted' ORDER BY waitlist_position ASC", (event_id,))
            rem_wl = c.fetchall()
            for idx, (rw_id,) in enumerate(rem_wl):
                c.execute("UPDATE EventParticipants SET waitlist_position = ? WHERE id = ?", (idx + 1, rw_id))

        conn.execute("COMMIT")

    except HTTPException:
        raise
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        logger.exception("Error in leave_event for event %s", event_id)
        raise HTTPException(status_code=500, detail="Unable to leave event.")
    finally:
        conn.close()

    # Post-transaction notifications
    if promoted_user_id:
        send_event_notification(
            promoted_user_id,
            f"🎉 Great news! A spot opened up and you are now confirmed for '{event['title']}'!"
        )
    for skipped_id in skipped_user_ids:
        send_event_notification(
            skipped_id,
            f"A spot opened up for '{event['title']}', but you had insufficient credits to claim it."
        )

    send_event_notification(event["host_id"], f"An attendee left your event: '{event['title']}'.")

    return {
        "status": "cancelled",
        "refunded_credits": refunded_credits,
        "promoted_user_id": promoted_user_id
    }


def cancel_event(event_id: str, host_id: str, cancel_reason: str) -> Dict[str, Any]:
    """
    POST /api/events/{id}/cancel (Host only)
    Refunds all confirmed attendees, marks event cancelled, notifies all members.
    """
    cancel_reason = (cancel_reason or "").strip()
    if len(cancel_reason) < 3:
        raise HTTPException(status_code=422, detail="A valid cancellation reason is required (at least 3 characters).")

    conn = _get_conn()
    conn.isolation_level = None
    affected_user_ids = []

    try:
        conn.execute("BEGIN IMMEDIATE")
        c = conn.cursor()

        # Fetch event
        c.execute("SELECT * FROM Events WHERE id = ?", (event_id,))
        ev_row = c.fetchone()
        if not ev_row:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=404, detail="Event not found.")

        columns = [desc[0] for desc in c.description]
        event = dict(zip(columns, ev_row))

        if event["host_id"] != host_id:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=403, detail="Only the event host can cancel this event.")

        if event["status"] in ("completed", "cancelled"):
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail=f"Cannot cancel an event that is already {event['status']}.")

        # Fetch all active participants
        c.execute("SELECT user_id, status, credits_held FROM EventParticipants WHERE event_id = ? AND status IN ('confirmed', 'waitlisted')", (event_id,))
        active_parts = c.fetchall()

        for u_id, p_status, credits_held in active_parts:
            affected_user_ids.append(u_id)
            if p_status == "confirmed" and credits_held > 0:
                c.execute("UPDATE Users SET wallet_balance = wallet_balance + ? WHERE id = ?", (credits_held, u_id))

        # Mark all participants cancelled
        c.execute("""
            UPDATE EventParticipants
            SET status = 'cancelled', credits_held = 0, waitlist_position = NULL
            WHERE event_id = ? AND status IN ('confirmed', 'waitlisted')
        """, (event_id,))

        # Update event status
        c.execute("UPDATE Events SET status = 'cancelled', cancel_reason = ? WHERE id = ?", (cancel_reason, event_id))

        conn.execute("COMMIT")

    except HTTPException:
        raise
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        logger.exception("Error in cancel_event for event %s", event_id)
        raise HTTPException(status_code=500, detail="Unable to cancel event.")
    finally:
        conn.close()

    # Notify all attendees
    for uid in affected_user_ids:
        send_event_notification(
            uid,
            f"⚠️ Event '{event['title']}' was cancelled by the host. Reason: {cancel_reason}. Any held credits have been refunded."
        )

    # Fraud integration: record host cancellation if attendees had joined
    if len(affected_user_ids) > 0:
        try:
            from agent.fraud import record_host_cancellation
            record_host_cancellation(host_id, event_id)
        except Exception as e:
            logger.warning(f"Fraud record_host_cancellation failed: {e}")

    return {
        "status": "cancelled",
        "cancel_reason": cancel_reason,
        "affected_attendees_count": len(affected_user_ids)
    }


def get_my_events(user_id: str) -> Dict[str, Any]:
    """
    GET /api/events/mine
    Returns hosted and joined events split into upcoming and past.
    """
    auto_abandon_stale_events()
    check_and_send_event_reminders(user_id)
    from agent.safety import event_contains_blocked_user

    now_utc = datetime.now(timezone.utc)

    # 1. Hosted events
    hosted_rows = fetch_query("""
        SELECT e.*, u.name as host_name, u.trust_score as host_trust_score,
               u.skill_quality_score as host_skill_quality_score,
               u.reliability_score as host_reliability_score,
               u.skill_rating_count as host_skill_rating_count,
               u.reliability_event_count as host_reliability_event_count
        FROM Events e
        JOIN Users u ON e.host_id = u.id
        WHERE e.host_id = ?
        ORDER BY e.starts_at ASC
    """, (user_id,))

    hosted_upcoming = []
    hosted_past = []

    for ev in hosted_rows:
        if event_contains_blocked_user(ev["id"], user_id):
            continue
        # Confirmed count
        c_cnt = fetch_query("SELECT COUNT(*) as cnt FROM EventParticipants WHERE event_id = ? AND status = 'confirmed'", (ev["id"],))[0]["cnt"]
        spots_left = max(0, ev["capacity"] - c_cnt)
        item = {
            "id": ev["id"],
            "title": ev["title"],
            "skill_name": ev["skill_name"],
            "category": ev.get("category"),
            "level": ev.get("level", "all"),
            "mode": ev["mode"],
            "city": ev.get("city"),
            "venue_name": ev.get("venue_name"),
            "venue_address": ev.get("venue_address"),  # Host always sees address
            "starts_at": ev["starts_at"],
            "duration_minutes": ev.get("duration_minutes", 60),
            "capacity": ev["capacity"],
            "confirmed_count": c_cnt,
            "spots_left": spots_left,
            "credit_cost": ev.get("credit_cost", 0),
            "status": ev["status"],
            "cancel_reason": ev.get("cancel_reason"),
            "host": _host_trust_dict(ev),
            "is_host": True
        }
        try:
            ev_dt = parse_iso_datetime(ev["starts_at"])
            if ev["status"] == "open" or (ev["status"] == "full" and ev_dt > now_utc):
                hosted_upcoming.append(item)
            else:
                hosted_past.append(item)
        except Exception:
            hosted_past.append(item)

    # 2. Joined events
    joined_rows = fetch_query("""
        SELECT e.*, u.name as host_name, u.trust_score as host_trust_score,
               u.skill_quality_score as host_skill_quality_score,
               u.reliability_score as host_reliability_score,
               u.skill_rating_count as host_skill_rating_count,
               u.reliability_event_count as host_reliability_event_count,
               p.status as my_status, p.credits_held as my_credits_held, p.waitlist_position as my_waitlist_position
        FROM EventParticipants p
        JOIN Events e ON p.event_id = e.id
        JOIN Users u ON e.host_id = u.id
        WHERE p.user_id = ?
        ORDER BY e.starts_at ASC
    """, (user_id,))

    joined_upcoming = []
    joined_past = []

    for ev in joined_rows:
        if event_contains_blocked_user(ev["id"], user_id):
            continue
        c_cnt = fetch_query("SELECT COUNT(*) as cnt FROM EventParticipants WHERE event_id = ? AND status = 'confirmed'", (ev["id"],))[0]["cnt"]
        spots_left = max(0, ev["capacity"] - c_cnt)
        my_status = ev["my_status"]
        venue_address = ev.get("venue_address") if my_status in ("confirmed", "attended") else None

        item = {
            "id": ev["id"],
            "title": ev["title"],
            "skill_name": ev["skill_name"],
            "category": ev.get("category"),
            "level": ev.get("level", "all"),
            "mode": ev["mode"],
            "city": ev.get("city"),
            "venue_name": ev.get("venue_name"),
            "venue_address": venue_address,
            "starts_at": ev["starts_at"],
            "duration_minutes": ev.get("duration_minutes", 60),
            "capacity": ev["capacity"],
            "confirmed_count": c_cnt,
            "spots_left": spots_left,
            "credit_cost": ev.get("credit_cost", 0),
            "status": ev["status"],
            "my_status": my_status,
            "my_credits_held": ev["my_credits_held"],
            "my_waitlist_position": ev["my_waitlist_position"],
            "host": _host_trust_dict(ev),
            "is_host": False
        }

        try:
            ev_dt = parse_iso_datetime(ev["starts_at"])
            if ev["status"] in ("open", "full") and ev_dt > now_utc and my_status in ("confirmed", "waitlisted"):
                joined_upcoming.append(item)
            else:
                joined_past.append(item)
        except Exception:
            joined_past.append(item)

    return {
        "hosted": {
            "upcoming": hosted_upcoming,
            "past": hosted_past
        },
        "joined": {
            "upcoming": joined_upcoming,
            "past": joined_past
        }
    }


# ---------------------------------------------------------------------------
# Part B: Group Chat, Attendance & Completion, Ratings
# ---------------------------------------------------------------------------

def get_event_messages(event_id: str, user_id: str, after_id: Optional[str] = None) -> Dict[str, Any]:
    """
    GET /api/events/{id}/messages
    Only the host and users with status 'confirmed' or 'attended' may read.
    Waitlisted, cancelled and outsiders receive HTTP 403.
    Supports ?after_id= for polling.
    """
    from agent.safety import event_contains_blocked_user

    # 1. Fetch Event
    ev_rows = fetch_query("SELECT id, host_id FROM Events WHERE id = ?", (event_id,))
    if not ev_rows:
        raise HTTPException(status_code=404, detail="Event not found.")
    if event_contains_blocked_user(event_id, user_id):
        raise HTTPException(status_code=404, detail="Event not found.")
    event = ev_rows[0]

    # 2. Check permission: host OR confirmed/attended participant
    is_host = (event["host_id"] == user_id)
    part_rows = fetch_query(
        "SELECT status FROM EventParticipants WHERE event_id = ? AND user_id = ?",
        (event_id, user_id)
    )
    part_status = part_rows[0]["status"] if part_rows else None

    if not is_host and part_status not in ("confirmed", "attended"):
        raise HTTPException(
            status_code=403,
            detail="Access denied: Only the host and confirmed or attended participants can access group chat."
        )

    # 3. Query messages
    if after_id:
        after_rows = fetch_query(
            "SELECT created_at FROM EventMessages WHERE id = ? AND event_id = ?",
            (after_id, event_id)
        )
        if after_rows:
            after_created = after_rows[0]["created_at"]
            msg_rows = fetch_query("""
                SELECT m.id, m.event_id, m.sender_id, m.content, m.created_at, u.name as sender_name
                FROM EventMessages m
                JOIN Users u ON m.sender_id = u.id
                WHERE m.event_id = ? AND m.is_flagged = 0 AND (m.created_at > ? OR (m.created_at = ? AND m.id != ?))
                ORDER BY m.created_at ASC
            """, (event_id, after_created, after_created, after_id))
        else:
            msg_rows = fetch_query("""
                SELECT m.id, m.event_id, m.sender_id, m.content, m.created_at, u.name as sender_name
                FROM EventMessages m
                JOIN Users u ON m.sender_id = u.id
                WHERE m.event_id = ? AND m.is_flagged = 0
                ORDER BY m.created_at ASC
            """, (event_id,))
    else:
        msg_rows = fetch_query("""
            SELECT m.id, m.event_id, m.sender_id, m.content, m.created_at, u.name as sender_name
            FROM EventMessages m
            JOIN Users u ON m.sender_id = u.id
            WHERE m.event_id = ? AND m.is_flagged = 0
            ORDER BY m.created_at ASC
        """, (event_id,))

    return {
        "event_id": event_id,
        "messages": [
            {
                "id": m["id"],
                "sender_id": m["sender_id"],
                "sender_name": m["sender_name"],
                "content": m["content"],
                "created_at": m["created_at"],
                "is_me": (m["sender_id"] == user_id)
            }
            for m in msg_rows
        ]
    }


def post_event_message(event_id: str, user_id: str, content: str) -> Dict[str, Any]:
    """
    POST /api/events/{id}/messages
    - Host and confirmed/attended attendees only (403 otherwise).
    - Max message length 1000 characters (422 otherwise).
    - Rate limit: 20 messages/minute/user (429 otherwise).
    - Chat moderation check: flagged content is rejected with 422 and not stored.
    - Throttled in-app notification (at most 1 per recipient per event per 5 minutes).
    """
    from agent.safety import ensure_not_suspended, event_contains_blocked_user

    ensure_not_suspended(user_id)
    content = (content or "").strip()
    if not content:
        raise HTTPException(status_code=422, detail="Message content cannot be empty.")
    if len(content) > 1000:
        raise HTTPException(status_code=422, detail="Message exceeds maximum length of 1000 characters.")

    # 1. Fetch Event
    ev_rows = fetch_query("SELECT id, host_id, title FROM Events WHERE id = ?", (event_id,))
    if not ev_rows:
        raise HTTPException(status_code=404, detail="Event not found.")
    if event_contains_blocked_user(event_id, user_id):
        raise HTTPException(status_code=403, detail="This action is unavailable.")
    event = ev_rows[0]

    # 2. Check permission
    is_host = (event["host_id"] == user_id)
    part_rows = fetch_query(
        "SELECT status FROM EventParticipants WHERE event_id = ? AND user_id = ?",
        (event_id, user_id)
    )
    part_status = part_rows[0]["status"] if part_rows else None

    if not is_host and part_status not in ("confirmed", "attended"):
        raise HTTPException(
            status_code=403,
            detail="Access denied: Only the host and confirmed or attended participants can post to group chat."
        )

    # 3. Rate limiting: 20 messages per minute per user
    recent_cnt_rows = fetch_query("""
        SELECT COUNT(*) as cnt
        FROM EventMessages
        WHERE sender_id = ? AND datetime(created_at) >= datetime('now', '-60 seconds')
    """, (user_id,))
    recent_count = recent_cnt_rows[0]["cnt"] if recent_cnt_rows else 0
    if recent_count >= 20:
        raise HTTPException(status_code=429, detail="Rate limit exceeded. Maximum 20 messages per minute.")

    # 4. Moderation
    try:
        mod_data = run_moderation(content) or {}
        if mod_data.get("is_flagged") or mod_data.get("flagged"):
            reason = mod_data.get("reason", "Content violates community safety guidelines.")
            raise HTTPException(status_code=422, detail=f"Message rejected by content moderation: {reason}")
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Error executing chat moderation: {e}")

    # 5. Insert message into EventMessages
    msg_id = str(uuid.uuid4())
    run_query("""
        INSERT INTO EventMessages (id, event_id, sender_id, content, is_flagged, created_at)
        VALUES (?, ?, ?, ?, 0, CURRENT_TIMESTAMP)
    """, (msg_id, event_id, user_id, content))

    # 6. Throttled notification to other members
    recipients = set()
    if event["host_id"] != user_id:
        recipients.add(event["host_id"])

    parts = fetch_query("""
        SELECT user_id FROM EventParticipants
        WHERE event_id = ? AND status IN ('confirmed', 'attended') AND user_id != ?
    """, (event_id, user_id))
    for p in parts:
        recipients.add(p["user_id"])

    sender_info = fetch_query("SELECT name FROM Users WHERE id = ?", (user_id,))
    sender_name = sender_info[0]["name"] if sender_info and sender_info[0]["name"] else "A member"

    for r_uid in recipients:
        try:
            # Check throttling: max 1 notification per recipient per event per 5 minutes
            recent_notif = fetch_query("""
                SELECT COUNT(*) as cnt FROM Notifications
                WHERE user_id = ?
                  AND content LIKE ?
                  AND datetime(created_at) >= datetime('now', '-5 minutes')
            """, (r_uid, f"%[{event_id}]%"))
            if not recent_notif or recent_notif[0]["cnt"] == 0:
                snippet = content[:60] + ("..." if len(content) > 60 else "")
                send_event_notification(
                    r_uid,
                    f"💬 [{event_id}] {sender_name} in '{event['title']}': {snippet}"
                )
        except Exception as e:
            logger.warning(f"Error sending group chat notification to {r_uid}: {e}")

    return {
        "id": msg_id,
        "event_id": event_id,
        "sender_id": user_id,
        "sender_name": sender_name,
        "content": content,
        "created_at": datetime.now(timezone.utc).isoformat()
    }


def complete_event(event_id: str, host_id: str, attendee_ids_present: List[str]) -> Dict[str, Any]:
    """
    POST /api/events/{id}/complete with body { attendee_ids_present: [...] }
    - Allowed only after starts_at and only while status is open/full (409 otherwise).
    - 403 for non-hosts.
    - Reject ids that are not confirmed attendees of this event (422).
    - In ONE transaction (BEGIN IMMEDIATE):
        Mark listed confirmed attendees 'attended' and the other confirmed attendees 'no_show'.
        Release credits_held for ALL of them to the host's balance (no-shows still pay).
        Set Events.status 'completed' and completed_at.
    - Idempotent: a second call returns 409 and never pays the host twice.
    - Integrations: Gamification (streaks & badges) wrapped in try/except.
    """
    attendee_ids_present = attendee_ids_present or []

    # 1. Fetch Event
    ev_rows = fetch_query("SELECT * FROM Events WHERE id = ?", (event_id,))
    if not ev_rows:
        raise HTTPException(status_code=404, detail="Event not found.")
    event = ev_rows[0]

    # Host check
    if event["host_id"] != host_id:
        raise HTTPException(status_code=403, detail="Only the event host can mark completion.")

    # Status check
    if event["status"] in ("completed", "cancelled"):
        raise HTTPException(status_code=409, detail=f"Cannot complete an event that is already {event['status']}.")

    # Start time check
    now_utc = datetime.now(timezone.utc)
    ev_starts = parse_iso_datetime(event["starts_at"])
    if now_utc < ev_starts:
        raise HTTPException(status_code=409, detail="Cannot complete an event before its scheduled start time.")

    # 2. Fetch all confirmed participants of this event
    confirmed_rows = fetch_query(
        "SELECT user_id FROM EventParticipants WHERE event_id = ? AND status = 'confirmed'",
        (event_id,)
    )
    confirmed_uids = {r["user_id"] for r in confirmed_rows}

    # Validate that every attendee ID provided is an actual confirmed attendee
    for pid in attendee_ids_present:
        if pid not in confirmed_uids:
            raise HTTPException(
                status_code=422,
                detail=f"User {pid} is not a confirmed attendee of this event."
            )

    # 3. Transactional update: BEGIN IMMEDIATE
    conn = _get_conn()
    conn.isolation_level = None
    total_credits_released = 0
    attended_count = 0
    no_show_count = 0

    try:
        conn.execute("BEGIN IMMEDIATE")
        c = conn.cursor()

        # Idempotency guard inside transaction
        c.execute("SELECT status FROM Events WHERE id = ?", (event_id,))
        current_status = c.fetchone()
        if not current_status or current_status[0] in ("completed", "cancelled"):
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="Event is already completed or cancelled.")

        # Re-fetch confirmed participants under lock
        c.execute(
            "SELECT id, user_id, credits_held FROM EventParticipants WHERE event_id = ? AND status = 'confirmed'",
            (event_id,)
        )
        participant_records = c.fetchall()

        for part_id, uid, held in participant_records:
            is_present = (uid in attendee_ids_present)
            new_status = "attended" if is_present else "no_show"
            if is_present:
                attended_count += 1
            else:
                no_show_count += 1

            # Update status and clear credits_held on the participant record
            c.execute("""
                UPDATE EventParticipants
                SET status = ?, credits_held = 0
                WHERE id = ?
            """, (new_status, part_id))

            # Both attended and no-show attendees pay host (they reserved a seat!)
            if held and held > 0:
                total_credits_released += held

        # Release held credits directly to host wallet balance
        if total_credits_released > 0:
            c.execute("UPDATE Users SET wallet_balance = wallet_balance + ? WHERE id = ?", (total_credits_released, host_id))

        # Mark event completed
        c.execute("""
            UPDATE Events
            SET status = 'completed', completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (event_id,))

        conn.execute("COMMIT")

    except HTTPException:
        raise
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        logger.exception("Error completing event %s", event_id)
        raise HTTPException(status_code=500, detail="Unable to complete event.")
    finally:
        conn.close()

    # 4. Split Trust recompute (host and all confirmed attendees — attended & no_show)
    try:
        from agent.trust import recompute_trust
        recompute_trust(host_id, "event completed")
        for uid in confirmed_uids:
            recompute_trust(uid, "event completed")
    except Exception as e:
        logger.warning(f"Trust recompute failed on event completion {event_id}: {e}")

    # 5. Integrations (wrapped in try/except, never fail primary action)
    try:
        from agent.gamification import award_event_badges, update_streak
        # Host gamification
        try:
            update_streak(host_id)
            award_event_badges(host_id)
        except Exception as ge:
            logger.warning(f"Gamification update failed for host {host_id}: {ge}")

        # Attended attendees gamification
        for pid in attendee_ids_present:
            try:
                update_streak(pid)
                award_event_badges(pid)
            except Exception as ge:
                logger.warning(f"Gamification update failed for attendee {pid}: {ge}")
    except Exception as e:
        logger.warning(f"Gamification integration skipped: {e}")

    # Notify attendees of completion
    for uid in confirmed_uids:
        try:
            st_text = "attended" if uid in attendee_ids_present else "marked as no-show"
            send_event_notification(
                uid,
                f"Event '{event['title']}' has been marked completed by the host. Your attendance status: {st_text}."
            )
        except Exception:
            pass

    return {
        "status": "completed",
        "event_id": event_id,
        "attended_count": attended_count,
        "no_show_count": no_show_count,
        "total_credits_released": total_credits_released
    }


def rate_event(
    event_id: str,
    user_id: str,
    rating: Optional[int] = None,
    review_text: Optional[str] = None,
    skill_rating: Optional[int] = None,
    reliability_rating: Optional[int] = None,
) -> Dict[str, Any]:
    """
    POST /api/events/{id}/rate
    - Only users with status 'attended' (403 otherwise).
    - Only after event is completed (409 otherwise).
    - One rating per user (409 on repeat).
    - Accepts skill_rating & reliability_rating (each 1-5, 422 otherwise),
      or legacy `rating` (treated as skill_rating with reliability_rating = NULL).
    - Recomputes host's split trust scores via agent.trust.recompute_trust.
    """
    from agent.safety import ensure_not_suspended, ensure_pair_not_blocked

    ensure_not_suspended(user_id)
    # 1. Resolve and validate rating bounds
    if skill_rating is None and reliability_rating is None:
        if rating is None:
            raise HTTPException(status_code=422, detail="skill_rating and reliability_rating (or legacy rating) are required.")
        skill_rating = rating
        reliability_rating = None

    for val, label in [(skill_rating, "skill_rating"), (reliability_rating, "reliability_rating")]:
        if val is not None:
            if isinstance(val, bool) or not isinstance(val, int) or val < 1 or val > 5:
                raise HTTPException(status_code=422, detail=f"{label} must be an integer between 1 and 5.")

    if skill_rating is None:
        raise HTTPException(status_code=422, detail="skill_rating must be an integer between 1 and 5.")

    legacy_rating = (
        round((skill_rating + reliability_rating) / 2)
        if reliability_rating is not None
        else skill_rating
    )

    # 2. Fetch event
    ev_rows = fetch_query("SELECT id, host_id, title, status FROM Events WHERE id = ?", (event_id,))
    if not ev_rows:
        raise HTTPException(status_code=404, detail="Event not found.")
    event = ev_rows[0]
    host_id = event["host_id"]
    ensure_pair_not_blocked(user_id, host_id)

    # 3. Check completion status
    if event["status"] != "completed":
        raise HTTPException(status_code=409, detail="Cannot rate an event that is not yet completed.")

    # 4. Check user attendance status
    part_rows = fetch_query(
        "SELECT status FROM EventParticipants WHERE event_id = ? AND user_id = ?",
        (event_id, user_id)
    )
    if not part_rows or part_rows[0]["status"] != "attended":
        raise HTTPException(status_code=403, detail="Only attendees who attended this event can submit a rating.")

    # 5. Check duplicate rating (UNIQUE event_id, reviewer_id)
    existing = fetch_query(
        "SELECT id FROM EventRatings WHERE event_id = ? AND reviewer_id = ?",
        (event_id, user_id)
    )
    if existing:
        raise HTTPException(status_code=409, detail="You have already rated this event.")

    # 6. Insert rating record
    rating_id = str(uuid.uuid4())
    run_query("""
        INSERT INTO EventRatings (id, event_id, reviewer_id, reviewee_id, rating, skill_rating, reliability_rating, review_text, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
    """, (rating_id, event_id, user_id, host_id, legacy_rating, skill_rating, reliability_rating, (review_text or "").strip() or None))

    # 7. Recompute host's split trust scores (non-blocking)
    new_trust_score = 0.0
    skill_quality_score = None
    reliability_score = None
    try:
        from agent.trust import recompute_trust
        res_trust = recompute_trust(host_id, "new event rating")
        if res_trust:
            new_trust_score = res_trust["trust_score"]
            skill_quality_score = res_trust["skill_quality_score"]
            reliability_score = res_trust["reliability_score"]
    except Exception as e:
        logger.warning(f"Trust recompute failed after event rating for {host_id}: {e}")

    # Gamification check for host (e.g. Crowd Favourite badge if 3+ events and avg >= 4.5)
    try:
        from agent.gamification import award_event_badges
        award_event_badges(host_id)
    except Exception as e:
        logger.warning(f"Gamification badge check failed after event rating: {e}")

    # Notify host
    try:
        send_event_notification(
            host_id,
            f"⭐ You received a {legacy_rating}-star rating for event '{event['title']}'! Your updated trust score is {new_trust_score}."
        )
    except Exception:
        pass

    return {
        "status": "success",
        "rating_id": rating_id,
        "event_id": event_id,
        "rating": legacy_rating,
        "skill_rating": skill_rating,
        "reliability_rating": reliability_rating,
        "host_trust_score": new_trust_score,
        "host_skill_quality_score": skill_quality_score,
        "host_reliability_score": reliability_score,
    }
