from flask import Blueprint, render_template, request, redirect, url_for, session, jsonify
from datetime import datetime
import json
from app.db import get_db
from app.services.nlp_parser import parse_and_extract_skills, validate_and_extract_text_from_file
from app.services.assessment_engine import grade_technical_assessment, grade_overall_assessment
from app.services.assessment_service import (
    resolve_technical_skill,
    list_active_technical_skills,
    start_technical_attempt,
    get_attempt_questions,
    submit_technical_attempt,
    get_attempt_result,
    start_competency_attempt,
    submit_competency_attempt,
    COMPETENCY_DOMAINS,
    AssessmentConflictError,
    AssessmentExpiredError,
    AssessmentLimitError,
)
from app.services.crypto_verification import record_verification
from app.services.gamification import award_skill_points, check_and_unlock_achievements
from app.services.security import check_rate_limit

assessment_bp = Blueprint("assessment", __name__)


def _classify_skill_status(skill_name, extracted_row, verified_map):
    """
    Returns clear, consistent classification metadata for a skill:
    - Mentor-Verified
    - Assessment-Verified
    - Resume-Extracted (Unverified)
    - Self-Reported (Unverified)
    """
    v = verified_map.get(skill_name.lower())
    if v and v.get("score", 0) >= 60:
        if v.get("verification_source") == "mentor_verified":
            return "mentor_verified", "Mentor-Verified", "success"
        return "assessment_verified", "Assessment-Verified", "success"
    if extracted_row:
        if extracted_row.get("source") == "file_upload":
            return "resume_extracted", "Resume-Extracted (Unverified)", "info"
        return "self_reported", "Self-Reported (Unverified)", "warning"
    return "unverified", "Unverified", "secondary"


@assessment_bp.route("/assessment")
def assessment_view():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login"))

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    # Latest objective competency assessment
    latest_row = db.execute("SELECT * FROM assessments WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
    latest = dict(latest_row) if latest_row else None

    latest_comp_row = db.execute(
        "SELECT * FROM competency_assessments WHERE user_id = ? AND status = 'SUBMITTED' ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    latest_competency = dict(latest_comp_row) if latest_comp_row else None

    # Verified technical skills
    ver_rows = db.execute("""
        SELECT skill, score, level, correct, total, verification_hash, verification_source, taken_at
        FROM skill_assessments
        WHERE user_id = ?
        ORDER BY score DESC
    """, (user_id,)).fetchall()
    verified_skills = [dict(r) for r in ver_rows]
    verified_map = {v["skill"]: v for v in verified_skills}
    verified_lower_map = {v["skill"].lower(): v for v in verified_skills}

    # Extracted / self-reported skills grouped by category with explicit verification labels
    ext_rows = db.execute("""
        SELECT skill, category, source, verification_status
        FROM extracted_skills
        WHERE user_id = ?
        ORDER BY category, skill
    """, (user_id,)).fetchall()
    extracted_skills = [r["skill"] for r in ext_rows]

    categorized_extracted = {}
    for r in ext_rows:
        rd = dict(r)
        cat = rd["category"] or "General"
        code, label, badge = _classify_skill_status(rd["skill"], rd, verified_lower_map)
        categorized_extracted.setdefault(cat, []).append({
            "skill": rd["skill"],
            "source": rd["source"],
            "status_code": code,
            "status_label": label,
            "badge": badge,
        })

    # Dynamic active technical skills from DB
    dynamic_skills = list_active_technical_skills(db, user_id=user_id)

    # Assessment retake history
    hist_rows = db.execute("""
        SELECT assessment_type, score, level, correct, total, taken_at
        FROM assessment_history
        WHERE user_id = ?
        ORDER BY id DESC LIMIT 15
    """, (user_id,)).fetchall()
    history = [dict(r) for r in hist_rows]

    return render_template(
        "assessment.html",
        page="assessment",
        user=user,
        latest=latest,
        latest_competency=latest_competency,
        extracted_skills=extracted_skills,
        categorized_extracted=categorized_extracted,
        verified_skills=verified_skills,
        verified_map=verified_map,
        history=history,
        technical_skills=dynamic_skills,
        competency_domains=COMPETENCY_DOMAINS,
    )


# ==============================================================================
# RESUME FILE UPLOAD & SELF-REPORTED TEXT EXTRACTION
# ==============================================================================

def _get_extra_db_skills(db):
    try:
        rows = db.execute("SELECT name, category FROM technical_skills WHERE is_active = 1").fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


@assessment_bp.route("/api/upload-resume", methods=["POST"])
def upload_resume():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    allowed, retry_after = check_rate_limit("resume_upload", max_requests=15, window_seconds=300, scope_id=user_id)
    if not allowed:
        return jsonify({"error": f"Too many upload requests. Please retry in {retry_after} seconds."}), 429

    if "resume_file" not in request.files:
        return jsonify({"error": "No file uploaded."}), 400

    file = request.files["resume_file"]
    try:
        text = validate_and_extract_text_from_file(file)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    try:
        db = get_db()
        result = parse_and_extract_skills(text, extra_skills=_get_extra_db_skills(db))
        now_str = datetime.now().isoformat(timespec="seconds")

        # Lookup existing verified skills so we never downgrade a verified status
        ver_set = {
            r["skill"].lower(): (r["verification_source"] or "assessment_verified")
            for r in db.execute("SELECT skill, verification_source FROM skill_assessments WHERE user_id = ? AND score >= 60", (user_id,)).fetchall()
        }

        for skill in result["skills"]:
            cat = result["skill_categories"].get(skill, "General")
            ver_status = ver_set.get(skill.lower(), "resume_extracted")
            db.execute("""
                INSERT INTO extracted_skills (user_id, skill, category, source, verification_status, created_at)
                VALUES (?, ?, ?, 'file_upload', ?, ?)
                ON CONFLICT(user_id, skill) DO UPDATE SET
                    category=excluded.category,
                    source='file_upload',
                    verification_status=CASE
                        WHEN extracted_skills.verification_status IN ('assessment_verified', 'mentor_verified')
                        THEN extracted_skills.verification_status
                        ELSE excluded.verification_status
                    END
            """, (user_id, skill, cat, ver_status, now_str))

        db.commit()
        if result["count"] > 0:
            award_skill_points(db, user_id, "upload_resume", reference_id="resume_analysis")
        check_and_unlock_achievements(db, user_id)

        return jsonify({
            "success": True,
            "skills": result["skills"],
            "categorized": result["categorized"],
            "count": result["count"],
            "classification": "Resume-Extracted (Unverified)",
            "message": f"Extracted {result['count']} resume-claimed skill(s) from {file.filename}. Pass technical MCQ assessments to verify them."
        })
    except Exception:
        return jsonify({"error": "An internal error occurred while analyzing your resume."}), 500


@assessment_bp.route("/api/extract-text-skills", methods=["POST"])
def extract_text_skills():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    text = request.form.get("text", "") or (request.get_json(silent=True) or {}).get("text", "")
    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "Please paste or enter your resume or skills text."}), 400
    if len(text) > 50000:
        return jsonify({"error": "Pasted text exceeds the 50,000-character limit."}), 400

    db = get_db()
    result = parse_and_extract_skills(text, extra_skills=_get_extra_db_skills(db))
    now_str = datetime.now().isoformat(timespec="seconds")

    ver_set = {
        r["skill"].lower(): (r["verification_source"] or "assessment_verified")
        for r in db.execute("SELECT skill, verification_source FROM skill_assessments WHERE user_id = ? AND score >= 60", (user_id,)).fetchall()
    }

    for skill in result["skills"]:
        cat = result["skill_categories"].get(skill, "General")
        ver_status = ver_set.get(skill.lower(), "self_reported")
        # Never downgrade a resume_extracted or verified skill to self_reported
        db.execute("""
            INSERT INTO extracted_skills (user_id, skill, category, source, verification_status, created_at)
            VALUES (?, ?, ?, 'text', ?, ?)
            ON CONFLICT(user_id, skill) DO UPDATE SET
                category=excluded.category,
                source=CASE
                    WHEN extracted_skills.source = 'file_upload' THEN 'file_upload'
                    ELSE 'text'
                END,
                verification_status=CASE
                    WHEN extracted_skills.verification_status IN ('assessment_verified', 'mentor_verified', 'resume_extracted')
                    THEN extracted_skills.verification_status
                    ELSE 'self_reported'
                END
        """, (user_id, skill, cat, ver_status, now_str))

    db.commit()
    if result["count"] > 0:
        award_skill_points(db, user_id, "upload_resume", reference_id="resume_analysis")
    check_and_unlock_achievements(db, user_id)

    return jsonify({
        "success": True,
        "skills": result["skills"],
        "categorized": result["categorized"],
        "count": result["count"],
        "classification": "Self-Reported (Unverified)",
        "message": f"Recorded {result['count']} self-reported skill(s) (Unverified). Complete technical MCQ tests to verify proficiency."
    })


# ==============================================================================
# MODULE 1: NEW RESTFUL RANDOMIZED TECHNICAL ASSESSMENT APIs
# ==============================================================================

@assessment_bp.route("/api/skills", methods=["GET"])
def api_list_skills():
    db = get_db()
    skills = list_active_technical_skills(db, user_id=session.get("user_id"))
    return jsonify({
        "success": True,
        "count": len(skills),
        "skills": [
            {
                "id": s["id"],
                "name": s["name"],
                "slug": s["slug"],
                "category": s["category"],
                "description": s["description"],
                "passing_score": s["passing_score"],
                "question_count": s["question_count"],
                "is_active": bool(s["is_active"]),
            }
            for s in skills
        ],
    })


@assessment_bp.route("/api/assessments/skills", methods=["GET"])
def api_assessment_skills():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401
    db = get_db()
    skills = list_active_technical_skills(db, user_id=user_id)
    return jsonify({"success": True, "skills": skills})


@assessment_bp.route("/api/assessments/start", methods=["POST"])
def api_start_technical_assessment():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    allowed, retry_after = check_rate_limit("assessment_start", max_requests=25, window_seconds=300, scope_id=user_id)
    if not allowed:
        return jsonify({"error": f"Rate limit exceeded. Please retry in {retry_after} seconds."}), 429

    data = request.get_json(silent=True) or {}
    if "skill_id" in data and data["skill_id"] is not None and str(data["skill_id"]).strip() != "":
        skill_identifier = data["skill_id"]
    else:
        skill_identifier = data.get("skill") or data.get("slug")
    if skill_identifier is None or str(skill_identifier).strip() == "":
        return jsonify({"error": "A valid skill_id or skill name is required."}), 400

    num_questions = data.get("num_questions", 10)
    try:
        num_questions = max(1, min(20, int(num_questions)))
    except (TypeError, ValueError):
        num_questions = 10

    swap_request_id = data.get("swap_request_id")
    context = "technical"
    db = get_db()

    if swap_request_id is not None:
        try:
            swap_request_id = int(swap_request_id)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid swap_request_id."}), 400

        swap = db.execute("SELECT * FROM skill_swap_requests WHERE id = ?", (swap_request_id,)).fetchone()
        if not swap:
            return jsonify({"error": "Skill Swap request not found."}), 404
        if swap["sender_id"] != user_id:
            return jsonify({"error": "Only the learner of this Skill Swap can take its verification assessment."}), 403
        if swap["status"] not in ("ASSESSMENT_PENDING", "ASSESSMENT_SUBMITTED"):
            return jsonify({"error": "Teaching session must be confirmed and assessment unlocked before starting."}), 400
        if swap["status"] == "ASSESSMENT_SUBMITTED" and swap["assessment_status"] == "PASSED":
            return jsonify({"error": "You have already passed the assessment for this Skill Swap."}), 409
        context = "skill_swap"
        # Force skill to match swap's requested learn_skill
        skill_identifier = swap["learn_skill"]

    try:
        payload = start_technical_attempt(
            db,
            user_id=user_id,
            skill_identifier=skill_identifier,
            num_questions=num_questions,
            context=context,
            swap_request_id=swap_request_id,
        )
        return jsonify({"success": True, **payload}), 201
    except AssessmentLimitError as e:
        return jsonify({"error": str(e)}), 429
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@assessment_bp.route("/api/assessments/attempt/<attempt_id>/questions", methods=["GET"])
def api_get_attempt_questions(attempt_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401
    db = get_db()
    try:
        payload = get_attempt_questions(db, attempt_id, user_id)
        return jsonify({"success": True, **payload})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except AssessmentConflictError as e:
        return jsonify({"error": str(e)}), 409
    except AssessmentExpiredError as e:
        return jsonify({"error": str(e)}), 410
    except ValueError as e:
        return jsonify({"error": str(e)}), 404


@assessment_bp.route("/api/assessments/attempt/<attempt_id>/submit", methods=["POST"])
def api_submit_attempt(attempt_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    answers = data.get("answers", {})
    db = get_db()
    try:
        result = submit_technical_attempt(db, attempt_id, user_id, answers)
        return jsonify(result)
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except AssessmentConflictError as e:
        return jsonify({"error": str(e)}), 409
    except AssessmentExpiredError as e:
        return jsonify({"error": str(e)}), 410
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@assessment_bp.route("/api/assessments/attempt/<attempt_id>/result", methods=["GET"])
def api_get_attempt_result(attempt_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401
    db = get_db()
    user_role = session.get("user_role", "student")
    try:
        result = get_attempt_result(db, attempt_id, user_id, user_role=user_role)
        return jsonify({"success": True, **result})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 404


# ==============================================================================
# MODULE 2: OBJECTIVE 10-QUESTION 5-DOMAIN COMPETENCY MCQ APIs
# ==============================================================================

@assessment_bp.route("/api/competency/start", methods=["POST"])
def api_start_competency():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    allowed, retry_after = check_rate_limit("competency_start", max_requests=20, window_seconds=300, scope_id=user_id)
    if not allowed:
        return jsonify({"error": f"Rate limit exceeded. Please retry in {retry_after} seconds."}), 429

    db = get_db()
    try:
        payload = start_competency_attempt(db, user_id)
        return jsonify({"success": True, **payload}), 201
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@assessment_bp.route("/api/competency/<attempt_id>/submit", methods=["POST"])
def api_submit_competency(attempt_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    answers = data.get("answers", {})
    db = get_db()
    try:
        result = submit_competency_attempt(db, attempt_id, user_id, answers)
        return jsonify(result)
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except AssessmentConflictError as e:
        return jsonify({"error": str(e)}), 409
    except AssessmentExpiredError as e:
        return jsonify({"error": str(e)}), 410
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@assessment_bp.route("/api/competency/latest", methods=["GET"])
def api_latest_competency():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    db = get_db()
    row = db.execute(
        "SELECT * FROM competency_assessments WHERE user_id = ? AND status = 'SUBMITTED' ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    if not row:
        return jsonify({"assessed": False, "overall": None, "domains": {}})

    rd = dict(row)
    domain_rows = db.execute(
        "SELECT domain, correct_count, total_questions, score FROM competency_domain_scores WHERE assessment_id = ?",
        (rd["id"],),
    ).fetchall()
    return jsonify({
        "assessed": True,
        "attempt_id": rd["attempt_uuid"],
        "overall": rd["overall_score"],
        "correct": rd["correct_count"],
        "total": rd["total_questions"],
        "submitted_at": rd["submitted_at"],
        "domains": {r["domain"]: dict(r) for r in domain_rows},
    })


# ==============================================================================
# BACKWARD-COMPATIBLE TECHNICAL & LEGACY ROUTES (FIXED FOR C++, ML, DA, HTML, C)
# ==============================================================================

@assessment_bp.route("/api/technical-questions/<path:skill>")
def get_technical_questions(skill):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    db = get_db()
    resolved = resolve_technical_skill(db, skill)
    if not resolved:
        return jsonify({"error": f"No assessment questions available for {skill}."}), 404

    q_rows = db.execute(
        "SELECT id, question_text, option_a, option_b, option_c, option_d, difficulty, topic FROM technical_questions WHERE skill_id = ? AND is_active = 1 ORDER BY id ASC LIMIT 10",
        (resolved["id"],),
    ).fetchall()
    if not q_rows:
        return jsonify({"error": f"No assessment questions available for {resolved['name']}."}), 404

    questions = []
    for idx, q in enumerate(q_rows, 1):
        questions.append({
            "id": idx,
            "question_id": q["id"],
            "text": q["question_text"],
            "options": [q["option_a"], q["option_b"], q["option_c"], q["option_d"]],
            "difficulty": q["difficulty"],
            "topic": q["topic"],
        })

    return jsonify({
        "skill": resolved["name"],
        "skill_id": resolved["id"],
        "slug": resolved["slug"],
        "questions": questions,
        "total": len(questions),
    })


@assessment_bp.route("/api/submit-technical/<path:skill>", methods=["POST"])
def submit_technical_test(skill):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    answers = data.get("answers", {})
    db = get_db()

    resolved = resolve_technical_skill(db, skill)
    if not resolved:
        return jsonify({"error": f"No technical assessment available for skill: {skill}"}), 400

    try:
        graded = grade_technical_assessment(resolved["name"], answers)
    except ValueError:
        # Grade against DB questions for newly added dynamic skills
        q_rows = db.execute(
            "SELECT * FROM technical_questions WHERE skill_id = ? AND is_active = 1 ORDER BY id ASC LIMIT 10",
            (resolved["id"],),
        ).fetchall()
        if not q_rows:
            return jsonify({"error": f"No questions found for {resolved['name']}"}), 400
        letter_to_idx = {"A": 0, "B": 1, "C": 2, "D": 3}
        correct_cnt = 0
        feedback = []
        for idx, q in enumerate(q_rows, 1):
            raw = answers.get(str(idx))
            try:
                sel = int(raw)
            except (TypeError, ValueError):
                sel = -1
            ans_idx = letter_to_idx.get(q["correct_answer"], 0)
            ok = sel == ans_idx
            if ok:
                correct_cnt += 1
            feedback.append({
                "id": idx,
                "question": q["question_text"],
                "options": [q["option_a"], q["option_b"], q["option_c"], q["option_d"]],
                "selected": sel,
                "correct_answer": ans_idx,
                "is_correct": ok,
            })
        score = round((correct_cnt / len(q_rows)) * 100)
        from app.services.assessment_engine import calculate_proficiency_level
        graded = {
            "skill": resolved["name"],
            "score": score,
            "level": calculate_proficiency_level(score),
            "correct": correct_cnt,
            "total": len(q_rows),
            "feedback": feedback,
        }

    user = db.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone()
    student_name = user["name"] if user else "Student"
    now_str = datetime.now().isoformat(timespec="seconds")

    token = record_verification(
        db, user_id, student_name, "skill_badge", graded["skill"], graded["score"], graded["level"]
    )
    ver_hash = token["verification_hash"]

    db.execute("""
        INSERT INTO skill_assessments (user_id, skill, score, level, correct, total, verification_hash, verification_source, taken_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'assessment_verified', ?)
        ON CONFLICT(user_id, skill) DO UPDATE SET
            score=excluded.score, level=excluded.level, correct=excluded.correct,
            total=excluded.total, verification_hash=excluded.verification_hash,
            verification_source='assessment_verified', taken_at=excluded.taken_at
    """, (user_id, graded["skill"], graded["score"], graded["level"], graded["correct"], graded["total"], ver_hash, now_str))

    db.execute("""
        INSERT INTO assessment_history (user_id, assessment_type, score, level, correct, total, details_json, taken_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (user_id, graded["skill"], graded["score"], graded["level"], graded["correct"], graded["total"], json.dumps({"feedback": graded["feedback"]}), now_str))

    if graded["score"] >= 40:
        award_skill_points(db, user_id, "verify_technical_skill", reference_id=graded["skill"])
    check_and_unlock_achievements(db, user_id)
    db.commit()

    return jsonify({
        "success": True,
        "skill": graded["skill"],
        "score": graded["score"],
        "level": graded["level"],
        "correct": graded["correct"],
        "total": graded["total"],
        "verification_id": token["verification_id"],
        "verification_hash": ver_hash,
        "feedback": graded["feedback"],
        "message": f"Verified {graded['skill']} at {graded['level']} level ({graded['score']}%). Verification badge minted!"
    })


@assessment_bp.route("/api/submit-overall", methods=["POST"])
def submit_overall_test():
    """
    Supports both the new objective MCQ attempt submission (when `attempt_id` is passed)
    and legacy compatibility payloads.
    """
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    if data.get("attempt_id"):
        db = get_db()
        try:
            return jsonify(submit_competency_attempt(db, data["attempt_id"], user_id, data.get("answers", {})))
        except PermissionError as e:
            return jsonify({"error": str(e)}), 403
        except AssessmentConflictError as e:
            return jsonify({"error": str(e)}), 409
        except AssessmentExpiredError as e:
            return jsonify({"error": str(e)}), 410
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    answers = data.get("answers", {})
    try:
        result = grade_overall_assessment(answers)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    db = get_db()
    now_str = datetime.now().isoformat(timespec="seconds")
    cats = result["categories"]

    db.execute("""
        INSERT INTO assessments (
            user_id, overall, technical, problem_solving, communication,
            domain_knowledge, learning_ability, correct, total, taken_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        user_id, result["overall"], cats["Technical Skills"], cats["Problem Solving"],
        cats["Communication"], cats["Domain Knowledge"], cats["Learning Ability"],
        result["correct"], result["total"], now_str
    ))

    db.execute("""
        INSERT INTO assessment_history (user_id, assessment_type, score, level, correct, total, details_json, taken_at)
        VALUES (?, 'overall_competency', ?, '', ?, ?, ?, ?)
    """, (user_id, result["overall"], result["correct"], result["total"], json.dumps(result), now_str))

    award_skill_points(db, user_id, "complete_assessment", reference_id="overall_assessment")
    check_and_unlock_achievements(db, user_id)
    db.commit()

    return jsonify({
        "success": True,
        "overall": result["overall"],
        "categories": result["categories"],
        "strengths": result["strengths"],
        "weaknesses": result["weaknesses"],
        "recommendations": result["recommendations"],
        "message": "Comprehensive 5-domain skill assessment saved successfully!"
    })


@assessment_bp.route("/api/reset-skills", methods=["POST"])
def reset_skills():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    db = get_db()
    db.execute("DELETE FROM extracted_skills WHERE user_id = ?", (user_id,))
    db.commit()
    return jsonify({"success": True, "message": "Saved resume skills cleared."})
