import sqlite3
import os
import uuid
from typing import Any
import chromadb

DEFAULT_SQLITE_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "hyperlocal.db"))
DEFAULT_CHROMA_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "chroma_db"))
SQLITE_PATH = os.path.abspath(os.environ.get("SKILLSWAP_SQLITE_PATH", DEFAULT_SQLITE_PATH))
CHROMA_PATH = os.path.abspath(os.environ.get("SKILLSWAP_CHROMA_PATH", DEFAULT_CHROMA_PATH))

if os.environ.get("SKILLSWAP_TEST_MODE") == "1":
    if SQLITE_PATH == DEFAULT_SQLITE_PATH or CHROMA_PATH == DEFAULT_CHROMA_PATH:
        raise RuntimeError("Tests must use temporary SQLite and Chroma paths, never live data.")

os.makedirs(os.path.dirname(SQLITE_PATH), exist_ok=True)

# ChromaDB Init
chroma_client = chromadb.PersistentClient(path=CHROMA_PATH)
try:
    skills_collection = chroma_client.get_collection("skills")
except:
    skills_collection = chroma_client.create_collection("skills")

try:
    profiles_collection = chroma_client.get_collection("profiles")
except:
    profiles_collection = chroma_client.create_collection("profiles")

def init_db():
    conn = sqlite3.connect(SQLITE_PATH, timeout=20.0)
    conn.execute('pragma journal_mode=wal')
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS Users (
            id TEXT PRIMARY KEY,
            name TEXT,
            email TEXT UNIQUE,
            password_hash TEXT,
            phone TEXT,
            profile_pic TEXT,
            city TEXT,
            lat REAL,
            lon REAL,
            bio TEXT,
            trust_score REAL DEFAULT 0,
            wallet_balance INTEGER DEFAULT 10,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS Skills (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            skill_name TEXT,
            type TEXT, -- 'offered' or 'needed'
            FOREIGN KEY (user_id) REFERENCES Users(id)
        );
        CREATE TABLE IF NOT EXISTS Matches (
            id TEXT PRIMARY KEY,
            user1_id TEXT,
            user2_id TEXT,
            compatibility_score REAL,
            ai_reasoning TEXT,
            status TEXT DEFAULT 'pending', -- 'pending', 'accepted', 'in_progress', 'completed', 'cancelled', 'rejected'
            credits_held INTEGER DEFAULT 0,
            requester_confirmed BOOLEAN DEFAULT 0,
            acceptor_confirmed BOOLEAN DEFAULT 0,
            escrow_created_at TIMESTAMP,
            completed_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS Messages (
            id TEXT PRIMARY KEY,
            match_id TEXT,
            sender_id TEXT,
            content TEXT,
            is_flagged BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS ExchangeHistory (
            id TEXT PRIMARY KEY,
            match_id TEXT,
            completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            credits_transferred INTEGER
        );
        CREATE TABLE IF NOT EXISTS Ratings (
            id TEXT PRIMARY KEY,
            exchange_id TEXT,
            reviewer_id TEXT,
            reviewee_id TEXT,
            rating INTEGER,
            review_text TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS CommunityFeed (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            content TEXT,
            post_type TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS PushSubscriptions (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            p256dh_key TEXT NOT NULL,
            auth_key TEXT NOT NULL,
            user_agent TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES Users(id)
        );
        CREATE TABLE IF NOT EXISTS Notifications (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            content TEXT,
            is_read BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS VoiceMessages (
            id TEXT PRIMARY KEY,
            match_id TEXT,
            sender_id TEXT,
            filename TEXT,
            duration REAL DEFAULT 0,
            original_text TEXT DEFAULT '',
            translated_text TEXT DEFAULT '',
            language_code TEXT DEFAULT '',
            translation_status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS YoutubeLinks (
            id TEXT PRIMARY KEY,
            match_id TEXT,
            sender_id TEXT,
            url TEXT,
            video_id TEXT,
            title TEXT DEFAULT '',
            thumbnail TEXT DEFAULT '',
            channel TEXT DEFAULT '',
            duration TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS Calls (
            id TEXT PRIMARY KEY,
            match_id TEXT,
            caller_id TEXT,
            receiver_id TEXT,
            call_type TEXT,
            status TEXT DEFAULT 'completed',
            duration INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            transcript TEXT,
            summary TEXT,
            summary_status TEXT DEFAULT 'none'
        );
        CREATE TABLE IF NOT EXISTS LearningPaths (
            id TEXT PRIMARY KEY,
            match_id TEXT,
            generated_for_user_id TEXT,
            skill_name TEXT,
            plan_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (match_id) REFERENCES Matches(id),
            FOREIGN KEY (generated_for_user_id) REFERENCES Users(id)
        );
        CREATE TABLE IF NOT EXISTS FraudFlags (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            flag_type TEXT,
            detail TEXT,
            severity TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP,
            resolved_by TEXT,
            FOREIGN KEY (user_id) REFERENCES Users(id)
        );
        CREATE TABLE IF NOT EXISTS SharedNotes (
            id TEXT PRIMARY KEY,
            match_id TEXT,
            content TEXT,
            last_edited_by TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (match_id) REFERENCES Matches(id),
            FOREIGN KEY (last_edited_by) REFERENCES Users(id)
        );

        CREATE TABLE IF NOT EXISTS UserStreaks (
            user_id TEXT PRIMARY KEY,
            current_streak INTEGER DEFAULT 0,
            longest_streak INTEGER DEFAULT 0,
            last_completed_period TEXT,
            FOREIGN KEY (user_id) REFERENCES Users(id)
        );
        CREATE TABLE IF NOT EXISTS Badges (
            id TEXT PRIMARY KEY,
            code TEXT UNIQUE,
            name TEXT,
            description TEXT,
            criteria_type TEXT,
            criteria_value TEXT
        );
        CREATE TABLE IF NOT EXISTS UserBadges (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            badge_id TEXT,
            awarded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES Users(id),
            FOREIGN KEY (badge_id) REFERENCES Badges(id),
            UNIQUE(user_id, badge_id)
        );
        CREATE TABLE IF NOT EXISTS Reports (
            id TEXT PRIMARY KEY,
            reporter_id TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            reported_user_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            details TEXT,
            evidence_snapshot TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            priority TEXT NOT NULL DEFAULT 'normal',
            admin_note TEXT,
            resolution_action TEXT,
            resolved_by TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP,
            FOREIGN KEY (reporter_id) REFERENCES Users(id),
            FOREIGN KEY (reported_user_id) REFERENCES Users(id),
            FOREIGN KEY (resolved_by) REFERENCES Users(id)
        );
        CREATE TABLE IF NOT EXISTS Blocks (
            id TEXT PRIMARY KEY,
            blocker_id TEXT NOT NULL,
            blocked_id TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (blocker_id, blocked_id),
            FOREIGN KEY (blocker_id) REFERENCES Users(id),
            FOREIGN KEY (blocked_id) REFERENCES Users(id)
        );
        CREATE TABLE IF NOT EXISTS RefreshTokens (
            token_hash TEXT PRIMARY KEY,
            family_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            revoked_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES Users(id)
        );
        CREATE INDEX IF NOT EXISTS idx_refresh_tokens_family ON RefreshTokens(family_id);
        CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user ON RefreshTokens(user_id);
        CREATE TABLE IF NOT EXISTS RevokedTokens (
            jti TEXT PRIMARY KEY,
            expires_at TIMESTAMP NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_revoked_tokens_expiry ON RevokedTokens(expires_at);
    """)
    # Safely add preferred_language to Users if it doesn't exist
    try:
        c.execute("ALTER TABLE Users ADD COLUMN preferred_language TEXT DEFAULT 'English'")
    except:
        pass  # Column already exists
        
    try:
        c.execute("ALTER TABLE Skills ADD COLUMN level TEXT DEFAULT 'beginner'")
    except:
        pass # Column already exists

    # Migrations for guided skill entry (description + category)
    try:
        c.execute("ALTER TABLE Skills ADD COLUMN description TEXT")
    except:
        pass  # Column already exists
    try:
        c.execute("ALTER TABLE Skills ADD COLUMN category TEXT")
    except:
        pass  # Column already exists
    
    # Migrations for escrow features
    try:
        c.execute("ALTER TABLE Matches ADD COLUMN credits_held INTEGER DEFAULT 0")
        c.execute("ALTER TABLE Matches ADD COLUMN requester_confirmed BOOLEAN DEFAULT 0")
        c.execute("ALTER TABLE Matches ADD COLUMN acceptor_confirmed BOOLEAN DEFAULT 0")
        c.execute("ALTER TABLE Matches ADD COLUMN escrow_created_at TIMESTAMP")
        c.execute("ALTER TABLE Matches ADD COLUMN completed_at TIMESTAMP")
    except:
        pass # Columns already exist

    # Migrations for call summaries
    try:
        c.execute("ALTER TABLE Calls ADD COLUMN transcript TEXT")
        c.execute("ALTER TABLE Calls ADD COLUMN summary TEXT")
        c.execute("ALTER TABLE Calls ADD COLUMN summary_status TEXT DEFAULT 'none'")
    except:
        pass # Columns already exist

    # Migrations for fraud detection
    try:
        c.execute("ALTER TABLE Users ADD COLUMN fraud_flag TEXT")
    except:
        pass
    try:
        c.execute("ALTER TABLE Users ADD COLUMN fraud_flag_reason TEXT")
    except:
        pass
    try:
        c.execute("ALTER TABLE Users ADD COLUMN fraud_flagged_at TIMESTAMP")
    except:
        pass
    for col, coltype in [
        ("moderation_status", "TEXT"),
        ("moderation_note", "TEXT"),
    ]:
        try:
            c.execute(f"ALTER TABLE Users ADD COLUMN {col} {coltype}")
        except:
            pass
    try:
        c.execute("ALTER TABLE Matches ADD COLUMN cancelled_by TEXT")
    except:
        pass
    try:
        c.execute("ALTER TABLE Matches ADD COLUMN cancel_reason TEXT")
    except:
        pass
        
    # --- Remove connection columns ---
    try:
        c.execute("ALTER TABLE Matches ADD COLUMN removed_by TEXT")
        c.execute("ALTER TABLE Matches ADD COLUMN removed_at TIMESTAMP")
    except:
        pass



    # Migration for leaderboard privacy
    try:
        c.execute("ALTER TABLE Users ADD COLUMN leaderboard_visible BOOLEAN DEFAULT 1")
    except:
        pass  # Column already exists

    # Group Skill Events tables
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
    c.execute("CREATE INDEX IF NOT EXISTS idx_reports_status_created ON Reports(status, created_at);")
    c.execute("CREATE INDEX IF NOT EXISTS idx_reports_user_status_created ON Reports(reported_user_id, status, created_at);")
    c.execute("CREATE INDEX IF NOT EXISTS idx_blocks_blocker ON Blocks(blocker_id);")
    c.execute("CREATE INDEX IF NOT EXISTS idx_blocks_blocked ON Blocks(blocked_id);")

    # Guarded ALTER TABLE for reminder_sent on EventParticipants
    try:
        c.execute("ALTER TABLE EventParticipants ADD COLUMN reminder_sent BOOLEAN DEFAULT 0")
    except:
        pass  # Column already exists

    # Group Skill Event Messages
    c.execute("""
        CREATE TABLE IF NOT EXISTS EventMessages (
            id TEXT PRIMARY KEY,
            event_id TEXT NOT NULL,
            sender_id TEXT NOT NULL,
            content TEXT NOT NULL,
            is_flagged BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (event_id) REFERENCES Events(id),
            FOREIGN KEY (sender_id) REFERENCES Users(id)
        );
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_event_msgs_event ON EventMessages(event_id, created_at);")

    # Group Skill Event Ratings
    c.execute("""
        CREATE TABLE IF NOT EXISTS EventRatings (
            id TEXT PRIMARY KEY,
            event_id TEXT NOT NULL,
            reviewer_id TEXT NOT NULL,
            reviewee_id TEXT NOT NULL,
            rating INTEGER NOT NULL,
            review_text TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (event_id) REFERENCES Events(id),
            FOREIGN KEY (reviewer_id) REFERENCES Users(id),
            FOREIGN KEY (reviewee_id) REFERENCES Users(id),
            UNIQUE (event_id, reviewer_id)
        );
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_event_ratings_reviewee ON EventRatings(reviewee_id);")

    # --- Split Trust Score Migrations ---
    trust_columns_just_added = False
    for col, coltype in [
        ("skill_quality_score", "REAL"),
        ("reliability_score", "REAL"),
        ("skill_rating_count", "INTEGER DEFAULT 0"),
        ("reliability_event_count", "INTEGER DEFAULT 0"),
    ]:
        try:
            c.execute(f"ALTER TABLE Users ADD COLUMN {col} {coltype}")
            if col == "skill_quality_score":
                trust_columns_just_added = True
        except Exception:
            pass  # Column already exists

    for tbl in ("Ratings", "EventRatings"):
        for col, coltype in [
            ("skill_rating", "INTEGER"),
            ("reliability_rating", "INTEGER"),
        ]:
            try:
                c.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {coltype}")
            except Exception:
                pass  # Column already exists
        c.execute(f"UPDATE {tbl} SET skill_rating = rating WHERE skill_rating IS NULL AND rating IS NOT NULL")

    c.execute("""
        CREATE TABLE IF NOT EXISTS TrustHistory (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            skill_quality_score REAL,
            reliability_score REAL,
            overall_score REAL,
            reason TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES Users(id)
        );
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_trust_history_user ON TrustHistory(user_id, created_at);")


    # --- Message deletion columns (WhatsApp-style) ---
    for table in ["Messages", "VoiceMessages", "YoutubeLinks"]:
        for col, coltype in [
            ("deleted_for_everyone", "BOOLEAN DEFAULT 0"),
            ("deleted_for_everyone_at", "TIMESTAMP"),
            ("deleted_for_sender", "BOOLEAN DEFAULT 0"),
            ("deleted_for_recipient", "BOOLEAN DEFAULT 0"),
        ]:
            try:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coltype}")
            except:
                pass  # Column already exists

    try:
        conn.commit()
    finally:
        conn.close()

    return trust_columns_just_added

_TRUST_MIGRATION_JUST_RAN = init_db()

def _get_conn():
    # Increase timeout significantly and use WAL mode to handle concurrency better
    conn = sqlite3.connect(SQLITE_PATH, timeout=20.0)
    conn.execute('pragma journal_mode=wal')
    return conn

def run_query(query: str, params: tuple = ()):
    conn = _get_conn()
    try:
        c = conn.cursor()
        c.execute(query, params)
        conn.commit()
        lastrowid = c.lastrowid
        return lastrowid
    finally:
        conn.close()

def fetch_query(query: str, params: tuple = ()):
    conn = _get_conn()
    try:
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute(query, params)
        rows = [dict(row) for row in c.fetchall()]
        return rows
    finally:
        conn.close()


_USER_REFERENCE_COLUMNS = {
    "user_id",
    "user1_id",
    "user2_id",
    "sender_id",
    "receiver_id",
    "caller_id",
    "reviewer_id",
    "reviewee_id",
    "host_id",
    "generated_for_user_id",
    "last_edited_by",
    "cancelled_by",
    "removed_by",
    "resolved_by",
    "reporter_id",
    "reported_user_id",
    "blocker_id",
    "blocked_id",
}


def create_user_with_skills(
    *,
    user_id: str,
    name: str,
    email: str,
    password_hash: str,
    city: str,
    lat: float,
    lon: float,
    bio: str,
    preferred_language: str,
    skills_offered: list,
    offered_level: str,
    skills_needed: list,
    needed_level: str,
) -> str:
    """Create an account and its skill rows/embeddings using registration defaults."""
    skill_rows = []
    embedding_rows = []

    for skill_type, raw_skills, fallback_level in (
        ("offered", skills_offered, offered_level),
        ("needed", skills_needed, needed_level),
    ):
        for raw_skill in raw_skills:
            if isinstance(raw_skill, dict):
                skill_name = raw_skill.get("skill_name", "")
                description = raw_skill.get("description") or None
                level = raw_skill.get("level", fallback_level)
                category = raw_skill.get("category") or None
            else:
                skill_name = str(raw_skill)
                description = None
                level = fallback_level
                category = None

            skill_id = str(uuid.uuid4())
            skill_rows.append(
                (skill_id, user_id, skill_name, skill_type, level, description, category)
            )
            embedding_rows.append(
                (
                    skill_id,
                    f"{skill_name}: {description}" if description else skill_name,
                    {
                        "user_id": user_id,
                        "type": skill_type,
                        "skill_name": skill_name,
                        "level": level,
                        **({"category": category} if category else {}),
                    },
                )
            )

    conn = _get_conn()
    conn.isolation_level = None
    embeddings_attempted = False
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO Users
                (id, name, email, password_hash, city, lat, lon, bio, preferred_language)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                name,
                email,
                password_hash,
                city,
                lat,
                lon,
                bio,
                preferred_language,
            ),
        )
        conn.executemany(
            """
            INSERT INTO Skills (id, user_id, skill_name, type, level, description, category)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            skill_rows,
        )
        if embedding_rows:
            embeddings_attempted = True
            skills_collection.add(
                ids=[row[0] for row in embedding_rows],
                documents=[row[1] for row in embedding_rows],
                metadatas=[row[2] for row in embedding_rows],
            )
        conn.execute("COMMIT")
        return user_id
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        if embeddings_attempted:
            skills_collection.delete(ids=[row[0] for row in embedding_rows])
        raise
    finally:
        conn.close()


def delete_user_cascade(user_id: str) -> bool:
    """Delete one account and its related SQL rows and Chroma embeddings atomically."""
    collections = (skills_collection, profiles_collection)
    embedding_snapshots = []
    for collection in collections:
        snapshot = collection.get(
            where={"user_id": user_id},
            include=["metadatas", "documents", "embeddings"],
        )
        embedding_snapshots.append((collection, snapshot))

    conn = _get_conn()
    conn.isolation_level = None
    changed_collections = []

    def placeholders(values: tuple) -> str:
        return ",".join("?" for _ in values)

    def delete_references(
        table: str,
        match_ids: tuple,
        event_ids: tuple,
        exchange_ids: tuple,
    ) -> int:
        columns = {
            row[1]
            for row in conn.execute(
                f'PRAGMA table_info("{table.replace(chr(34), chr(34) * 2)}")'
            )
        }
        predicates = []
        params = []
        for column in columns:
            if column.lower() in _USER_REFERENCE_COLUMNS:
                predicates.append(f'"{column}" = ?')
                params.append(user_id)
            elif column.lower() == "match_id" and match_ids:
                predicates.append(f'"{column}" IN ({placeholders(match_ids)})')
                params.extend(match_ids)
            elif column.lower() == "event_id" and event_ids:
                predicates.append(f'"{column}" IN ({placeholders(event_ids)})')
                params.extend(event_ids)
            elif column.lower() == "exchange_id" and (exchange_ids or match_ids):
                related_ids = tuple(set(exchange_ids).union(match_ids))
                predicates.append(f'"{column}" IN ({placeholders(related_ids)})')
                params.extend(related_ids)
        if not predicates:
            return 0
        cursor = conn.execute(
            f'DELETE FROM "{table.replace(chr(34), chr(34) * 2)}" WHERE '
            + " OR ".join(predicates),
            params,
        )
        return cursor.rowcount

    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")

        match_rows = conn.execute(
            """
            SELECT id, user1_id, user2_id, status, credits_held
            FROM Matches
            WHERE user1_id = ? OR user2_id = ? OR cancelled_by = ? OR removed_by = ?
            """,
            (user_id, user_id, user_id, user_id),
        ).fetchall()
        match_ids = tuple(row[0] for row in match_rows)
        event_ids = tuple(
            row[0]
            for row in conn.execute("SELECT id FROM Events WHERE host_id = ?", (user_id,))
        )
        exchange_ids = (
            tuple(
                row[0]
                for row in conn.execute(
                    f"SELECT id FROM ExchangeHistory WHERE match_id IN ({placeholders(match_ids)})",
                    match_ids,
                )
            )
            if match_ids
            else ()
        )

        # Return escrow to an external requester if the deleted user was the acceptor.
        for match in match_rows:
            if (
                match[3] == "in_progress"
                and match[2] == user_id
                and match[1] != user_id
                and match[4]
            ):
                conn.execute(
                    "UPDATE Users SET wallet_balance = wallet_balance + ? WHERE id = ?",
                    (match[4], match[1]),
                )

        # Return held event credits to attendees if the deleted user hosted the event.
        if event_ids:
            event_placeholders = placeholders(event_ids)
            attendees = conn.execute(
                f"""
                SELECT user_id, credits_held
                FROM EventParticipants
                WHERE event_id IN ({event_placeholders})
                  AND status = 'confirmed'
                  AND user_id != ?
                """,
                (*event_ids, user_id),
            ).fetchall()
            for attendee_id, credits_held in attendees:
                if credits_held:
                    conn.execute(
                        "UPDATE Users SET wallet_balance = wallet_balance + ? WHERE id = ?",
                        (credits_held, attendee_id),
                    )

        child_tables = (
            "EventRatings",
            "EventMessages",
            "EventParticipants",
            "Ratings",
            "Messages",
            "VoiceMessages",
            "YoutubeLinks",
            "Calls",
            "LearningPaths",
            "SharedNotes",
            "ExchangeHistory",
            "FraudFlags",
            "Reports",
            "Blocks",
            "Notifications",
            "CommunityFeed",
            "UserBadges",
            "UserStreaks",
            "PushSubscriptions",
            "RefreshTokens",
            "Skills",
            "TrustHistory",
        )
        for table in child_tables:
            delete_references(table, match_ids, event_ids, exchange_ids)

        if event_ids:
            conn.execute(
                f"DELETE FROM Events WHERE id IN ({placeholders(event_ids)})",
                event_ids,
            )
        if match_ids:
            conn.execute(
                f"DELETE FROM Matches WHERE id IN ({placeholders(match_ids)})",
                match_ids,
            )
        user_deleted = conn.execute("DELETE FROM Users WHERE id = ?", (user_id,)).rowcount > 0

        for collection, snapshot in embedding_snapshots:
            ids = snapshot.get("ids") or []
            if ids:
                changed_collections.append((collection, snapshot))
                collection.delete(ids=ids)
            remaining = collection.get(where={"user_id": user_id}, include=["metadatas"])
            if remaining.get("ids"):
                raise RuntimeError(
                    f"Failed to remove {len(remaining['ids'])} {collection.name} embeddings "
                    f"for user {user_id}."
                )

        for table in child_tables + ("Events", "Matches"):
            table_columns = conn.execute(
                f'PRAGMA table_info("{table.replace(chr(34), chr(34) * 2)}")'
            ).fetchall()
            for row in table_columns:
                column = row[1]
                lower_column = column.lower()
                if lower_column in _USER_REFERENCE_COLUMNS:
                    query = f'SELECT 1 FROM "{table}" WHERE "{column}" = ? LIMIT 1'
                    params = (user_id,)
                elif lower_column == "match_id" and match_ids:
                    query = (
                        f'SELECT 1 FROM "{table}" WHERE "{column}" '
                        f'IN ({placeholders(match_ids)}) LIMIT 1'
                    )
                    params = match_ids
                elif lower_column == "event_id" and event_ids:
                    query = (
                        f'SELECT 1 FROM "{table}" WHERE "{column}" '
                        f'IN ({placeholders(event_ids)}) LIMIT 1'
                    )
                    params = event_ids
                elif lower_column == "exchange_id" and (exchange_ids or match_ids):
                    related_ids = tuple(set(exchange_ids).union(match_ids))
                    query = (
                        f'SELECT 1 FROM "{table}" WHERE "{column}" '
                        f'IN ({placeholders(related_ids)}) LIMIT 1'
                    )
                    params = related_ids
                else:
                    continue
                if conn.execute(query, params).fetchone():
                    raise RuntimeError(f"Related row remains in {table}.{column}.")
        conn.execute("COMMIT")
        return user_deleted
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        for collection, snapshot in changed_collections:
            ids = snapshot.get("ids") or []
            if not ids:
                continue
            documents = snapshot.get("documents")
            metadatas = snapshot.get("metadatas")
            embeddings = snapshot.get("embeddings")
            restore = {"ids": ids}
            if documents is not None:
                restore["documents"] = documents
            if metadatas is not None:
                restore["metadatas"] = metadatas
            if embeddings is not None:
                restore["embeddings"] = embeddings.tolist() if hasattr(embeddings, "tolist") else embeddings
            collection.upsert(**restore)
        raise
    finally:
        conn.close()
