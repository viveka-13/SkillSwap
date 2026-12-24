"""Reporting, blocking, and moderation services."""

import logging
import os
import uuid
from datetime import datetime, timedelta

from fastapi import HTTPException

from agent.memory import _get_conn, fetch_query, run_query

logger = logging.getLogger(__name__)

REPORTS_PER_DAY_LIMIT = 10
DISMISSED_REPORTS_LOW_PRIORITY_THRESHOLD = 5
AUTO_WARN_REPORTER_THRESHOLD = 3
AUTO_WARN_WINDOW_DAYS = 7
BLOCKED_MESSAGE = "This action is unavailable."
SUSPENDED_MESSAGE = "Your account is suspended."

REPORT_REASONS = {
    "harassment",
    "spam",
    "scam_or_fraud",
    "unsafe_meetup",
    "inappropriate_content",
    "fake_profile",
    "other",
}
REPORT_TARGET_TYPES = {"user", "message", "event", "event_message"}


def ensure_not_suspended(user_id: str) -> None:
    rows = fetch_query(
        "SELECT moderation_status FROM Users WHERE id = ?", (user_id,)
    )
    if rows and rows[0].get("moderation_status") == "suspended":
        raise HTTPException(
            status_code=403,
            detail=suspension_message(user_id),
        )


def suspension_message(user_id: str) -> str:
    rows = fetch_query(
        "SELECT moderation_status, moderation_note FROM Users WHERE id = ?", (user_id,)
    )
    if rows and rows[0].get("moderation_status") == "suspended":
        reason = rows[0].get("moderation_note") or "your account is suspended pending review."
        return f"Account suspended: {reason}"
    return SUSPENDED_MESSAGE


def ensure_pair_not_blocked(user_id: str, other_user_id: str) -> None:
    if not other_user_id or user_id == other_user_id:
        return
    blocked = fetch_query(
        """
        SELECT 1 FROM Blocks
        WHERE (blocker_id = ? AND blocked_id = ?)
           OR (blocker_id = ? AND blocked_id = ?)
        LIMIT 1
        """,
        (user_id, other_user_id, other_user_id, user_id),
    )
    if blocked:
        raise HTTPException(status_code=403, detail=BLOCKED_MESSAGE)


def get_blocked_user_ids(user_id: str, include_incoming: bool = True) -> set[str]:
    if include_incoming:
        rows = fetch_query(
            "SELECT blocker_id, blocked_id FROM Blocks WHERE blocker_id = ? OR blocked_id = ?",
            (user_id, user_id),
        )
        return {
            row["blocked_id"] if row["blocker_id"] == user_id else row["blocker_id"]
            for row in rows
        }
    rows = fetch_query("SELECT blocked_id FROM Blocks WHERE blocker_id = ?", (user_id,))
    return {row["blocked_id"] for row in rows}


def event_contains_blocked_user(event_id: str, viewer_id: str) -> bool:
    blocked_ids = get_blocked_user_ids(viewer_id)
    if not blocked_ids:
        return False
    placeholders = ",".join("?" for _ in blocked_ids)
    values = tuple(blocked_ids)
    rows = fetch_query(
        f"""
        SELECT 1 FROM Events e
        WHERE e.id = ? AND e.host_id IN ({placeholders})
        UNION ALL
        SELECT 1 FROM EventParticipants p
        WHERE p.event_id = ? AND p.user_id IN ({placeholders})
          AND p.status IN ('confirmed', 'attended', 'waitlisted')
        LIMIT 1
        """,
        (event_id, *values, event_id, *values),
    )
    return bool(rows)


def _resolve_target(reporter_id: str, target_type: str, target_id: str) -> tuple[str, str]:
    if target_type not in REPORT_TARGET_TYPES:
        raise HTTPException(status_code=422, detail="Invalid report target type.")

    if target_type == "user":
        target = fetch_query("SELECT id FROM Users WHERE id = ?", (target_id,))
        if not target:
            raise HTTPException(status_code=404, detail="Report target not found.")
        return target_id, ""

    if target_type == "message":
        rows = fetch_query(
            """
            SELECT msg.id, msg.sender_id, msg.content, m.user1_id, m.user2_id
            FROM Messages msg
            JOIN Matches m ON m.id = msg.match_id
            WHERE msg.id = ?
            """,
            (target_id,),
        )
        if not rows:
            rows = fetch_query(
                """
                SELECT vm.id, vm.sender_id, vm.original_text AS content,
                       m.user1_id, m.user2_id
                FROM VoiceMessages vm
                JOIN Matches m ON m.id = vm.match_id
                WHERE vm.id = ?
                """,
                (target_id,),
            )
        if not rows:
            rows = fetch_query(
                """
                SELECT y.id, y.sender_id, y.title AS content, y.match_id,
                       m.user1_id, m.user2_id
                FROM YoutubeLinks y
                JOIN Matches m ON m.id = y.match_id
                WHERE y.id = ?
                """,
                (target_id,),
            )
        if not rows:
            raise HTTPException(status_code=404, detail="Report target not found.")
        row = rows[0]
        if reporter_id not in (row["user1_id"], row["user2_id"]):
            raise HTTPException(status_code=403, detail="You cannot access this report target.")
        return row["sender_id"], row["content"] or ""

    if target_type == "event":
        rows = fetch_query("SELECT id, host_id, title FROM Events WHERE id = ?", (target_id,))
        if not rows:
            raise HTTPException(status_code=404, detail="Report target not found.")
        row = rows[0]
        return row["host_id"], row["title"] or ""

    rows = fetch_query(
        """
        SELECT em.id, em.sender_id, em.content, e.host_id
        FROM EventMessages em JOIN Events e ON e.id = em.event_id
        WHERE em.id = ?
        """,
        (target_id,),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Report target not found.")
    row = rows[0]
    participation = fetch_query(
        "SELECT status FROM EventParticipants WHERE event_id = (SELECT event_id FROM EventMessages WHERE id = ?) AND user_id = ?",
        (target_id, reporter_id),
    )
    if row["host_id"] != reporter_id and (
        not participation or participation[0]["status"] not in ("confirmed", "attended")
    ):
        raise HTTPException(status_code=403, detail="You cannot access this report target.")
    return row["sender_id"], row["content"] or ""


def _notify_user(user_id: str, content: str, title: str) -> None:
    try:
        run_query(
            "INSERT INTO Notifications (id, user_id, content) VALUES (?, ?, ?)",
            (str(uuid.uuid4()), user_id, content),
        )
    except Exception:
        logger.exception("Could not save moderation notification for user %s", user_id)
    try:
        from agent.push import send_push_to_user

        send_push_to_user(user_id, title, content, {"url": "/", "type": "moderation"})
    except Exception:
        logger.exception("Could not send moderation push to user %s", user_id)


def create_report(
    reporter_id: str,
    target_type: str,
    target_id: str,
    reason: str,
    details: str | None,
) -> dict:
    if reason not in REPORT_REASONS:
        raise HTTPException(status_code=422, detail="Invalid report reason.")
    if not target_id:
        raise HTTPException(status_code=422, detail="A report target is required.")
    details = (details or "").strip() or None
    if details and len(details) > 500:
        raise HTTPException(status_code=422, detail="Report details cannot exceed 500 characters.")

    reported_user_id, evidence_snapshot = _resolve_target(
        reporter_id, target_type, target_id
    )
    if reported_user_id == reporter_id:
        raise HTTPException(status_code=422, detail="You cannot report yourself.")

    now = datetime.utcnow()
    report_id = str(uuid.uuid4())
    conn = _get_conn()
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        duplicate = conn.execute(
            """
            SELECT 1 FROM Reports
            WHERE reporter_id = ? AND target_type = ? AND target_id = ?
              AND status IN ('open', 'reviewing')
            LIMIT 1
            """,
            (reporter_id, target_type, target_id),
        ).fetchone()
        if duplicate:
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="You already reported this target.")

        recent_count = conn.execute(
            "SELECT COUNT(*) FROM Reports WHERE reporter_id = ? AND created_at >= ?",
            (reporter_id, (now - timedelta(days=1)).isoformat()),
        ).fetchone()[0]
        if recent_count >= REPORTS_PER_DAY_LIMIT:
            conn.execute("ROLLBACK")
            raise HTTPException(
                status_code=429,
                detail="Daily report limit reached. Please try again later.",
            )

        dismissed_count = conn.execute(
            "SELECT COUNT(*) FROM Reports WHERE reporter_id = ? AND status = 'dismissed'",
            (reporter_id,),
        ).fetchone()[0]
        priority = (
            "low"
            if dismissed_count >= DISMISSED_REPORTS_LOW_PRIORITY_THRESHOLD
            else "normal"
        )
        conn.execute(
            """
            INSERT INTO Reports
                (id, reporter_id, target_type, target_id, reported_user_id, reason,
                 details, evidence_snapshot, status, priority, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
            """,
            (
                report_id,
                reporter_id,
                target_type,
                target_id,
                reported_user_id,
                reason,
                details,
                evidence_snapshot,
                priority,
                now.isoformat(),
            ),
        )
        reporter_count = conn.execute(
            """
            SELECT COUNT(DISTINCT reporter_id)
            FROM Reports
            WHERE reported_user_id = ?
              AND status IN ('open', 'reviewing')
              AND created_at >= ?
            """,
            (
                reported_user_id,
                (now - timedelta(days=AUTO_WARN_WINDOW_DAYS)).isoformat(),
            ),
        ).fetchone()[0]
        auto_warn = reporter_count >= AUTO_WARN_REPORTER_THRESHOLD
        if auto_warn:
            conn.execute(
                """
                UPDATE Users
                SET moderation_status = CASE
                    WHEN moderation_status = 'suspended' THEN 'suspended'
                    ELSE 'warned'
                END,
                moderation_note = CASE
                    WHEN moderation_status = 'suspended' THEN moderation_note
                    ELSE 'Pending review: multiple independent reports.'
                END
                WHERE id = ?
                """,
                (reported_user_id,),
            )
            conn.execute(
                "UPDATE Reports SET priority = 'high' WHERE reported_user_id = ? AND status IN ('open', 'reviewing') AND created_at >= ?",
                (reported_user_id, (now - timedelta(days=AUTO_WARN_WINDOW_DAYS)).isoformat()),
            )
        conn.execute("COMMIT")
    except HTTPException:
        raise
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    if auto_warn:
        try:
            from agent.fraud import create_fraud_flag

            create_fraud_flag(
                reported_user_id,
                "multiple_independent_reports",
                "Multiple independent reports received within seven days; pending admin review.",
                "watch",
            )
        except Exception:
            logger.exception("Could not create report-triggered watch flag for %s", reported_user_id)

    return {"status": "submitted", "report_id": report_id}


def block_user(blocker_id: str, blocked_id: str) -> dict:
    if blocker_id == blocked_id:
        raise HTTPException(status_code=422, detail="You cannot block yourself.")
    if not fetch_query("SELECT id FROM Users WHERE id = ?", (blocked_id,)):
        raise HTTPException(status_code=404, detail="User not found.")

    conn = _get_conn()
    conn.isolation_level = None
    cancelled_partners = set()
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO Blocks (id, blocker_id, blocked_id) VALUES (?, ?, ?)",
            (str(uuid.uuid4()), blocker_id, blocked_id),
        )
        matches = conn.execute(
            """
            SELECT id, user1_id, user2_id, credits_held
            FROM Matches
            WHERE status = 'in_progress'
              AND ((user1_id = ? AND user2_id = ?) OR (user1_id = ? AND user2_id = ?))
            """,
            (blocker_id, blocked_id, blocked_id, blocker_id),
        ).fetchall()
        for match_id, user1_id, user2_id, credits_held in matches:
            if credits_held:
                conn.execute(
                    "UPDATE Users SET wallet_balance = wallet_balance + ? WHERE id = ?",
                    (credits_held, user1_id),
                )
            conn.execute(
                """
                UPDATE Matches
                SET status = 'cancelled', credits_held = 0, cancelled_by = ?,
                    cancel_reason = 'user blocked'
                WHERE id = ?
                """,
                (blocker_id, match_id),
            )
            cancelled_partners.add(user2_id if blocker_id == user1_id else user1_id)
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    for participant_id in cancelled_partners:
        _notify_user(
            participant_id,
            "An exchange was cancelled and any held credits were refunded.",
            "Exchange update",
        )
    try:
        from agent.trust import recompute_trust

        for participant_id in cancelled_partners | {blocker_id}:
            recompute_trust(participant_id, "exchange cancelled after blocking")
    except Exception:
        logger.exception("Could not refresh trust after block cancellation")
    return {"status": "blocked"}


def list_blocked_users(user_id: str) -> list[dict]:
    return fetch_query(
        """
        SELECT b.blocked_id as user_id, u.name, b.created_at
        FROM Blocks b JOIN Users u ON u.id = b.blocked_id
        WHERE b.blocker_id = ?
        ORDER BY b.created_at DESC
        """,
        (user_id,),
    )


def unblock_user(blocker_id: str, blocked_id: str) -> None:
    run_query(
        "DELETE FROM Blocks WHERE blocker_id = ? AND blocked_id = ?",
        (blocker_id, blocked_id),
    )


def require_admin(user_id: str) -> None:
    admin_ids = {
        value.strip()
        for value in os.getenv("SKILLSWAP_ADMIN_USER_IDS", "").split(",")
        if value.strip()
    }
    if user_id not in admin_ids:
        raise HTTPException(status_code=403, detail="Administrator access required.")


def list_reports(status: str | None, reason: str | None, limit: int, offset: int) -> dict:
    clauses = []
    params: list = []
    if status:
        clauses.append("r.status = ?")
        params.append(status)
    if reason:
        clauses.append("r.reason = ?")
        params.append(reason)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = fetch_query(
        f"""
        SELECT r.id, r.reporter_id, reporter.name AS reporter_name, r.target_type,
               r.target_id, r.reported_user_id, reported.name AS reported_user_name,
               r.reason, r.details, r.evidence_snapshot, r.status, r.priority,
               r.created_at,
               (SELECT COUNT(*) FROM Reports other
                WHERE other.reported_user_id = r.reported_user_id
                  AND other.status IN ('open', 'reviewing')
                  AND other.id != r.id) AS other_open_reports
        FROM Reports r
        JOIN Users reporter ON reporter.id = r.reporter_id
        JOIN Users reported ON reported.id = r.reported_user_id
        {where}
        ORDER BY r.created_at DESC
        LIMIT ? OFFSET ?
        """,
        (*params, min(max(limit, 1), 100), max(offset, 0)),
    )
    count = fetch_query(f"SELECT COUNT(*) AS count FROM Reports r {where}", tuple(params))
    return {"reports": rows, "total": count[0]["count"]}


def get_report(report_id: str) -> dict:
    rows = fetch_query(
        """
        SELECT r.*, reporter.name AS reporter_name, reported.name AS reported_user_name
        FROM Reports r
        JOIN Users reporter ON reporter.id = r.reporter_id
        JOIN Users reported ON reported.id = r.reported_user_id
        WHERE r.id = ?
        """,
        (report_id,),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Report not found.")
    report = rows[0]
    other_count = fetch_query(
        """
        SELECT COUNT(*) AS count FROM Reports
        WHERE reported_user_id = ? AND status IN ('open', 'reviewing') AND id != ?
        """,
        (report["reported_user_id"], report_id),
    )
    report["other_open_reports"] = other_count[0]["count"]
    return report


def _cancel_open_hosted_events(user_id: str) -> None:
    events = fetch_query(
        "SELECT id FROM Events WHERE host_id = ? AND status IN ('open', 'full')",
        (user_id,),
    )
    from agent.events import cancel_event

    for event in events:
        try:
            cancel_event(event["id"], user_id, "Account suspended")
        except HTTPException as exc:
            if exc.status_code == 409:
                continue
            raise


def resolve_report(
    report_id: str,
    admin_id: str,
    action: str,
    admin_note: str | None,
) -> dict:
    if action not in {"dismiss", "warn", "suspend", "none"}:
        raise HTTPException(status_code=422, detail="Invalid report action.")
    admin_note = (admin_note or "").strip() or None
    if action == "suspend" and not admin_note:
        raise HTTPException(status_code=422, detail="An admin note is required to suspend an account.")

    report = get_report(report_id)
    if report["status"] not in ("open", "reviewing"):
        raise HTTPException(status_code=409, detail="This report has already been resolved.")
    now = datetime.utcnow().isoformat()
    status = "dismissed" if action == "dismiss" else "actioned"
    conn = _get_conn()
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT status, reported_user_id, reporter_id FROM Reports WHERE id = ?",
            (report_id,),
        ).fetchone()
        if not current or current[0] not in ("open", "reviewing"):
            conn.execute("ROLLBACK")
            raise HTTPException(status_code=409, detail="This report has already been resolved.")
        conn.execute(
            """
            UPDATE Reports
            SET status = ?, admin_note = ?, resolution_action = ?,
                resolved_by = ?, resolved_at = ?
            WHERE id = ?
            """,
            (status, admin_note, action, admin_id, now, report_id),
        )
        if action == "warn":
            conn.execute(
                """
                UPDATE Users SET
                    moderation_status = CASE WHEN moderation_status = 'suspended' THEN 'suspended' ELSE 'warned' END,
                    moderation_note = CASE WHEN moderation_status = 'suspended' THEN moderation_note ELSE 'An administrator issued a moderation warning.' END
                WHERE id = ?
                """,
                (current[1],),
            )
        elif action == "suspend":
            conn.execute(
                "UPDATE Users SET moderation_status = 'suspended', moderation_note = 'Suspended by an administrator following review. Contact support if you believe this is a mistake.' WHERE id = ?",
                (current[1],),
            )
        conn.execute("COMMIT")
    except HTTPException:
        raise
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    cancellation_warning = None
    if action == "suspend":
        try:
            _cancel_open_hosted_events(report["reported_user_id"])
        except Exception as exc:
            logger.exception(
                "Could not cancel all hosted events for suspended user %s",
                report["reported_user_id"],
            )
            cancellation_warning = "Account was suspended, but one or more hosted events could not be cancelled."
    if action in {"warn", "suspend"}:
        _notify_user(
            report["reported_user_id"],
            "An administrator reviewed an account concern. Please review the community guidelines.",
            "Account notice",
        )
    _notify_user(
        report["reporter_id"],
        "We reviewed your report. Thank you for helping keep the community safe.",
        "Report reviewed",
    )
    result = {"status": status, "action": action}
    if cancellation_warning:
        result["warning"] = cancellation_warning
    return result


def unsuspend_user(user_id: str) -> dict:
    if not fetch_query("SELECT id FROM Users WHERE id = ?", (user_id,)):
        raise HTTPException(status_code=404, detail="User not found.")
    run_query(
        "UPDATE Users SET moderation_status = NULL, moderation_note = NULL WHERE id = ?",
        (user_id,),
    )
    return {"status": "unsuspended"}
