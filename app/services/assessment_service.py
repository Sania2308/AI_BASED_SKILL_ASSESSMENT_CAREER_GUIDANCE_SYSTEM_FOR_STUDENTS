"""
Authoritative Backend Assessment Engine for SkillGuide:
1. Dynamic Technical Skill Question Bank (DB-backed)
2. Randomized Technical MCQ Attempts (unseen-first selection, shuffled options, server timers,
   attempt limits, ownership enforcement, duplicate-submission prevention, server-side grading)
3. Objective 10-Question 5-Domain Competency MCQ Assessment (2 questions per domain from DB pool)

Security Note (Honest Anti-Cheating Disclosure):
No browser-based MCQ system can guarantee 100% cheat prevention (users can still consult
external resources off-screen). SkillGuide implements practical layered mitigations:
- Never transmitting correct answers or explanations before submission
- Per-attempt question randomization & unseen-question prioritization
- Per-question answer option shuffling
- Authoritative server-side scoring, attempt timers, attempt rate/retest limits, and ownership checks
"""

import json
import random
import urllib.parse
import uuid
from datetime import datetime, timedelta
from app.services.assessment_engine import calculate_proficiency_level
from app.services.crypto_verification import record_verification
from app.services.gamification import award_skill_points, check_and_unlock_achievements
from app.services.security import slugify_skill

COMPETENCY_DOMAINS = [
    "Technical Skills",
    "Problem Solving",
    "Communication",
    "Domain Knowledge",
    "Learning Ability",
]

TECHNICAL_TIME_LIMIT_SECONDS = 15 * 60   # 15 minutes
COMPETENCY_TIME_LIMIT_SECONDS = 20 * 60  # 20 minutes
SUBMIT_GRACE_SECONDS = 20                # Network latency grace
MAX_TECHNICAL_ATTEMPTS_24H = 5
MAX_SWAP_RETESTS = 3


class AssessmentConflictError(Exception):
    """Raised when attempting duplicate submission or conflicting attempt action."""


class AssessmentExpiredError(Exception):
    """Raised when an assessment attempt has exceeded its server-side time limit."""


class AssessmentLimitError(Exception):
    """Raised when a student exceeds retest/attempt limits."""


def _now_dt() -> datetime:
    return datetime.now()


def _fmt_dt(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _parse_dt(val: str) -> datetime:
    return datetime.fromisoformat(val)


def resolve_technical_skill(db, identifier, include_inactive=False):
    """
    Robustly resolves a technical skill from `technical_skills` by:
    - numeric ID
    - URL slug (e.g., 'cpp', 'machine-learning', 'data-analysis')
    - exact or case-insensitive name (handling URL-encoded %2B/%20 and '+' decoded as space)
    """
    if identifier is None:
        return None

    active_clause = "" if include_inactive else " AND is_active = 1"

    # Numeric ID
    if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.strip().isdigit()):
        row = db.execute(
            f"SELECT * FROM technical_skills WHERE id = ?{active_clause}",
            (int(str(identifier).strip()),),
        ).fetchone()
        if row:
            return dict(row)

    raw = urllib.parse.unquote(str(identifier)).strip()
    if not raw:
        return None

    # Handle Vercel/WSGI path quirk where 'C++' may arrive as 'C  '
    candidates = [raw]
    if raw.lower() in ("c  ", "c++", "cpp", "c plus plus"):
        candidates.extend(["C++", "cpp"])
    elif raw.lower() in ("c#", "csharp", "c sharp"):
        candidates.extend(["C#", "csharp"])
    candidates.append(slugify_skill(raw))

    for cand in candidates:
        row = db.execute(
            f"SELECT * FROM technical_skills WHERE (LOWER(name) = LOWER(?) OR LOWER(slug) = LOWER(?)){active_clause} LIMIT 1",
            (cand, cand),
        ).fetchone()
        if row:
            return dict(row)

    return None


def list_active_technical_skills(db, user_id=None):
    """
    Lists active technical skills with active question counts and (optionally)
    the student's verification status, latest score, and 24h attempt count.
    """
    rows = db.execute("""
        SELECT s.*,
               (SELECT COUNT(*) FROM technical_questions q WHERE q.skill_id = s.id AND q.is_active = 1) AS question_count
        FROM technical_skills s
        WHERE s.is_active = 1
        ORDER BY s.id ASC
    """).fetchall()

    verified_map = {}
    attempts_24h_map = {}
    if user_id:
        for r in db.execute(
            "SELECT skill, score, level, correct, total, verification_hash, verification_source, taken_at FROM skill_assessments WHERE user_id = ?",
            (user_id,),
        ).fetchall():
            verified_map[r["skill"].lower()] = dict(r)

        cutoff = _fmt_dt(_now_dt() - timedelta(hours=24))
        for r in db.execute(
            """
            SELECT skill_id, COUNT(*) AS cnt
            FROM assessment_attempts
            WHERE user_id = ? AND status = 'SUBMITTED' AND started_at >= ?
            GROUP BY skill_id
            """,
            (user_id, cutoff),
        ).fetchall():
            attempts_24h_map[r["skill_id"]] = r["cnt"]

    skills = []
    for r in rows:
        d = dict(r)
        ver = verified_map.get(d["name"].lower())
        used_24h = attempts_24h_map.get(d["id"], 0)
        d["verified"] = bool(ver and ver.get("score", 0) >= d.get("passing_score", 60))
        d["verification"] = ver
        d["attempts_last_24h"] = used_24h
        d["max_attempts_24h"] = MAX_TECHNICAL_ATTEMPTS_24H
        d["can_attempt"] = (d["question_count"] > 0) and (used_24h < MAX_TECHNICAL_ATTEMPTS_24H)
        skills.append(d)
    return skills


def start_technical_attempt(db, user_id, skill_identifier, num_questions=10, context="technical", swap_request_id=None):
    """
    Creates a randomized, server-tracked technical MCQ attempt.
    Never exposes correct_answer or explanation.
    """
    skill = resolve_technical_skill(db, skill_identifier, include_inactive=False)
    if not skill:
        raise ValueError(f"Technical skill '{skill_identifier}' was not found or is inactive.")

    skill_id = skill["id"]
    skill_name = skill["name"]

    # Expire any stale IN_PROGRESS attempts for this user
    now = _now_dt()
    now_str = _fmt_dt(now)
    db.execute(
        "UPDATE assessment_attempts SET status = 'EXPIRED' WHERE user_id = ? AND status = 'IN_PROGRESS' AND expires_at < ?",
        (user_id, now_str),
    )

    # Enforce attempt limits / retest rules
    if context == "skill_swap" and swap_request_id:
        swap_cnt = db.execute(
            "SELECT COUNT(*) FROM skill_swap_assessments WHERE swap_request_id = ? AND learner_id = ?",
            (swap_request_id, user_id),
        ).fetchone()[0]
        if swap_cnt >= MAX_SWAP_RETESTS:
            raise AssessmentLimitError(
                f"Maximum Skill Swap retest limit ({MAX_SWAP_RETESTS}) reached for this exchange."
            )
    else:
        cutoff = _fmt_dt(now - timedelta(hours=24))
        recent_cnt = db.execute(
            """
            SELECT COUNT(*) FROM assessment_attempts
            WHERE user_id = ? AND skill_id = ? AND status = 'SUBMITTED' AND started_at >= ?
            """,
            (user_id, skill_id, cutoff),
        ).fetchone()[0]
        if recent_cnt >= MAX_TECHNICAL_ATTEMPTS_24H:
            raise AssessmentLimitError(
                f"Daily attempt limit ({MAX_TECHNICAL_ATTEMPTS_24H} attempts in 24 hours) reached for {skill_name}. Please review and retry later."
            )

    # Fetch active questions for skill
    all_questions = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM technical_questions WHERE skill_id = ? AND is_active = 1",
            (skill_id,),
        ).fetchall()
    ]
    if not all_questions:
        raise ValueError(f"No active assessment questions are available for {skill_name} yet.")

    # Find previously seen question IDs for this student + skill
    seen_rows = db.execute(
        """
        SELECT DISTINCT aq.question_id
        FROM assessment_attempt_questions aq
        JOIN assessment_attempts a ON aq.attempt_id = a.id
        WHERE a.user_id = ? AND a.skill_id = ?
        """,
        (user_id, skill_id),
    ).fetchall()
    seen_ids = {r["question_id"] for r in seen_rows}

    unseen = [q for q in all_questions if q["id"] not in seen_ids]
    seen = [q for q in all_questions if q["id"] in seen_ids]
    random.shuffle(unseen)
    random.shuffle(seen)

    target_count = min(max(1, int(num_questions)), len(all_questions))
    selected = unseen[:target_count]
    reused_count = 0
    pool_exhausted = 0

    if len(selected) < target_count:
        needed = target_count - len(selected)
        selected.extend(seen[:needed])
        reused_count = min(needed, len(seen))
        pool_exhausted = 1

    random.shuffle(selected)

    attempt_uuid = str(uuid.uuid4())
    expires_at = _fmt_dt(now + timedelta(seconds=TECHNICAL_TIME_LIMIT_SECONDS))

    cur = db.execute(
        """
        INSERT INTO assessment_attempts (
            attempt_uuid, user_id, skill_id, skill_name, assessment_context, swap_request_id,
            status, started_at, expires_at, total_questions, question_pool_exhausted, reused_questions_count
        )
        VALUES (?, ?, ?, ?, ?, ?, 'IN_PROGRESS', ?, ?, ?, ?, ?)
        """,
        (
            attempt_uuid, user_id, skill_id, skill_name, context, swap_request_id,
            now_str, expires_at, len(selected), pool_exhausted, reused_count,
        ),
    )
    attempt_id = cur.lastrowid

    formatted_questions = []
    for order_idx, q in enumerate(selected, 1):
        opt_keys = ["A", "B", "C", "D"]
        random.shuffle(opt_keys)
        db.execute(
            """
            INSERT INTO assessment_attempt_questions (attempt_id, question_id, question_order, option_order_json)
            VALUES (?, ?, ?, ?)
            """,
            (attempt_id, q["id"], order_idx, json.dumps(opt_keys)),
        )
        formatted_questions.append(_build_client_question(order_idx, q, opt_keys))

    db.commit()

    pool_notice = None
    if pool_exhausted:
        pool_notice = (
            f"All unseen questions for {skill_name} have been served; "
            f"{reused_count} previously practiced question(s) were included with shuffled options."
        )
    elif len(selected) < num_questions:
        pool_notice = (
            f"This skill currently has {len(selected)} active question(s) in the question bank. "
            "All unique available questions are included without repetition."
        )

    return {
        "attempt_id": attempt_uuid,
        "skill_id": skill_id,
        "skill": skill_name,
        "slug": skill["slug"],
        "passing_score": skill.get("passing_score", 60),
        "total_questions": len(formatted_questions),
        "time_limit_seconds": TECHNICAL_TIME_LIMIT_SECONDS,
        "started_at": now_str,
        "expires_at": expires_at,
        "question_pool_exhausted": bool(pool_exhausted),
        "reused_questions_count": reused_count,
        "pool_notice": pool_notice,
        "questions": formatted_questions,
    }


def _build_client_question(order_idx, q_row, opt_keys):
    """Formats a question for the client WITHOUT correct_answer or explanation."""
    raw_map = {
        "A": q_row["option_a"],
        "B": q_row["option_b"],
        "C": q_row["option_c"],
        "D": q_row["option_d"],
    }
    options = [
        {"key": k, "text": raw_map[k]}
        for k in opt_keys
    ]
    return {
        "order": order_idx,
        "question_id": q_row["id"],
        "text": q_row["question_text"],
        "difficulty": q_row.get("difficulty", "Medium"),
        "topic": q_row.get("topic", "General"),
        "options": options,
    }


def get_attempt_questions(db, attempt_uuid, user_id):
    """Returns questions for an active attempt owned by `user_id` without exposing answers."""
    attempt = db.execute(
        "SELECT * FROM assessment_attempts WHERE attempt_uuid = ?",
        (attempt_uuid,),
    ).fetchone()
    if not attempt:
        raise ValueError("Assessment attempt not found.")
    attempt = dict(attempt)
    if attempt["user_id"] != user_id:
        raise PermissionError("You are not authorized to access this assessment attempt.")
    if attempt["status"] == "SUBMITTED":
        raise AssessmentConflictError("This assessment attempt has already been submitted.")

    now = _now_dt()
    expires_dt = _parse_dt(attempt["expires_at"])
    remaining = int((expires_dt - now).total_seconds())
    if remaining < -SUBMIT_GRACE_SECONDS:
        db.execute("UPDATE assessment_attempts SET status = 'EXPIRED' WHERE id = ?", (attempt["id"],))
        db.commit()
        raise AssessmentExpiredError("This assessment attempt has expired. Please start a new attempt.")

    rows = db.execute(
        """
        SELECT aq.question_order, aq.option_order_json, q.*
        FROM assessment_attempt_questions aq
        JOIN technical_questions q ON aq.question_id = q.id
        WHERE aq.attempt_id = ?
        ORDER BY aq.question_order ASC
        """,
        (attempt["id"],),
    ).fetchall()

    questions = []
    for r in rows:
        rd = dict(r)
        opt_keys = json.loads(rd["option_order_json"])
        questions.append(_build_client_question(rd["question_order"], rd, opt_keys))

    return {
        "attempt_id": attempt["attempt_uuid"],
        "skill_id": attempt["skill_id"],
        "skill": attempt["skill_name"],
        "status": attempt["status"],
        "total_questions": len(questions),
        "remaining_seconds": max(0, remaining),
        "expires_at": attempt["expires_at"],
        "question_pool_exhausted": bool(attempt["question_pool_exhausted"]),
        "reused_questions_count": attempt["reused_questions_count"],
        "questions": questions,
    }


def submit_technical_attempt(db, attempt_uuid, user_id, answers):
    """
    Authoritatively grades a technical MCQ attempt on the server.
    Enforces ownership, prevents duplicate submissions, checks timer, persists results,
    mints verification hash on pass, and updates linked Skill Swap if applicable.
    """
    attempt = db.execute(
        "SELECT * FROM assessment_attempts WHERE attempt_uuid = ?",
        (attempt_uuid,),
    ).fetchone()
    if not attempt:
        raise ValueError("Assessment attempt not found.")
    attempt = dict(attempt)

    if attempt["user_id"] != user_id:
        raise PermissionError("You are not authorized to submit this assessment attempt.")
    if attempt["status"] == "SUBMITTED":
        raise AssessmentConflictError("Duplicate submission rejected: this attempt was already graded.")
    if attempt["status"] == "EXPIRED":
        raise AssessmentExpiredError("This assessment attempt has expired.")

    now = _now_dt()
    expires_dt = _parse_dt(attempt["expires_at"])
    if (now - expires_dt).total_seconds() > SUBMIT_GRACE_SECONDS:
        db.execute("UPDATE assessment_attempts SET status = 'EXPIRED' WHERE id = ?", (attempt["id"],))
        db.commit()
        raise AssessmentExpiredError("Submission rejected: server-side time limit exceeded.")

    if not isinstance(answers, dict):
        raise ValueError("Answers payload must be a JSON object mapping question IDs or numbers to option keys.")

    skill = db.execute("SELECT * FROM technical_skills WHERE id = ?", (attempt["skill_id"],)).fetchone()
    passing_score = skill["passing_score"] if skill else 60

    q_rows = db.execute(
        """
        SELECT aq.id AS aq_id, aq.question_id, aq.question_order, aq.option_order_json,
               q.question_text, q.option_a, q.option_b, q.option_c, q.option_d,
               q.correct_answer, q.explanation, q.topic, q.difficulty
        FROM assessment_attempt_questions aq
        JOIN technical_questions q ON aq.question_id = q.id
        WHERE aq.attempt_id = ?
        ORDER BY aq.question_order ASC
        """,
        (attempt["id"],),
    ).fetchall()

    if not q_rows:
        raise ValueError("No questions recorded for this attempt.")

    correct_count = 0
    feedback = []

    for r in q_rows:
        rd = dict(r)
        opt_keys = json.loads(rd["option_order_json"])
        opt_text_map = {
            "A": rd["option_a"],
            "B": rd["option_b"],
            "C": rd["option_c"],
            "D": rd["option_d"],
        }

        # Look up answer by question_id or question_order
        raw_ans = answers.get(str(rd["question_id"]))
        if raw_ans is None:
            raw_ans = answers.get(rd["question_id"])
        if raw_ans is None:
            raw_ans = answers.get(str(rd["question_order"]))
        if raw_ans is None:
            raw_ans = answers.get(rd["question_order"])

        selected_key = ""
        if raw_ans is not None:
            s_val = str(raw_ans).strip().upper()
            if s_val in ("A", "B", "C", "D"):
                selected_key = s_val
            elif s_val.isdigit() and 0 <= int(s_val) < len(opt_keys):
                selected_key = opt_keys[int(s_val)]

        is_correct = 1 if (selected_key == rd["correct_answer"]) else 0
        if is_correct:
            correct_count += 1

        db.execute(
            "UPDATE assessment_attempt_questions SET selected_option = ?, is_correct = ? WHERE id = ?",
            (selected_key, is_correct, rd["aq_id"]),
        )

        feedback.append({
            "order": rd["question_order"],
            "question_id": rd["question_id"],
            "question": rd["question_text"],
            "topic": rd["topic"],
            "difficulty": rd["difficulty"],
            "selected_key": selected_key,
            "selected_text": opt_text_map.get(selected_key, "Not Answered"),
            "correct_key": rd["correct_answer"],
            "correct_text": opt_text_map[rd["correct_answer"]],
            "is_correct": bool(is_correct),
            "explanation": rd["explanation"],
        })

    total = len(q_rows)
    score = round((correct_count / total) * 100)
    passed = 1 if score >= passing_score else 0
    level = calculate_proficiency_level(score)
    now_str = _fmt_dt(now)

    user_row = db.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone()
    student_name = user_row["name"] if user_row else "Student"

    ver_hash = ""
    ver_id = ""
    if passed:
        token = record_verification(
            db, user_id, student_name, "skill_badge", attempt["skill_name"], score, level
        )
        ver_hash = token["verification_hash"]
        ver_id = token["verification_id"]

        # Only promote to verified technical skill when passing threshold is met
        existing_sa = db.execute(
            "SELECT score, verification_source FROM skill_assessments WHERE user_id = ? AND skill = ?",
            (user_id, attempt["skill_name"]),
        ).fetchone()
        ver_source = (
            existing_sa["verification_source"]
            if (existing_sa and existing_sa["verification_source"] == "mentor_verified")
            else "assessment_verified"
        )
        db.execute(
            """
            INSERT INTO skill_assessments (user_id, skill, score, level, correct, total, verification_hash, verification_source, taken_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, skill) DO UPDATE SET
                score=excluded.score, level=excluded.level, correct=excluded.correct,
                total=excluded.total, verification_hash=excluded.verification_hash,
                verification_source=excluded.verification_source, taken_at=excluded.taken_at
            """,
            (user_id, attempt["skill_name"], score, level, correct_count, total, ver_hash, ver_source, now_str),
        )
        db.execute(
            "UPDATE extracted_skills SET verification_status = ? WHERE user_id = ? AND LOWER(skill) = LOWER(?)",
            (ver_source, user_id, attempt["skill_name"]),
        )
        award_skill_points(db, user_id, "verify_technical_skill", reference_id=attempt["skill_name"])

    db.execute(
        """
        UPDATE assessment_attempts
        SET status = 'SUBMITTED', submitted_at = ?, correct_count = ?, score = ?, passed = ?, level = ?, verification_hash = ?
        WHERE id = ?
        """,
        (now_str, correct_count, score, passed, level, ver_hash, attempt["id"]),
    )

    db.execute(
        """
        INSERT INTO assessment_history (user_id, assessment_type, score, level, correct, total, details_json, taken_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            attempt["skill_name"],
            score,
            level if passed else "Needs Improvement",
            correct_count,
            total,
            json.dumps({"attempt_id": attempt_uuid, "passed": bool(passed), "passing_score": passing_score}),
            now_str,
        ),
    )

    # Link result to Skill Swap workflow if this attempt belongs to a swap
    swap_update = None
    if attempt.get("swap_request_id"):
        swap_id = attempt["swap_request_id"]
        swap_row = db.execute("SELECT * FROM skill_swap_requests WHERE id = ?", (swap_id,)).fetchone()
        if swap_row and swap_row["sender_id"] == user_id:
            prev_status = swap_row["status"]
            assess_status = "PASSED" if passed else "FAILED"
            db.execute(
                """
                INSERT INTO skill_swap_assessments
                (swap_request_id, attempt_id, attempt_uuid, learner_id, skill_name, score, passed, submitted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (swap_id, attempt["id"], attempt_uuid, user_id, attempt["skill_name"], score, passed, now_str),
            )
            db.execute(
                """
                UPDATE skill_swap_requests
                SET status = 'ASSESSMENT_SUBMITTED',
                    assessment_status = ?,
                    latest_attempt_uuid = ?,
                    latest_score = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (assess_status, attempt_uuid, score, now_str, swap_id),
            )
            db.execute(
                """
                INSERT INTO skill_swap_status_history (swap_request_id, from_status, to_status, changed_by, note, created_at)
                VALUES (?, ?, 'ASSESSMENT_SUBMITTED', ?, ?, ?)
                """,
                (
                    swap_id,
                    prev_status,
                    user_id,
                    f"Learner submitted {attempt['skill_name']} assessment: {score}% ({assess_status})",
                    now_str,
                ),
            )
            swap_update = {
                "swap_request_id": swap_id,
                "status": "ASSESSMENT_SUBMITTED",
                "assessment_status": assess_status,
            }

    check_and_unlock_achievements(db, user_id)
    db.commit()

    return {
        "success": True,
        "attempt_id": attempt_uuid,
        "skill": attempt["skill_name"],
        "score": score,
        "passing_score": passing_score,
        "passed": bool(passed),
        "level": level if passed else "Needs Improvement",
        "verification_status": "Assessment-Verified" if passed else "Not Verified (Needs Improvement)",
        "correct": correct_count,
        "total": total,
        "verification_id": ver_id,
        "verification_hash": ver_hash,
        "submitted_at": now_str,
        "feedback": feedback,
        "swap_update": swap_update,
        "message": (
            f"Verified {attempt['skill_name']} at {level} level ({score}%). Verification badge minted!"
            if passed
            else f"Completed {attempt['skill_name']} assessment with {score}%. Minimum {passing_score}% required for verification."
        ),
    }


def get_attempt_result(db, attempt_uuid, user_id, user_role="student"):
    """
    Retrieves stored attempt results for the attempt owner, linked swap mentor, or admin.
    Never leaks answers for an IN_PROGRESS attempt.
    """
    attempt = db.execute(
        "SELECT * FROM assessment_attempts WHERE attempt_uuid = ?",
        (attempt_uuid,),
    ).fetchone()
    if not attempt:
        raise ValueError("Assessment attempt not found.")
    attempt = dict(attempt)

    authorized = (attempt["user_id"] == user_id) or (user_role == "admin")
    if not authorized and attempt.get("swap_request_id"):
        swap = db.execute(
            "SELECT sender_id, receiver_id FROM skill_swap_requests WHERE id = ?",
            (attempt["swap_request_id"],),
        ).fetchone()
        if swap and user_id in (swap["sender_id"], swap["receiver_id"]):
            authorized = True

    if not authorized:
        raise PermissionError("You are not authorized to view this assessment result.")

    if attempt["status"] != "SUBMITTED":
        raise ValueError("Assessment results are only available after submission.")

    q_rows = db.execute(
        """
        SELECT aq.question_order, aq.question_id, aq.selected_option, aq.is_correct,
               q.question_text, q.option_a, q.option_b, q.option_c, q.option_d,
               q.correct_answer, q.explanation, q.topic, q.difficulty
        FROM assessment_attempt_questions aq
        JOIN technical_questions q ON aq.question_id = q.id
        WHERE aq.attempt_id = ?
        ORDER BY aq.question_order ASC
        """,
        (attempt["id"],),
    ).fetchall()

    feedback = []
    for r in q_rows:
        rd = dict(r)
        opt_map = {"A": rd["option_a"], "B": rd["option_b"], "C": rd["option_c"], "D": rd["option_d"]}
        feedback.append({
            "order": rd["question_order"],
            "question_id": rd["question_id"],
            "question": rd["question_text"],
            "topic": rd["topic"],
            "difficulty": rd["difficulty"],
            "selected_key": rd["selected_option"],
            "selected_text": opt_map.get(rd["selected_option"], "Not Answered"),
            "correct_key": rd["correct_answer"],
            "correct_text": opt_map[rd["correct_answer"]],
            "is_correct": bool(rd["is_correct"]),
            "explanation": rd["explanation"],
        })

    return {
        "attempt_id": attempt["attempt_uuid"],
        "skill": attempt["skill_name"],
        "status": attempt["status"],
        "score": attempt["score"],
        "passed": bool(attempt["passed"]),
        "level": attempt["level"],
        "correct": attempt["correct_count"],
        "total": attempt["total_questions"],
        "started_at": attempt["started_at"],
        "submitted_at": attempt["submitted_at"],
        "verification_hash": attempt["verification_hash"],
        "feedback": feedback,
    }


# ==============================================================================
# MODULE 2: OBJECTIVE 10-QUESTION 5-DOMAIN COMPETENCY MCQ ASSESSMENT
# ==============================================================================

def start_competency_attempt(db, user_id):
    """
    Creates a 10-question objective competency MCQ attempt covering all 5 domains
    (exactly 2 questions per domain), prioritizing unseen questions from prior attempts
    and shuffling option order. Correct answers are NEVER sent to the client.
    """
    now = _now_dt()
    now_str = _fmt_dt(now)
    expires_at = _fmt_dt(now + timedelta(seconds=COMPETENCY_TIME_LIMIT_SECONDS))

    # Expire old in-progress competency attempts
    db.execute(
        "UPDATE competency_assessments SET status = 'EXPIRED' WHERE user_id = ? AND status = 'IN_PROGRESS' AND expires_at < ?",
        (user_id, now_str),
    )

    # Collect previously seen competency question IDs
    seen_ids = set()
    for row in db.execute(
        "SELECT questions_json FROM competency_assessments WHERE user_id = ? ORDER BY id DESC LIMIT 10",
        (user_id,),
    ).fetchall():
        try:
            for item in json.loads(row["questions_json"] or "[]"):
                seen_ids.add(item["question_id"])
        except Exception:
            pass

    selected_meta = []
    client_questions = []
    pool_exhausted = False

    for domain in COMPETENCY_DOMAINS:
        domain_qs = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM competency_questions WHERE domain = ? AND is_active = 1",
                (domain,),
            ).fetchall()
        ]
        if len(domain_qs) < 2:
            raise ValueError(f"Insufficient competency questions available for domain: {domain}")

        unseen = [q for q in domain_qs if q["id"] not in seen_ids]
        seen = [q for q in domain_qs if q["id"] in seen_ids]
        random.shuffle(unseen)
        random.shuffle(seen)

        picked = unseen[:2]
        if len(picked) < 2:
            picked.extend(seen[: 2 - len(picked)])
            pool_exhausted = True

        for q in picked:
            opt_keys = ["A", "B", "C", "D"]
            random.shuffle(opt_keys)
            selected_meta.append({
                "question_id": q["id"],
                "domain": domain,
                "option_order": opt_keys,
            })

    # Shuffle overall 10-question order while preserving exact 2-per-domain balance
    random.shuffle(selected_meta)

    # Fetch question rows by ID to assemble client payload
    q_lookup = {
        r["id"]: dict(r)
        for r in db.execute("SELECT * FROM competency_questions WHERE is_active = 1").fetchall()
    }

    for order_idx, meta in enumerate(selected_meta, 1):
        meta["order"] = order_idx
        q = q_lookup[meta["question_id"]]
        raw_map = {
            "A": q["option_a"],
            "B": q["option_b"],
            "C": q["option_c"],
            "D": q["option_d"],
        }
        client_questions.append({
            "order": order_idx,
            "question_id": q["id"],
            "domain": meta["domain"],
            "difficulty": q.get("difficulty", "Medium"),
            "text": q["question_text"],
            "options": [{"key": k, "text": raw_map[k]} for k in meta["option_order"]],
        })

    attempt_uuid = str(uuid.uuid4())
    db.execute(
        """
        INSERT INTO competency_assessments (
            attempt_uuid, user_id, status, started_at, expires_at, total_questions, questions_json
        )
        VALUES (?, ?, 'IN_PROGRESS', ?, ?, 10, ?)
        """,
        (attempt_uuid, user_id, now_str, expires_at, json.dumps(selected_meta)),
    )
    db.commit()

    return {
        "attempt_id": attempt_uuid,
        "total_questions": len(client_questions),
        "domains": COMPETENCY_DOMAINS,
        "time_limit_seconds": COMPETENCY_TIME_LIMIT_SECONDS,
        "started_at": now_str,
        "expires_at": expires_at,
        "pool_exhausted": pool_exhausted,
        "questions": client_questions,
    }


def submit_competency_attempt(db, attempt_uuid, user_id, answers):
    """
    Grades a 10-question 5-domain objective MCQ competency attempt on the backend.
    Persists domain-wise scores in `competency_domain_scores` and summary in `assessments`.
    """
    attempt = db.execute(
        "SELECT * FROM competency_assessments WHERE attempt_uuid = ?",
        (attempt_uuid,),
    ).fetchone()
    if not attempt:
        raise ValueError("Competency assessment attempt not found.")
    attempt = dict(attempt)

    if attempt["user_id"] != user_id:
        raise PermissionError("You are not authorized to submit this competency assessment.")
    if attempt["status"] == "SUBMITTED":
        raise AssessmentConflictError("This competency assessment attempt has already been submitted.")
    if attempt["status"] == "EXPIRED":
        raise AssessmentExpiredError("This competency assessment attempt has expired.")

    now = _now_dt()
    if (now - _parse_dt(attempt["expires_at"])).total_seconds() > SUBMIT_GRACE_SECONDS:
        db.execute("UPDATE competency_assessments SET status = 'EXPIRED' WHERE id = ?", (attempt["id"],))
        db.commit()
        raise AssessmentExpiredError("Competency assessment time limit exceeded.")

    if not isinstance(answers, dict):
        raise ValueError("Answers payload must be a JSON object.")

    questions_meta = json.loads(attempt["questions_json"] or "[]")
    if len(questions_meta) != 10:
        raise ValueError("Corrupted competency attempt state.")

    q_lookup = {
        r["id"]: dict(r)
        for r in db.execute("SELECT * FROM competency_questions").fetchall()
    }

    domain_stats = {d: {"correct": 0, "total": 0} for d in COMPETENCY_DOMAINS}
    total_correct = 0
    feedback = []
    recorded_responses = {}

    for meta in questions_meta:
        qid = meta["question_id"]
        order_idx = meta["order"]
        domain = meta["domain"]
        opt_keys = meta["option_order"]
        q = q_lookup[qid]
        opt_map = {"A": q["option_a"], "B": q["option_b"], "C": q["option_c"], "D": q["option_d"]}

        raw_ans = answers.get(str(qid))
        if raw_ans is None:
            raw_ans = answers.get(qid)
        if raw_ans is None:
            raw_ans = answers.get(str(order_idx))
        if raw_ans is None:
            raw_ans = answers.get(order_idx)

        selected_key = ""
        if raw_ans is not None:
            sv = str(raw_ans).strip().upper()
            if sv in ("A", "B", "C", "D"):
                selected_key = sv
            elif sv.isdigit() and 0 <= int(sv) < len(opt_keys):
                selected_key = opt_keys[int(sv)]

        is_correct = (selected_key == q["correct_answer"])
        domain_stats[domain]["total"] += 1
        if is_correct:
            domain_stats[domain]["correct"] += 1
            total_correct += 1

        recorded_responses[str(qid)] = {"selected": selected_key, "is_correct": is_correct}
        feedback.append({
            "order": order_idx,
            "question_id": qid,
            "domain": domain,
            "question": q["question_text"],
            "selected_key": selected_key,
            "selected_text": opt_map.get(selected_key, "Not Answered"),
            "correct_key": q["correct_answer"],
            "correct_text": opt_map[q["correct_answer"]],
            "is_correct": is_correct,
            "explanation": q["explanation"],
        })

    overall_score = round((total_correct / 10) * 100)
    cat_scores = {}
    for d, st in domain_stats.items():
        cat_scores[d] = round((st["correct"] / max(st["total"], 1)) * 100)

    sorted_domains = sorted(cat_scores.items(), key=lambda x: x[1], reverse=True)
    strengths = [d for d, sc in sorted_domains if sc >= 50]
    weaknesses = [d for d, sc in sorted_domains if sc < 50]

    rec_map = {
        "Technical Skills": "Strengthen core coding, SQL indexing, and defensive API design through technical verification tests.",
        "Problem Solving": "Practice structured root-cause debugging, edge-case modeling, and state-machine reasoning.",
        "Communication": "Focus on clear technical explanations, constructive code review feedback, and reproducible documentation.",
        "Domain Knowledge": "Review application security fundamentals (hashing, CSRF, server-side authority) and relational integrity.",
        "Learning Ability": "Adopt official documentation reading, incremental prototyping, and objective self-verification habits.",
    }
    recommendations = [rec_map[w] for w in weaknesses if w in rec_map]
    if not recommendations:
        recommendations.append("Strong across all 5 competency domains! Advance to technical skill verifications and capstone projects.")

    now_str = _fmt_dt(now)

    # 1. Update competency_assessments
    db.execute(
        """
        UPDATE competency_assessments
        SET status = 'SUBMITTED', submitted_at = ?, overall_score = ?, correct_count = ?, responses_json = ?
        WHERE id = ?
        """,
        (now_str, overall_score, total_correct, json.dumps(recorded_responses), attempt["id"]),
    )

    # 2. Insert domain scores
    for d, st in domain_stats.items():
        db.execute(
            """
            INSERT INTO competency_domain_scores (assessment_id, user_id, domain, correct_count, total_questions, score)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(assessment_id, domain) DO UPDATE SET
                correct_count=excluded.correct_count, total_questions=excluded.total_questions, score=excluded.score
            """,
            (attempt["id"], user_id, d, st["correct"], st["total"], cat_scores[d]),
        )

    # 3. Sync to `assessments` table (single source of truth for dashboard, career matching, and report)
    db.execute(
        """
        INSERT INTO assessments (
            user_id, overall, technical, problem_solving, communication,
            domain_knowledge, learning_ability, correct, total, taken_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 10, ?)
        """,
        (
            user_id,
            overall_score,
            cat_scores["Technical Skills"],
            cat_scores["Problem Solving"],
            cat_scores["Communication"],
            cat_scores["Domain Knowledge"],
            cat_scores["Learning Ability"],
            total_correct,
            now_str,
        ),
    )

    # 4. Log in assessment_history
    db.execute(
        """
        INSERT INTO assessment_history (user_id, assessment_type, score, level, correct, total, details_json, taken_at)
        VALUES (?, 'overall_competency_mcq', ?, ?, ?, 10, ?, ?)
        """,
        (
            user_id,
            overall_score,
            calculate_proficiency_level(overall_score),
            total_correct,
            json.dumps({"attempt_id": attempt_uuid, "categories": cat_scores, "strengths": strengths, "weaknesses": weaknesses}),
            now_str,
        ),
    )

    award_skill_points(db, user_id, "complete_assessment", reference_id="overall_assessment")
    check_and_unlock_achievements(db, user_id)
    db.commit()

    return {
        "success": True,
        "attempt_id": attempt_uuid,
        "overall": overall_score,
        "correct": total_correct,
        "total": 10,
        "level": calculate_proficiency_level(overall_score),
        "categories": cat_scores,
        "domain_details": {
            d: {"correct": st["correct"], "total": st["total"], "score": cat_scores[d]}
            for d, st in domain_stats.items()
        },
        "strengths": strengths,
        "weaknesses": weaknesses,
        "recommendations": recommendations,
        "feedback": feedback,
        "submitted_at": now_str,
        "message": f"5-Domain Competency MCQ Assessment completed! Overall score: {overall_score}% ({total_correct}/10).",
    }
