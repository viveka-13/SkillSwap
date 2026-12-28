"""
Split Trust Scoring Engine (Skill Quality vs Reliability)

Replaces the single raw star average with two explainable 0-5 scores:
1. skill_quality_score: Bayesian-smoothed peer skill/teaching ratings.
2. reliability_score: Weighted blend of observed completion behaviour (60%)
   and peer reliability ratings (40%).
3. trust_score: Blended overall score (50% skill quality, 50% reliability),
   kept on Users.trust_score for backward compatibility.
"""

import uuid
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, List

from agent.memory import _get_conn, fetch_query

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Named Scoring Constants
# ---------------------------------------------------------------------------

# Bayesian prior mean (3.5/5) pulls small sample sizes toward a neutral-positive baseline
PRIOR_MEAN = 3.5

# Number of virtual prior ratings (3) so a single 5-star review gives (3*3.5 + 5)/4 = 3.88, not 5.0
PRIOR_WEIGHT = 3

# Laplace/Bayesian smoothing for behaviour reliability: 5 * (pos + 2) / (pos + neg + 3)
# A brand-new user with 1 completion starts at 5*(3)/(4)=3.75; 0/0 with smoothing would be 3.33
BEHAVIOUR_SMOOTH_POS = 2.0
BEHAVIOUR_SMOOTH_DENOM = 3.0

# Reliability blend: behaviour cannot be retaliated against, so it carries 60% weight
RELIABILITY_BEHAVIOUR_WEIGHT = 0.6
RELIABILITY_PEER_WEIGHT = 0.4

# Overall trust_score blend (50% skill quality, 50% reliability)
OVERALL_SKILL_WEIGHT = 0.5
OVERALL_RELIABILITY_WEIGHT = 0.5

# Minimum combined data points before a user graduates from the "New" badge
IS_NEW_THRESHOLD = 3

# Minimum score delta required to append an audit row to TrustHistory
HISTORY_CHANGE_THRESHOLD = 0.05

# Maximum TrustHistory rows ever fetched in a query / returned to self-viewer
HISTORY_READ_CAP = 50
HISTORY_SELF_VIEW_LIMIT = 20

# Reliability farming guard: only the first 3 completed exchanges with the same
# partner in any rolling 30-day window carry full weight (1.0); further ones carry 0.25.
PARTNER_FULL_WEIGHT_CAP = 3
PARTNER_DIMINISHED_WEIGHT = 0.25
PARTNER_ROLLING_WINDOW_DAYS = 30

# Matchmaking ranking constants for split trust
LOW_RELIABILITY_THRESHOLD = 2.5
LOW_RELIABILITY_MIN_COUNT = 3
LOW_RELIABILITY_PENALTY = 15


def _parse_ts(ts_val: Any) -> Optional[datetime]:
    """Parse SQLite timestamp or ISO string to UTC datetime."""
    if not ts_val:
        return None
    try:
        s = str(ts_val).strip().replace("Z", "+00:00").replace(" ", "T")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _compute_weighted_1to1_positives(rows: List[tuple]) -> tuple:
    """
    Given [(partner_id, timestamp_str), ...] ordered chronologically,
    apply diminishing weight per partner pair:
    first PARTNER_FULL_WEIGHT_CAP (3) completed exchanges with the same partner
    within any rolling 30-day window count 1.0 each; further ones count 0.25.
    Returns (weighted_sum, raw_count, distinct_partners).
    """
    partner_history: Dict[str, List[Optional[datetime]]] = {}
    weighted_sum = 0.0
    window = timedelta(days=PARTNER_ROLLING_WINDOW_DAYS)

    for partner_id, ts_raw in rows:
        pid = partner_id or "unknown"
        dt = _parse_ts(ts_raw)
        prev_list = partner_history.setdefault(pid, [])
        if dt is None:
            in_window = len(prev_list)
        else:
            in_window = sum(1 for p_dt in prev_list if p_dt is None or (dt - p_dt) <= window)

        if in_window < PARTNER_FULL_WEIGHT_CAP:
            weighted_sum += 1.0
        else:
            weighted_sum += PARTNER_DIMINISHED_WEIGHT
        prev_list.append(dt)

    return weighted_sum, len(rows), len(partner_history)


def _score_changed(old_val: Optional[float], new_val: Optional[float]) -> bool:
    """Return True if a score appeared/disappeared or shifted by more than HISTORY_CHANGE_THRESHOLD."""
    if old_val is None and new_val is None:
        return False
    if (old_val is None) != (new_val is None):
        return True
    return abs(float(old_val) - float(new_val)) > HISTORY_CHANGE_THRESHOLD


def recompute_trust(user_id: str, reason: str = "recompute") -> Optional[Dict[str, Any]]:
    """
    Recompute skill_quality_score, reliability_score, counts, and overall trust_score
    for `user_id` inside a single BEGIN IMMEDIATE SQLite transaction.
    Idempotent and safe under concurrent calls.
    """
    conn = _get_conn()
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        c = conn.cursor()

        c.execute(
            "SELECT trust_score, skill_quality_score, reliability_score FROM Users WHERE id = ?",
            (user_id,),
        )
        u_row = c.fetchone()
        if not u_row:
            conn.execute("ROLLBACK")
            return None

        old_overall, old_skill, old_rel = u_row[0], u_row[1], u_row[2]

        # ------------------------------------------------------------------
        # 1. Skill Quality (Bayesian average of 1-to-1 + Event skill_ratings)
        # ------------------------------------------------------------------
        c.execute(
            """
            SELECT skill_rating FROM Ratings
            WHERE reviewee_id = ? AND skill_rating IS NOT NULL
            UNION ALL
            SELECT skill_rating FROM EventRatings
            WHERE reviewee_id = ? AND skill_rating IS NOT NULL
            """,
            (user_id, user_id),
        )
        skill_rows = [r[0] for r in c.fetchall() if r[0] is not None]
        skill_count = len(skill_rows)
        if skill_count > 0:
            skill_quality = round(
                (PRIOR_WEIGHT * PRIOR_MEAN + sum(skill_rows)) / (PRIOR_WEIGHT + skill_count),
                2,
            )
        else:
            skill_quality = None

        # ------------------------------------------------------------------
        # 2. Reliability — (a) Observed Behaviour
        # ------------------------------------------------------------------
        # Positives: completed 1-to-1 exchanges (diminishing weight per partner pair
        # in rolling 30 days) + attended events + hosted completed events
        c.execute(
            """
            SELECT CASE WHEN user1_id = ? THEN user2_id ELSE user1_id END as partner_id,
                   COALESCE(completed_at, created_at) as dt
            FROM Matches
            WHERE (user1_id = ? OR user2_id = ?) AND status = 'completed'
            ORDER BY COALESCE(completed_at, created_at) ASC, rowid ASC
            """,
            (user_id, user_id, user_id),
        )
        completed_rows = c.fetchall()
        weighted_1to1, completed_1to1, _distinct_partners = _compute_weighted_1to1_positives(completed_rows)

        c.execute(
            "SELECT COUNT(*) FROM EventParticipants WHERE user_id = ? AND status = 'attended'",
            (user_id,),
        )
        attended_events = c.fetchone()[0] or 0

        c.execute(
            "SELECT COUNT(*) FROM Events WHERE host_id = ? AND status = 'completed'",
            (user_id,),
        )
        hosted_completed = c.fetchone()[0] or 0

        positives = weighted_1to1 + attended_events + hosted_events_or_zero(hosted_completed) if False else (weighted_1to1 + attended_events + hosted_completed)
        raw_positives = completed_1to1 + attended_events + hosted_completed

        # Negatives:
        # - Accepted/in-progress 1-to-1 exchanges cancelled or removed by THIS user
        #   (Matches.cancelled_by and Matches.removed_by identify the initiator;
        #    cancellations by the other party do NOT penalize this user.
        #    If a legacy cancelled row has NULL cancelled_by, neither party is penalized.)
        c.execute(
            """
            SELECT COUNT(*) FROM Matches
            WHERE (user1_id = ? OR user2_id = ?)
              AND (
                  (status = 'cancelled' AND cancelled_by = ?
                   AND COALESCE(cancel_reason, '') != 'user blocked')
                  OR (status = 'removed' AND removed_by = ?)
              )
            """,
            (user_id, user_id, user_id, user_id),
        )
        cancelled_by_user = c.fetchone()[0] or 0

        # - Event no-shows by this user
        c.execute(
            "SELECT COUNT(*) FROM EventParticipants WHERE user_id = ? AND status = 'no_show'",
            (user_id,),
        )
        event_no_shows = c.fetchone()[0] or 0

        # - Events abandoned by this user as host (>48h unconfirmed)
        c.execute(
            """
            SELECT COUNT(*) FROM Events
            WHERE host_id = ? AND status = 'cancelled'
              AND cancel_reason = 'host did not confirm completion'
            """,
            (user_id,),
        )
        events_abandoned = c.fetchone()[0] or 0

        negatives = cancelled_by_user + event_no_shows + events_abandoned

        behaviour_score: Optional[float] = None
        if positives + negatives > 0:
            behaviour_score = (
                5.0 * (positives + BEHAVIOUR_SMOOTH_POS) / (positives + negatives + BEHAVIOUR_SMOOTH_DENOM)
            )

        # ------------------------------------------------------------------
        # 2. Reliability — (b) Peer Reliability Ratings
        # ------------------------------------------------------------------
        c.execute(
            """
            SELECT reliability_rating FROM Ratings
            WHERE reviewee_id = ? AND reliability_rating IS NOT NULL
            UNION ALL
            SELECT reliability_rating FROM EventRatings
            WHERE reviewee_id = ? AND reliability_rating IS NOT NULL
            """,
            (user_id, user_id),
        )
        peer_rel_rows = [r[0] for r in c.fetchall() if r[0] is not None]
        peer_rel_count = len(peer_rel_rows)

        peer_rel_score: Optional[float] = None
        if peer_rel_count > 0:
            peer_rel_score = (
                (PRIOR_WEIGHT * PRIOR_MEAN + sum(peer_rel_rows)) / (PRIOR_WEIGHT + peer_rel_count)
            )

        # Combine behaviour (60%) + peer (40%)
        if behaviour_score is not None and peer_rel_score is not None:
            reliability = round(
                RELIABILITY_BEHAVIOUR_WEIGHT * behaviour_score + RELIABILITY_PEER_WEIGHT * peer_rel_score,
                2,
            )
        elif behaviour_score is not None:
            reliability = round(behaviour_score, 2)
        elif peer_rel_score is not None:
            reliability = round(peer_rel_score, 2)
        else:
            reliability = None

        reliability_event_count = raw_positives + negatives + peer_rel_count

        # ------------------------------------------------------------------
        # 3. Overall Blended Score (kept in Users.trust_score)
        # ------------------------------------------------------------------
        if skill_quality is not None and reliability is not None:
            overall = round(
                OVERALL_SKILL_WEIGHT * skill_quality + OVERALL_RELIABILITY_WEIGHT * reliability,
                2,
            )
        elif skill_quality is not None:
            overall = skill_quality
        elif reliability is not None:
            overall = reliability
        else:
            # Neither exists: preserve existing default (0.0) so new users behave as before
            overall = old_overall if old_overall is not None else 0.0

        # ------------------------------------------------------------------
        # 4. Persist to Users & conditionally append TrustHistory
        # ------------------------------------------------------------------
        c.execute(
            """
            UPDATE Users
            SET skill_quality_score = ?,
                reliability_score = ?,
                skill_rating_count = ?,
                reliability_event_count = ?,
                trust_score = ?
            WHERE id = ?
            """,
            (skill_quality, reliability, skill_count, reliability_event_count, overall, user_id),
        )

        if (
            _score_changed(old_skill, skill_quality)
            or _score_changed(old_rel, reliability)
            or _score_changed(old_overall, overall)
        ):
            c.execute(
                """
                INSERT INTO TrustHistory (id, user_id, skill_quality_score, reliability_score, overall_score, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (str(uuid.uuid4()), user_id, skill_quality, reliability, overall, reason),
            )

        conn.execute("COMMIT")
        return {
            "user_id": user_id,
            "skill_quality_score": skill_quality,
            "reliability_score": reliability,
            "skill_rating_count": skill_count,
            "reliability_event_count": reliability_event_count,
            "trust_score": overall,
        }
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def recompute_all(reason: str = "recompute all", user_ids: Optional[List[str]] = None) -> int:
    """Recompute split trust scores for all users or a supplied subset."""
    if user_ids is None:
        user_rows = fetch_query("SELECT id FROM Users")
    elif not user_ids:
        return 0
    else:
        unique_ids = list(dict.fromkeys(user_ids))
        placeholders = ",".join("?" for _ in unique_ids)
        user_rows = fetch_query(
            f"SELECT id FROM Users WHERE id IN ({placeholders})",
            tuple(unique_ids),
        )
    updated = 0
    for row in user_rows:
        try:
            res = recompute_trust(row["id"], reason=reason)
            if res is not None:
                updated += 1
        except Exception as e:
            logger.warning("recompute_all failed for user %s: %s", row["id"], e)
    return updated


def get_trust_breakdown(user_id: str, viewer_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Build the API breakdown payload for GET /api/users/{id}/trust.
    Only includes TrustHistory (last 20 rows, capped at 50) when viewer_id == user_id.
    """
    rows = fetch_query(
        """
        SELECT id, trust_score, skill_quality_score, reliability_score,
               skill_rating_count, reliability_event_count
        FROM Users
        WHERE id = ?
        """,
        (user_id,),
    )
    if not rows:
        return None
    u = rows[0]

    skill_count = u.get("skill_rating_count") or 0
    rel_count = u.get("reliability_event_count") or 0
    is_new = (skill_count + rel_count) < IS_NEW_THRESHOLD

    # Compute completed vs not_completed counts + distinct partner count for the summary
    completed_1to1_rows = fetch_query(
        """
        SELECT CASE WHEN user1_id = ? THEN user2_id ELSE user1_id END as partner_id
        FROM Matches
        WHERE (user1_id = ? OR user2_id = ?) AND status = 'completed'
        """,
        (user_id, user_id, user_id),
    )
    completed_1to1 = len(completed_1to1_rows)
    distinct_partners = len({r["partner_id"] for r in completed_1to1_rows if r.get("partner_id")})
    attended_events = fetch_query(
        "SELECT COUNT(*) as cnt FROM EventParticipants WHERE user_id = ? AND status = 'attended'",
        (user_id,),
    )[0]["cnt"]
    hosted_completed = fetch_query(
        "SELECT COUNT(*) as cnt FROM Events WHERE host_id = ? AND status = 'completed'",
        (user_id,),
    )[0]["cnt"]
    completed_total = completed_1to1 + attended_events + hosted_completed

    cancelled_by_user = fetch_query(
        """
        SELECT COUNT(*) as cnt FROM Matches
        WHERE (user1_id = ? OR user2_id = ?)
          AND (
              (status = 'cancelled' AND cancelled_by = ?
               AND COALESCE(cancel_reason, '') != 'user blocked')
              OR (status = 'removed' AND removed_by = ?)
          )
        """,
        (user_id, user_id, user_id, user_id),
    )[0]["cnt"]
    no_shows = fetch_query(
        "SELECT COUNT(*) as cnt FROM EventParticipants WHERE user_id = ? AND status = 'no_show'",
        (user_id,),
    )[0]["cnt"]
    abandoned_events = fetch_query(
        "SELECT COUNT(*) as cnt FROM Events WHERE host_id = ? AND status = 'cancelled' AND cancel_reason = 'host did not confirm completion'",
        (user_id,),
    )[0]["cnt"]
    not_completed_total = cancelled_by_user + no_shows + abandoned_events

    payload: Dict[str, Any] = {
        "overall": u.get("trust_score") or 0.0,
        "skill_quality": {
            "score": u.get("skill_quality_score"),
            "count": skill_count,
        },
        "reliability": {
            "score": u.get("reliability_score"),
            "count": rel_count,
            "completion": {
                "completed": completed_total,
                "not_completed": not_completed_total,
                "exchanges_count": completed_1to1,
                "distinct_people": distinct_partners,
            },
        },
        "is_new": is_new,
    }

    if viewer_id and viewer_id == user_id:
        history_rows = fetch_query(
            f"""
            SELECT id, skill_quality_score, reliability_score, overall_score, reason, created_at
            FROM TrustHistory
            WHERE user_id = ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT {HISTORY_READ_CAP}
            """,
            (user_id,),
        )
        payload["history"] = history_rows[:HISTORY_SELF_VIEW_LIMIT]

    return payload
