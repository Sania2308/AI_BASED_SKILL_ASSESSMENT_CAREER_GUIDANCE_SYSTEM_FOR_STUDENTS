import os
import sqlite3
import re
from datetime import datetime
from flask import g, current_app
from app.config import Config
from app.services.question_seed import (
    DEFAULT_TECHNICAL_SKILLS,
    DEFAULT_TECHNICAL_QUESTIONS,
    DEFAULT_COMPETENCY_QUESTIONS,
)
from werkzeug.security import generate_password_hash

# Try importing psycopg2 for production PostgreSQL support
try:
    import psycopg2
    import psycopg2.extras
    PSYCOPG2_AVAILABLE = True
except ImportError:
    PSYCOPG2_AVAILABLE = False


def translate_query_for_postgres(sql: str) -> str:
    """
    Translates SQLite parameter placeholders ('?') to PostgreSQL placeholders ('%s'),
    preserving literal '?' inside single or double-quoted string literals.
    """
    tokens = []
    in_single_quote = False
    in_double_quote = False
    i = 0
    n = len(sql)
    while i < n:
        c = sql[i]
        if c == "'" and not in_double_quote:
            if i + 1 < n and sql[i + 1] == "'":
                tokens.append("''")
                i += 2
                continue
            in_single_quote = not in_single_quote
            tokens.append(c)
        elif c == '"' and not in_single_quote:
            if i + 1 < n and sql[i + 1] == '"':
                tokens.append('""')
                i += 2
                continue
            in_double_quote = not in_double_quote
            tokens.append(c)
        elif c == '?' and not in_single_quote and not in_double_quote:
            tokens.append('%s')
        else:
            tokens.append(c)
        i += 1
    return "".join(tokens)


class PostgresRow(dict):
    """
    Row object wrapper that provides both dictionary access (`row['email']`, `dict(row)`)
    and tuple index access (`row[0]`), mirroring `sqlite3.Row` exactly.
    """
    def __init__(self, cols, vals):
        super().__init__(zip(cols, vals))
        self._vals = list(vals)
        self._cols = list(cols)

    def __getitem__(self, item):
        if isinstance(item, int):
            return self._vals[item]
        return super().__getitem__(item)

    def keys(self):
        return self._cols

    def values(self):
        return self._vals

    def items(self):
        return list(zip(self._cols, self._vals))


class PostgresCursorWrapper:
    """
    Cursor wrapper providing SQLite-compatible API over a psycopg2 cursor:
    - Automatically translates '?' query parameters to '%s'.
    - Ignores SQLite PRAGMA commands safely.
    - Sets `lastrowid` on INSERT operations using RETURNING id.
    - Converts fetched tuples into PostgresRow objects.
    """
    def __init__(self, raw_cursor):
        self._cursor = raw_cursor
        self.lastrowid = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def execute(self, sql, params=None):
        clean_sql = sql.strip()
        # No-op SQLite PRAGMAs on PostgreSQL
        if clean_sql.upper().startswith("PRAGMA"):
            return self

        translated = translate_query_for_postgres(sql)
        upper_translated = translated.strip().upper()
        is_insert = upper_translated.startswith("INSERT INTO")
        has_returning = "RETURNING" in upper_translated

        if is_insert and not has_returning:
            # Strip trailing semicolon before appending RETURNING id
            clean_translated = translated.rstrip().rstrip(";")
            translated_with_ret = f"{clean_translated} RETURNING id"
            try:
                self._cursor.execute("SAVEPOINT insert_savepoint")
                self._cursor.execute(translated_with_ret, params or ())
                row = self._cursor.fetchone()
                if row:
                    self.lastrowid = row[0]
                self._cursor.execute("RELEASE SAVEPOINT insert_savepoint")
            except Exception:
                try:
                    self._cursor.execute("ROLLBACK TO SAVEPOINT insert_savepoint")
                except Exception:
                    pass
                self._cursor.execute(translated, params or ())
                self.lastrowid = None
        else:
            self._cursor.execute(translated, params or ())
            self.lastrowid = None
        return self

    def executemany(self, sql, seq_of_params):
        clean_sql = sql.strip()
        if clean_sql.upper().startswith("PRAGMA"):
            return self
        translated = translate_query_for_postgres(sql)
        self._cursor.executemany(translated, seq_of_params)
        return self

    def fetchone(self):
        if self._cursor.description is None:
            return None
        val = self._cursor.fetchone()
        if val is None:
            return None
        cols = [desc[0] for desc in self._cursor.description]
        return PostgresRow(cols, val)

    def fetchall(self):
        if self._cursor.description is None:
            return []
        rows = self._cursor.fetchall()
        if not rows:
            return []
        cols = [desc[0] for desc in self._cursor.description]
        return [PostgresRow(cols, r) for r in rows]

    def fetchmany(self, size=None):
        if self._cursor.description is None:
            return []
        rows = self._cursor.fetchmany(size) if size else self._cursor.fetchmany()
        if not rows:
            return []
        cols = [desc[0] for desc in self._cursor.description]
        return [PostgresRow(cols, r) for r in rows]

    @property
    def description(self):
        return self._cursor.description

    @property
    def rowcount(self):
        return self._cursor.rowcount

    def close(self):
        return self._cursor.close()


class PostgresConnectionWrapper:
    """
    Connection wrapper providing SQLite-compatible API over a psycopg2 connection:
    - Provides `connection.execute(sql, params)` convenience method.
    - Manages wrapped cursors, commits, rollbacks, and connection closing.
    """
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()

    def cursor(self):
        return PostgresCursorWrapper(self._conn.cursor())

    def execute(self, sql, params=None):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def close(self):
        return self._conn.close()


def normalize_postgres_url(url: str) -> str:
    """Ensures postgresql:// prefix and sslmode=require compatibility for cloud providers like Supabase."""
    if not url:
        return url
    url = url.strip()
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    if "sslmode=" not in url:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}sslmode=require"
    return url


def get_db():
    """
    Returns the active database connection for the current Flask request context.
    Uses Supabase PostgreSQL if DATABASE_URL is configured; otherwise uses SQLite in development.
    """
    if "db" not in g:
        db_url = current_app.config.get("DATABASE_URL") or os.environ.get("DATABASE_URL")
        is_prod = current_app.config.get("IS_PRODUCTION", False) or bool(os.environ.get("VERCEL"))

        if db_url and PSYCOPG2_AVAILABLE:
            normalized_url = normalize_postgres_url(db_url)
            try:
                raw_conn = psycopg2.connect(normalized_url, connect_timeout=10)
                raw_conn.autocommit = False
                g.db = PostgresConnectionWrapper(raw_conn)
            except Exception as e:
                current_app.logger.error("Failed to connect to PostgreSQL database: %s", str(e))
                raise
        elif is_prod and current_app.config.get("DATABASE") == Config.DATABASE:
            # In production, do not silently fall back to read-only SQLite
            if not PSYCOPG2_AVAILABLE:
                msg = "PostgreSQL driver (psycopg2) is not available in the environment."
            else:
                msg = "Missing required environment variable: DATABASE_URL. Please configure DATABASE_URL in Vercel → Project → Settings → Environment Variables."
            current_app.logger.error(msg)
            raise RuntimeError(msg)
        else:
            db_path = current_app.config.get("DATABASE", Config.DATABASE)
            g.db = sqlite3.connect(db_path)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON;")
    return g.db


def close_db(e=None):
    """Closes the current request's database connection if open."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def get_direct_db(db_path=None, db_url=None):
    """
    Returns a direct database connection outside of the Flask request lifecycle.
    Useful for schema initialization, background jobs, and migrations.
    """
    url = db_url or os.environ.get("DATABASE_URL")
    if url and PSYCOPG2_AVAILABLE:
        normalized_url = normalize_postgres_url(url)
        raw_conn = psycopg2.connect(normalized_url, connect_timeout=10)
        raw_conn.autocommit = False
        return PostgresConnectionWrapper(raw_conn)

    if not db_path:
        db_path = Config.DATABASE
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path=None, db_url=None):
    """
    Initializes and verifies the database schema and seeds initial data.
    Automatically handles PostgreSQL (Supabase) or SQLite based on configuration.
    """
    url = db_url or os.environ.get("DATABASE_URL")
    is_prod = False
    try:
        if current_app:
            is_prod = current_app.config.get("IS_PRODUCTION", False)
    except RuntimeError:
        pass
    if not is_prod:
        is_prod = os.environ.get("APP_ENV", "").lower() in ("production", "prod") or bool(os.environ.get("VERCEL"))

    if url and PSYCOPG2_AVAILABLE:
        # PostgreSQL (Supabase) initialization
        conn = get_direct_db(db_url=url)
        cur = conn.cursor()

        # Check if users table already exists to avoid re-running full schema on every cold start
        cur._cursor.execute("SELECT 1 FROM information_schema.tables WHERE table_name = 'users'")
        table_exists = bool(cur._cursor.fetchone())

        if not table_exists:
            # Read and execute supabase_schema.sql if present
            schema_path = os.path.join(Config.BASE_DIR, "supabase_schema.sql")
            if os.path.exists(schema_path):
                with open(schema_path, "r", encoding="utf-8") as f:
                    schema_sql = f.read()
                cur._cursor.execute(schema_sql)
                conn.commit()
        else:
            # Check if v2 tables exist; apply safe additive migration if missing
            cur._cursor.execute("SELECT 1 FROM information_schema.tables WHERE table_name = 'technical_skills'")
            v2_exists = bool(cur._cursor.fetchone())
            if not v2_exists:
                mig_path = os.path.join(Config.BASE_DIR, "migrations", "supabase_migration_v2.sql")
                if os.path.exists(mig_path):
                    with open(mig_path, "r", encoding="utf-8") as f:
                        mig_sql = f.read()
                    cur._cursor.execute(mig_sql)
                    conn.commit()

            # Ensure location and email verification columns exist on users table in PostgreSQL
            try:
                cur._cursor.execute("""
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS institution TEXT DEFAULT '';
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS city TEXT DEFAULT '';
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS state TEXT DEFAULT '';
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS latitude DOUBLE PRECISION DEFAULT NULL;
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS longitude DOUBLE PRECISION DEFAULT NULL;
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS location_share_mode TEXT DEFAULT 'institution';
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS location_updated_at TEXT DEFAULT '';
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified INTEGER DEFAULT 0;
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_hash TEXT DEFAULT '';
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_expires_at TEXT DEFAULT '';
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_attempts INTEGER DEFAULT 0;
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_resend_after TEXT DEFAULT '';
                    ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified_at TEXT DEFAULT '';
                """)
                conn.commit()
            except Exception:
                pass

        # Idempotently seed technical skills, technical questions, and competency questions
        seed_dynamic_question_banks(conn)
        seed_initial_user_locations(conn)

        # Seed admin user if none exists
        cur.execute("SELECT id FROM users WHERE role = 'admin'")
        if not cur.fetchone():
            admin_email = os.environ.get("ADMIN_EMAIL", "admin@skillguide.edu")
            admin_pass = os.environ.get("ADMIN_INITIAL_PASSWORD", "admin123")
            now_str = datetime.now().isoformat(timespec="seconds")
            cur.execute("""
                INSERT INTO users (name, email, password_hash, role, bio, course, year, skill_points, email_verified, email_verified_at, created_at)
                VALUES (?, ?, ?, 'admin', 'SkillGuide Academic Administrator', 'Administration', 'Faculty', 500, 1, ?, ?)
            """, ("Administrator", admin_email, generate_password_hash(admin_pass), now_str, now_str))
            conn.commit()

        conn.close()
        return

    if is_prod and not url and (not db_path or db_path == Config.DATABASE):
        raise RuntimeError(
            "Missing required environment variable: DATABASE_URL. "
            "SkillGuide in production requires Supabase PostgreSQL. "
            "Please configure DATABASE_URL in Vercel → Project → Settings → Environment Variables."
        )

    # SQLite local development initialization
    conn = get_direct_db(db_path)
    cur = conn.cursor()

    # 1. Base users table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT DEFAULT 'student',
            bio TEXT DEFAULT '',
            course TEXT DEFAULT 'Computer Science',
            year TEXT DEFAULT '3rd Year',
            skill_points INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );
    """)

    # Check and add missing columns to users if migrating
    user_cols = [r[1] for r in cur.execute("PRAGMA table_info(users)").fetchall()]
    if "role" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'student'")
    if "skill_points" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN skill_points INTEGER DEFAULT 0")
    if "institution" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN institution TEXT DEFAULT ''")
    if "city" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN city TEXT DEFAULT ''")
    if "state" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN state TEXT DEFAULT ''")
    if "latitude" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN latitude REAL DEFAULT NULL")
    if "longitude" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN longitude REAL DEFAULT NULL")
    if "location_share_mode" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN location_share_mode TEXT DEFAULT 'institution'")
    if "location_updated_at" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN location_updated_at TEXT DEFAULT ''")
    if "email_verified" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER DEFAULT 0")
    if "otp_hash" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN otp_hash TEXT DEFAULT ''")
    if "otp_expires_at" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN otp_expires_at TEXT DEFAULT ''")
    if "otp_attempts" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN otp_attempts INTEGER DEFAULT 0")
    if "otp_resend_after" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN otp_resend_after TEXT DEFAULT ''")
    if "email_verified_at" not in user_cols:
        cur.execute("ALTER TABLE users ADD COLUMN email_verified_at TEXT DEFAULT ''")

    # 2. Overall assessment table
    cur.execute("""
        CREATE TABLE IF NOT EXISTS assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            overall INTEGER NOT NULL,
            technical INTEGER NOT NULL,
            problem_solving INTEGER NOT NULL,
            communication INTEGER NOT NULL,
            domain_knowledge INTEGER NOT NULL,
            learning_ability INTEGER DEFAULT 50,
            correct INTEGER NOT NULL,
            total INTEGER NOT NULL,
            taken_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    assess_cols = [r[1] for r in cur.execute("PRAGMA table_info(assessments)").fetchall()]
    if "learning_ability" not in assess_cols:
        cur.execute("ALTER TABLE assessments ADD COLUMN learning_ability INTEGER DEFAULT 50")

    # 3. Assessment history (retake audit trail)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS assessment_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            assessment_type TEXT NOT NULL,
            score INTEGER NOT NULL,
            level TEXT DEFAULT '',
            correct INTEGER NOT NULL,
            total INTEGER NOT NULL,
            details_json TEXT DEFAULT '{}',
            taken_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    # 4. Extracted skills from resume/text
    cur.execute("""
        CREATE TABLE IF NOT EXISTS extracted_skills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            skill TEXT NOT NULL,
            category TEXT DEFAULT 'General',
            source TEXT DEFAULT 'text',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, skill),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    ext_cols = [r[1] for r in cur.execute("PRAGMA table_info(extracted_skills)").fetchall()]
    if "category" not in ext_cols:
        cur.execute("ALTER TABLE extracted_skills ADD COLUMN category TEXT DEFAULT 'General'")
    if "source" not in ext_cols:
        cur.execute("ALTER TABLE extracted_skills ADD COLUMN source TEXT DEFAULT 'text'")
    if "created_at" not in ext_cols:
        cur.execute("ALTER TABLE extracted_skills ADD COLUMN created_at TEXT DEFAULT ''")

    # 5. Verified technical skills
    cur.execute("""
        CREATE TABLE IF NOT EXISTS skill_assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            skill TEXT NOT NULL,
            score INTEGER NOT NULL,
            level TEXT NOT NULL,
            correct INTEGER NOT NULL,
            total INTEGER NOT NULL,
            verification_hash TEXT DEFAULT '',
            taken_at TEXT NOT NULL,
            UNIQUE(user_id, skill),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    skill_cols = [r[1] for r in cur.execute("PRAGMA table_info(skill_assessments)").fetchall()]
    if "verification_hash" not in skill_cols:
        cur.execute("ALTER TABLE skill_assessments ADD COLUMN verification_hash TEXT DEFAULT ''")

    # 6. Learning skills
    cur.execute("""
        CREATE TABLE IF NOT EXISTS learning_skills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            skill TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, skill),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    # 7. Career preferences & target career
    cur.execute("""
        CREATE TABLE IF NOT EXISTS career_preferences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            preferred_career TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    # 8. Interactive roadmap progress
    cur.execute("""
        CREATE TABLE IF NOT EXISTS roadmap_progress (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            career_name TEXT NOT NULL,
            step_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            category TEXT DEFAULT 'Course',
            status TEXT DEFAULT 'Not Started',
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, career_name, step_id),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    # 9. Peer-to-peer Skill Swap requests
    cur.execute("""
        CREATE TABLE IF NOT EXISTS skill_swap_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL,
            receiver_id INTEGER NOT NULL,
            teach_skill TEXT NOT NULL,
            learn_skill TEXT NOT NULL,
            status TEXT DEFAULT 'Pending',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(sender_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(receiver_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    # 10. Achievements catalog
    cur.execute("""
        CREATE TABLE IF NOT EXISTS achievements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            icon TEXT NOT NULL,
            points INTEGER DEFAULT 20
        );
    """)

    # 11. User unlocked achievements
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_achievements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            achievement_code TEXT NOT NULL,
            unlocked_at TEXT NOT NULL,
            UNIQUE(user_id, achievement_code),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(achievement_code) REFERENCES achievements(code) ON DELETE CASCADE
        );
    """)

    # 12. Verification records ledger prototype
    cur.execute("""
        CREATE TABLE IF NOT EXISTS verification_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            record_type TEXT NOT NULL,
            item_name TEXT NOT NULL,
            score INTEGER DEFAULT 0,
            level TEXT DEFAULT '',
            verification_hash TEXT UNIQUE NOT NULL,
            metadata_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    # 13. Gamification transaction ledger (deduplication)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS skill_point_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            action_key TEXT NOT NULL,
            reference_id TEXT DEFAULT '',
            points INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(user_id, action_key, reference_id),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    # --- SkillGuide v2.0 Safe Additive Column Migrations ---
    ext_cols2 = [r[1] for r in cur.execute("PRAGMA table_info(extracted_skills)").fetchall()]
    if "verification_status" not in ext_cols2:
        cur.execute("ALTER TABLE extracted_skills ADD COLUMN verification_status TEXT DEFAULT 'resume_extracted'")
        cur.execute("""
            UPDATE extracted_skills
            SET verification_status = CASE WHEN source = 'file_upload' THEN 'resume_extracted' ELSE 'self_reported' END
        """)

    sa_cols2 = [r[1] for r in cur.execute("PRAGMA table_info(skill_assessments)").fetchall()]
    if "verification_source" not in sa_cols2:
        cur.execute("ALTER TABLE skill_assessments ADD COLUMN verification_source TEXT DEFAULT 'assessment_verified'")

    rm_cols = [r[1] for r in cur.execute("PRAGMA table_info(roadmap_progress)").fetchall()]
    if "skill_name" not in rm_cols:
        cur.execute("ALTER TABLE roadmap_progress ADD COLUMN skill_name TEXT DEFAULT ''")

    swap_cols = [r[1] for r in cur.execute("PRAGMA table_info(skill_swap_requests)").fetchall()]
    if "assessment_status" not in swap_cols:
        cur.execute("ALTER TABLE skill_swap_requests ADD COLUMN assessment_status TEXT DEFAULT 'NOT_STARTED'")
    if "latest_attempt_uuid" not in swap_cols:
        cur.execute("ALTER TABLE skill_swap_requests ADD COLUMN latest_attempt_uuid TEXT DEFAULT ''")
    if "latest_score" not in swap_cols:
        cur.execute("ALTER TABLE skill_swap_requests ADD COLUMN latest_score INTEGER DEFAULT NULL")
    if "completed_at" not in swap_cols:
        cur.execute("ALTER TABLE skill_swap_requests ADD COLUMN completed_at TEXT DEFAULT ''")
    if "rejected_reason" not in swap_cols:
        cur.execute("ALTER TABLE skill_swap_requests ADD COLUMN rejected_reason TEXT DEFAULT ''")

    # --- SkillGuide v2.0 New Tables ---
    cur.execute("""
        CREATE TABLE IF NOT EXISTS technical_skills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            slug TEXT UNIQUE NOT NULL,
            category TEXT DEFAULT 'Programming',
            description TEXT DEFAULT '',
            passing_score INTEGER DEFAULT 60,
            is_active INTEGER DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS technical_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            skill_id INTEGER NOT NULL,
            question_text TEXT NOT NULL,
            option_a TEXT NOT NULL,
            option_b TEXT NOT NULL,
            option_c TEXT NOT NULL,
            option_d TEXT NOT NULL,
            correct_answer TEXT NOT NULL CHECK (correct_answer IN ('A', 'B', 'C', 'D')),
            explanation TEXT DEFAULT '',
            difficulty TEXT DEFAULT 'Medium',
            topic TEXT DEFAULT 'General',
            is_active INTEGER DEFAULT 1,
            created_at TEXT NOT NULL,
            FOREIGN KEY(skill_id) REFERENCES technical_skills(id) ON DELETE CASCADE
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS assessment_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_uuid TEXT UNIQUE NOT NULL,
            user_id INTEGER NOT NULL,
            skill_id INTEGER NOT NULL,
            skill_name TEXT NOT NULL,
            assessment_context TEXT DEFAULT 'technical',
            swap_request_id INTEGER DEFAULT NULL,
            status TEXT DEFAULT 'IN_PROGRESS',
            started_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            submitted_at TEXT DEFAULT '',
            total_questions INTEGER NOT NULL DEFAULT 0,
            correct_count INTEGER DEFAULT 0,
            score INTEGER DEFAULT 0,
            passed INTEGER DEFAULT 0,
            level TEXT DEFAULT '',
            question_pool_exhausted INTEGER DEFAULT 0,
            reused_questions_count INTEGER DEFAULT 0,
            verification_hash TEXT DEFAULT '',
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(skill_id) REFERENCES technical_skills(id) ON DELETE CASCADE,
            FOREIGN KEY(swap_request_id) REFERENCES skill_swap_requests(id) ON DELETE SET NULL
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS assessment_attempt_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_id INTEGER NOT NULL,
            question_id INTEGER NOT NULL,
            question_order INTEGER NOT NULL,
            option_order_json TEXT NOT NULL,
            selected_option TEXT DEFAULT '',
            is_correct INTEGER DEFAULT NULL,
            UNIQUE(attempt_id, question_id),
            FOREIGN KEY(attempt_id) REFERENCES assessment_attempts(id) ON DELETE CASCADE,
            FOREIGN KEY(question_id) REFERENCES technical_questions(id) ON DELETE CASCADE
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS competency_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL,
            question_text TEXT NOT NULL,
            option_a TEXT NOT NULL,
            option_b TEXT NOT NULL,
            option_c TEXT NOT NULL,
            option_d TEXT NOT NULL,
            correct_answer TEXT NOT NULL CHECK (correct_answer IN ('A', 'B', 'C', 'D')),
            explanation TEXT DEFAULT '',
            difficulty TEXT DEFAULT 'Medium',
            is_active INTEGER DEFAULT 1,
            created_at TEXT NOT NULL
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS competency_assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_uuid TEXT UNIQUE NOT NULL,
            user_id INTEGER NOT NULL,
            status TEXT DEFAULT 'IN_PROGRESS',
            started_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            submitted_at TEXT DEFAULT '',
            overall_score INTEGER DEFAULT 0,
            correct_count INTEGER DEFAULT 0,
            total_questions INTEGER DEFAULT 10,
            questions_json TEXT DEFAULT '[]',
            responses_json TEXT DEFAULT '{}',
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS competency_domain_scores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assessment_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            domain TEXT NOT NULL,
            correct_count INTEGER NOT NULL DEFAULT 0,
            total_questions INTEGER NOT NULL DEFAULT 2,
            score INTEGER NOT NULL DEFAULT 0,
            UNIQUE(assessment_id, domain),
            FOREIGN KEY(assessment_id) REFERENCES competency_assessments(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS skill_swap_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            swap_request_id INTEGER NOT NULL,
            scheduled_date TEXT NOT NULL,
            scheduled_time TEXT NOT NULL,
            skill_name TEXT NOT NULL,
            teaching_notes TEXT DEFAULT '',
            confirmed_by_mentor INTEGER DEFAULT 0,
            confirmed_at TEXT DEFAULT '',
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(swap_request_id) REFERENCES skill_swap_requests(id) ON DELETE CASCADE,
            FOREIGN KEY(created_by) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS skill_swap_assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            swap_request_id INTEGER NOT NULL,
            attempt_id INTEGER,
            attempt_uuid TEXT NOT NULL,
            learner_id INTEGER NOT NULL,
            skill_name TEXT NOT NULL,
            score INTEGER NOT NULL DEFAULT 0,
            passed INTEGER NOT NULL DEFAULT 0,
            submitted_at TEXT NOT NULL,
            FOREIGN KEY(swap_request_id) REFERENCES skill_swap_requests(id) ON DELETE CASCADE,
            FOREIGN KEY(attempt_id) REFERENCES assessment_attempts(id) ON DELETE SET NULL,
            FOREIGN KEY(learner_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS skill_swap_status_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            swap_request_id INTEGER NOT NULL,
            from_status TEXT DEFAULT '',
            to_status TEXT NOT NULL,
            changed_by INTEGER NOT NULL,
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(swap_request_id) REFERENCES skill_swap_requests(id) ON DELETE CASCADE,
            FOREIGN KEY(changed_by) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS report_verifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id TEXT UNIQUE NOT NULL,
            user_id INTEGER NOT NULL,
            verification_hash TEXT UNIQUE NOT NULL,
            overall_score INTEGER DEFAULT NULL,
            verified_skills_count INTEGER DEFAULT 0,
            top_career TEXT DEFAULT '',
            attempt_refs_json TEXT DEFAULT '[]',
            snapshot_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
    """)

    # Seed predefined achievements if empty
    cur.execute("SELECT COUNT(*) FROM achievements")
    if cur.fetchone()[0] == 0:
        default_achievements = [
            ("profile_complete", "Profile Pioneer", "Complete your student profile details and bio", "bi-person-check", 10),
            ("resume_uploaded", "Resume Decoder", "Upload or analyze your resume text via AI/NLP", "bi-file-earmark-code", 10),
            ("assessment_master", "Assessment Master", "Complete the comprehensive 5-domain skill assessment", "bi-award", 20),
            ("python_verified", "Python Verified", "Pass the Python technical skill verification test", "bi-patch-check-fill", 30),
            ("first_verified_skill", "Certified Scholar", "Verify your first technical skill with high proficiency", "bi-shield-check", 30),
            ("multi_skilled", "Polymath", "Successfully verify 3 or more technical skills", "bi-gem", 50),
            ("career_explorer", "Career Explorer", "Explore personalized career recommendations and set a career goal", "bi-compass", 15),
            ("roadmap_pioneer", "Roadmap Pioneer", "Complete a learning roadmap milestone for your target role", "bi-signpost-split", 10),
            ("skill_mentor", "Skill Mentor", "Complete a verified peer-to-peer skill swap exchange", "bi-people", 40),
            ("blockchain_badged", "Cryptographic Trust", "Mint a deterministic blockchain-prototype skill certificate", "bi-link-45deg", 25)
        ]
        cur.executemany("INSERT INTO achievements(code, title, description, icon, points) VALUES (?,?,?,?,?)", default_achievements)

    # Seed an admin user if not present
    cur.execute("SELECT id FROM users WHERE role = 'admin'")
    if not cur.fetchone():
        try:
            admin_email = os.environ.get("ADMIN_EMAIL", "admin@skillguide.edu")
            admin_pass = os.environ.get("ADMIN_INITIAL_PASSWORD", "admin123")
            now_str = datetime.now().isoformat(timespec="seconds")
            cur.execute("""
                INSERT INTO users(name, email, password_hash, role, bio, course, year, skill_points, email_verified, email_verified_at, created_at)
                VALUES (?, ?, ?, 'admin', 'SkillGuide Academic Administrator', 'Administration', 'Faculty', 500, 1, ?, ?)
            """, ("Administrator", admin_email, generate_password_hash(admin_pass), now_str, now_str))
        except Exception:
            pass

    conn.commit()
    seed_dynamic_question_banks(conn)
    seed_initial_user_locations(conn)
    conn.close()


def seed_initial_user_locations(conn):
    """
    Idempotently seeds verified authentic academic institutions and valid coordinates
    for default and sample student users who do not have locations configured.
    Guarantees no fake, synthetic, or random coordinates.
    """
    sample_mappings = [
        ("san@gmail.com", "Indian Institute of Science (IISc)", "Bengaluru", "Karnataka", 13.0219, 77.5671),
        ("pav@gmail.com", "RV College of Engineering (RVCE)", "Bengaluru", "Karnataka", 12.9237, 77.4987),
        ("live_verifier@university.edu", "PES University", "Bengaluru", "Karnataka", 12.9344, 77.5345),
        ("tejaswini@gmail.com", "BMS College of Engineering (BMSCE)", "Bengaluru", "Karnataka", 12.9410, 77.5655),
        ("sona@gmail.com", "IIIT Bangalore (IIIT-B)", "Bengaluru", "Karnataka", 12.8407, 77.6638),
        ("diya@gmail.com", "Ramaiah Institute of Technology (MSRIT)", "Bengaluru", "Karnataka", 13.0308, 77.5649),
        ("neha@gmail.com", "IIIT Hyderabad (IIIT-H)", "Hyderabad", "Telangana", 17.4455, 78.3489),
        ("harsh@gmail.com", "IIT Madras (IIT-M)", "Chennai", "Tamil Nadu", 12.9915, 80.2337),
        ("chethan@gmail.com", "COEP Technological University", "Pune", "Maharashtra", 18.5293, 73.8565),
        ("deeksha@gmail.com", "IIT Bombay (IIT-B)", "Mumbai", "Maharashtra", 19.1334, 72.9133),
        ("bhavi@gmail.com", "Delhi Technological University (DTU)", "Delhi NCR", "Delhi", 28.7501, 77.1177),
    ]
    cur = conn.cursor()
    now_str = datetime.now().isoformat(timespec="seconds")

    # Mark existing admin and sample students as verified so existing tests and logins continue seamlessly
    try:
        cur.execute("""
            UPDATE users
            SET email_verified = 1, email_verified_at = ?
            WHERE role = 'admin' AND (email_verified IS NULL OR email_verified = 0)
        """, (now_str,))
    except Exception:
        pass

    for email, inst, city, state, lat, lng in sample_mappings:
        try:
            cur.execute("""
                UPDATE users
                SET institution = ?, city = ?, state = ?, latitude = ?, longitude = ?,
                    location_share_mode = 'institution', location_updated_at = ?,
                    email_verified = 1, email_verified_at = COALESCE(NULLIF(email_verified_at, ''), ?)
                WHERE email = ? AND (latitude IS NULL OR latitude = 0 OR institution IS NULL OR institution = '' OR email_verified = 0)
            """, (inst, city, state, lat, lng, now_str, now_str, email))
        except Exception:
            pass
    conn.commit()


def seed_dynamic_question_banks(conn):
    """
    Idempotently seeds technical_skills, technical_questions, and competency_questions.
    Never overwrites existing admin-edited skills or questions.
    """
    cur = conn.cursor()
    now_str = datetime.now().isoformat(timespec="seconds")

    # 1. Seed technical skills
    for name, slug, category, desc, passing_score in DEFAULT_TECHNICAL_SKILLS:
        cur.execute("SELECT id FROM technical_skills WHERE slug = ? OR LOWER(name) = LOWER(?)", (slug, name))
        row = cur.fetchone()
        if not row:
            cur.execute("""
                INSERT INTO technical_skills (name, slug, category, description, passing_score, is_active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            """, (name, slug, category, desc, passing_score, now_str, now_str))

    # 2. Seed technical questions per skill (only if skill currently has 0 questions)
    cur.execute("SELECT id, name FROM technical_skills")
    skill_map = {r["name"]: r["id"] for r in cur.fetchall()}

    for skill_name, questions in DEFAULT_TECHNICAL_QUESTIONS.items():
        skill_id = skill_map.get(skill_name)
        if not skill_id:
            continue
        cur.execute("SELECT COUNT(*) FROM technical_questions WHERE skill_id = ?", (skill_id,))
        existing_cnt = cur.fetchone()[0]
        if existing_cnt == 0:
            for q_text, oa, ob, oc, od, correct, expl, diff, topic in questions:
                cur.execute("""
                    INSERT INTO technical_questions
                    (skill_id, question_text, option_a, option_b, option_c, option_d, correct_answer, explanation, difficulty, topic, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """, (skill_id, q_text, oa, ob, oc, od, correct, expl, diff, topic, now_str))

    # 3. Seed 5-domain competency questions (only if table is empty)
    cur.execute("SELECT COUNT(*) FROM competency_questions")
    if cur.fetchone()[0] == 0:
        for domain, q_text, oa, ob, oc, od, correct, expl, diff in DEFAULT_COMPETENCY_QUESTIONS:
            cur.execute("""
                INSERT INTO competency_questions
                (domain, question_text, option_a, option_b, option_c, option_d, correct_answer, explanation, difficulty, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """, (domain, q_text, oa, ob, oc, od, correct, expl, diff, now_str))

    conn.commit()
