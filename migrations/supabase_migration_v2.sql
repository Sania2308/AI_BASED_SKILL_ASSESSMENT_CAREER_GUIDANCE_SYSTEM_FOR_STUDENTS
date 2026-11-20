-- ==============================================================================
-- SkillGuide v2.0 Safe Additive Migration for Supabase PostgreSQL
-- Preserves ALL existing tables, student accounts, and records.
-- Safe to run multiple times (idempotent DDL with IF NOT EXISTS).
-- ==============================================================================

-- 1. Safe column extensions on existing tables
ALTER TABLE extracted_skills ADD COLUMN IF NOT EXISTS verification_status TEXT DEFAULT 'resume_extracted';
ALTER TABLE skill_assessments ADD COLUMN IF NOT EXISTS verification_source TEXT DEFAULT 'assessment_verified';
ALTER TABLE roadmap_progress ADD COLUMN IF NOT EXISTS skill_name TEXT DEFAULT '';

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

ALTER TABLE skill_swap_requests ADD COLUMN IF NOT EXISTS assessment_status TEXT DEFAULT 'NOT_STARTED';
ALTER TABLE skill_swap_requests ADD COLUMN IF NOT EXISTS latest_attempt_uuid TEXT DEFAULT '';
ALTER TABLE skill_swap_requests ADD COLUMN IF NOT EXISTS latest_score INTEGER DEFAULT NULL;
ALTER TABLE skill_swap_requests ADD COLUMN IF NOT EXISTS completed_at TEXT DEFAULT '';
ALTER TABLE skill_swap_requests ADD COLUMN IF NOT EXISTS rejected_reason TEXT DEFAULT '';

-- Backfill verification_status on existing extracted_skills safely
UPDATE extracted_skills
SET verification_status = CASE
    WHEN source = 'file_upload' THEN 'resume_extracted'
    ELSE 'self_reported'
END
WHERE verification_status IS NULL OR verification_status = '';

-- 2. Dynamic Technical Skills Catalog
CREATE TABLE IF NOT EXISTS technical_skills (
    id SERIAL PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    slug TEXT UNIQUE NOT NULL,
    category TEXT DEFAULT 'Programming',
    description TEXT DEFAULT '',
    passing_score INTEGER DEFAULT 60,
    is_active INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_technical_skills_slug ON technical_skills(slug);
CREATE INDEX IF NOT EXISTS idx_technical_skills_active ON technical_skills(is_active);

-- 3. Dynamic Technical MCQ Question Bank
CREATE TABLE IF NOT EXISTS technical_questions (
    id SERIAL PRIMARY KEY,
    skill_id INTEGER NOT NULL REFERENCES technical_skills(id) ON DELETE CASCADE,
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
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_technical_questions_skill ON technical_questions(skill_id);
CREATE INDEX IF NOT EXISTS idx_technical_questions_active ON technical_questions(skill_id, is_active);

-- 4. Assessment Attempts (Authoritative Server-Side Attempt Lifecycle)
CREATE TABLE IF NOT EXISTS assessment_attempts (
    id SERIAL PRIMARY KEY,
    attempt_uuid TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    skill_id INTEGER NOT NULL REFERENCES technical_skills(id) ON DELETE CASCADE,
    skill_name TEXT NOT NULL,
    assessment_context TEXT DEFAULT 'technical',
    swap_request_id INTEGER DEFAULT NULL REFERENCES skill_swap_requests(id) ON DELETE SET NULL,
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
    verification_hash TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_attempts_user_skill ON assessment_attempts(user_id, skill_id);
CREATE INDEX IF NOT EXISTS idx_attempts_uuid ON assessment_attempts(attempt_uuid);
CREATE INDEX IF NOT EXISTS idx_attempts_swap ON assessment_attempts(swap_request_id);

-- 5. Questions Served & Responses Per Attempt (Tracks Seen Questions + Shuffled Options)
CREATE TABLE IF NOT EXISTS assessment_attempt_questions (
    id SERIAL PRIMARY KEY,
    attempt_id INTEGER NOT NULL REFERENCES assessment_attempts(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES technical_questions(id) ON DELETE CASCADE,
    question_order INTEGER NOT NULL,
    option_order_json TEXT NOT NULL,
    selected_option TEXT DEFAULT '',
    is_correct INTEGER DEFAULT NULL,
    CONSTRAINT uq_attempt_question UNIQUE(attempt_id, question_id)
);

CREATE INDEX IF NOT EXISTS idx_attempt_questions_attempt ON assessment_attempt_questions(attempt_id);
CREATE INDEX IF NOT EXISTS idx_attempt_questions_qid ON assessment_attempt_questions(question_id);

-- 6. Broad 5-Domain Objective Competency Question Pool
CREATE TABLE IF NOT EXISTS competency_questions (
    id SERIAL PRIMARY KEY,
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

CREATE INDEX IF NOT EXISTS idx_competency_questions_domain ON competency_questions(domain, is_active);

-- 7. Broad 5-Domain Competency Assessment Attempts
CREATE TABLE IF NOT EXISTS competency_assessments (
    id SERIAL PRIMARY KEY,
    attempt_uuid TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT DEFAULT 'IN_PROGRESS',
    started_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    submitted_at TEXT DEFAULT '',
    overall_score INTEGER DEFAULT 0,
    correct_count INTEGER DEFAULT 0,
    total_questions INTEGER DEFAULT 10,
    questions_json TEXT DEFAULT '[]',
    responses_json TEXT DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_competency_assessments_user ON competency_assessments(user_id);
CREATE INDEX IF NOT EXISTS idx_competency_assessments_uuid ON competency_assessments(attempt_uuid);

-- 8. Broad 5-Domain Competency Domain-Wise Scores
CREATE TABLE IF NOT EXISTS competency_domain_scores (
    id SERIAL PRIMARY KEY,
    assessment_id INTEGER NOT NULL REFERENCES competency_assessments(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    domain TEXT NOT NULL,
    correct_count INTEGER NOT NULL DEFAULT 0,
    total_questions INTEGER NOT NULL DEFAULT 2,
    score INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT uq_competency_domain_score UNIQUE(assessment_id, domain)
);

CREATE INDEX IF NOT EXISTS idx_competency_domain_scores_user ON competency_domain_scores(user_id);

-- 9. Peer-to-Peer Skill Swap Sessions
CREATE TABLE IF NOT EXISTS skill_swap_sessions (
    id SERIAL PRIMARY KEY,
    swap_request_id INTEGER NOT NULL REFERENCES skill_swap_requests(id) ON DELETE CASCADE,
    scheduled_date TEXT NOT NULL,
    scheduled_time TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    teaching_notes TEXT DEFAULT '',
    confirmed_by_mentor INTEGER DEFAULT 0,
    confirmed_at TEXT DEFAULT '',
    created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_swap_sessions_req ON skill_swap_sessions(swap_request_id);

-- 10. Peer-to-Peer Skill Swap Assessments
CREATE TABLE IF NOT EXISTS skill_swap_assessments (
    id SERIAL PRIMARY KEY,
    swap_request_id INTEGER NOT NULL REFERENCES skill_swap_requests(id) ON DELETE CASCADE,
    attempt_id INTEGER REFERENCES assessment_attempts(id) ON DELETE SET NULL,
    attempt_uuid TEXT NOT NULL,
    learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    skill_name TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    passed INTEGER NOT NULL DEFAULT 0,
    submitted_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_swap_assessments_req ON skill_swap_assessments(swap_request_id);

-- 11. Peer-to-Peer Skill Swap Status Audit History
CREATE TABLE IF NOT EXISTS skill_swap_status_history (
    id SERIAL PRIMARY KEY,
    swap_request_id INTEGER NOT NULL REFERENCES skill_swap_requests(id) ON DELETE CASCADE,
    from_status TEXT DEFAULT '',
    to_status TEXT NOT NULL,
    changed_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_swap_history_req ON skill_swap_status_history(swap_request_id);

-- 12. Secure Career Assessment Report Verifications
CREATE TABLE IF NOT EXISTS report_verifications (
    id SERIAL PRIMARY KEY,
    report_id TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    verification_hash TEXT UNIQUE NOT NULL,
    overall_score INTEGER DEFAULT NULL,
    verified_skills_count INTEGER DEFAULT 0,
    top_career TEXT DEFAULT '',
    attempt_refs_json TEXT DEFAULT '[]',
    snapshot_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_report_verifications_user ON report_verifications(user_id);
CREATE INDEX IF NOT EXISTS idx_report_verifications_rid ON report_verifications(report_id);
