from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, session, request, jsonify
from app.db import get_db
from app.services.analytics import get_admin_dashboard_metrics
from app.services.security import slugify_skill

admin_bp = Blueprint("admin", __name__)


def _require_admin_api():
    """Validates authenticated admin role for JSON endpoints."""
    user_id = session.get("user_id")
    if not user_id:
        return None, (jsonify({"error": "Unauthorized"}), 401)
    db = get_db()
    user = db.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user or user["role"] != "admin":
        return None, (jsonify({"error": "Administrator privileges required."}), 403)
    return db, None


@admin_bp.route("/admin")
def admin_view():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login"))

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user or user["role"] != "admin":
        return render_template("403.html", user=user), 403

    metrics = get_admin_dashboard_metrics(db)
    skills = [
        dict(r)
        for r in db.execute("""
            SELECT s.*,
                   (SELECT COUNT(*) FROM technical_questions q WHERE q.skill_id = s.id) AS total_questions,
                   (SELECT COUNT(*) FROM technical_questions q WHERE q.skill_id = s.id AND q.is_active = 1) AS active_questions
            FROM technical_skills s
            ORDER BY s.is_active DESC, s.name ASC
        """).fetchall()
    ]

    return render_template(
        "admin.html",
        page="admin",
        user=user,
        metrics=metrics,
        technical_skills=skills,
    )


# ==============================================================================
# ADMIN DYNAMIC TECHNICAL SKILL MANAGEMENT APIs
# ==============================================================================

@admin_bp.route("/api/admin/skills", methods=["GET"])
def api_admin_list_skills():
    db, err = _require_admin_api()
    if err:
        return err

    rows = db.execute("""
        SELECT s.*,
               (SELECT COUNT(*) FROM technical_questions q WHERE q.skill_id = s.id) AS total_questions,
               (SELECT COUNT(*) FROM technical_questions q WHERE q.skill_id = s.id AND q.is_active = 1) AS active_questions
        FROM technical_skills s
        ORDER BY s.is_active DESC, s.name ASC
    """).fetchall()
    return jsonify({"success": True, "skills": [dict(r) for r in rows]})


@admin_bp.route("/api/admin/skills", methods=["POST"])
def api_admin_create_skill():
    db, err = _require_admin_api()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    category = (data.get("category") or "Programming").strip()[:60]
    description = (data.get("description") or "").strip()[:400]
    is_active = 1 if data.get("is_active", True) else 0

    try:
        passing_score = int(data.get("passing_score", 60))
        if passing_score < 10 or passing_score > 100:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"error": "Passing score must be an integer between 10 and 100."}), 400

    if not name or len(name) > 80:
        return jsonify({"error": "Skill name is required (max 80 characters)."}), 400

    slug = slugify_skill(name)
    existing = db.execute(
        "SELECT id FROM technical_skills WHERE LOWER(name) = LOWER(?) OR LOWER(slug) = LOWER(?)",
        (name, slug),
    ).fetchone()
    if existing:
        return jsonify({"error": f"A technical skill named '{name}' already exists."}), 409

    now_str = datetime.now().isoformat(timespec="seconds")
    cur = db.execute("""
        INSERT INTO technical_skills (name, slug, category, description, passing_score, is_active, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (name, slug, category, description, passing_score, is_active, now_str, now_str))
    db.commit()
    skill_id = cur.lastrowid

    created = dict(db.execute("SELECT * FROM technical_skills WHERE id = ?", (skill_id,)).fetchone())
    created["total_questions"] = 0
    created["active_questions"] = 0
    return jsonify({"success": True, "skill": created, "message": f"Technical skill '{name}' created successfully."}), 201


@admin_bp.route("/api/admin/skills/<int:skill_id>", methods=["PUT"])
def api_admin_update_skill(skill_id):
    db, err = _require_admin_api()
    if err:
        return err

    existing = db.execute("SELECT * FROM technical_skills WHERE id = ?", (skill_id,)).fetchone()
    if not existing:
        return jsonify({"error": "Skill not found."}), 404

    data = request.get_json(silent=True) or {}
    name = (data.get("name") or existing["name"]).strip()
    category = (data.get("category") or existing["category"]).strip()[:60]
    description = (data.get("description") if data.get("description") is not None else existing["description"]).strip()[:400]
    is_active = 1 if data.get("is_active", bool(existing["is_active"])) else 0

    try:
        passing_score = int(data.get("passing_score", existing["passing_score"]))
        if passing_score < 10 or passing_score > 100:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"error": "Passing score must be between 10 and 100."}), 400

    if not name or len(name) > 80:
        return jsonify({"error": "Skill name is required (max 80 characters)."}), 400

    slug = slugify_skill(name)
    dup = db.execute(
        "SELECT id FROM technical_skills WHERE (LOWER(name) = LOWER(?) OR LOWER(slug) = LOWER(?)) AND id != ?",
        (name, slug, skill_id),
    ).fetchone()
    if dup:
        return jsonify({"error": f"Another skill already uses the name '{name}'."}), 409

    now_str = datetime.now().isoformat(timespec="seconds")
    db.execute("""
        UPDATE technical_skills
        SET name = ?, slug = ?, category = ?, description = ?, passing_score = ?, is_active = ?, updated_at = ?
        WHERE id = ?
    """, (name, slug, category, description, passing_score, is_active, now_str, skill_id))
    db.commit()

    updated = dict(db.execute("SELECT * FROM technical_skills WHERE id = ?", (skill_id,)).fetchone())
    return jsonify({"success": True, "skill": updated, "message": f"Skill '{name}' updated."})


@admin_bp.route("/api/admin/skills/<int:skill_id>/toggle", methods=["POST"])
def api_admin_toggle_skill(skill_id):
    db, err = _require_admin_api()
    if err:
        return err

    row = db.execute("SELECT id, name, is_active FROM technical_skills WHERE id = ?", (skill_id,)).fetchone()
    if not row:
        return jsonify({"error": "Skill not found."}), 404

    new_state = 0 if row["is_active"] else 1
    now_str = datetime.now().isoformat(timespec="seconds")
    db.execute("UPDATE technical_skills SET is_active = ?, updated_at = ? WHERE id = ?", (new_state, now_str, skill_id))
    db.commit()
    return jsonify({
        "success": True,
        "skill_id": skill_id,
        "is_active": bool(new_state),
        "message": f"Skill '{row['name']}' {'activated' if new_state else 'deactivated'}."
    })


# ==============================================================================
# ADMIN DYNAMIC MCQ QUESTION BANK MANAGEMENT APIs
# ==============================================================================

def _validate_question_payload(data):
    question_text = (data.get("question_text") or "").strip()
    opt_a = (data.get("option_a") or "").strip()
    opt_b = (data.get("option_b") or "").strip()
    opt_c = (data.get("option_c") or "").strip()
    opt_d = (data.get("option_d") or "").strip()
    correct_answer = (data.get("correct_answer") or "").strip().upper()
    explanation = (data.get("explanation") or "").strip()[:600]
    difficulty = (data.get("difficulty") or "Medium").strip()
    topic = (data.get("topic") or "General").strip()[:80]
    is_active = 1 if data.get("is_active", True) else 0

    if not question_text:
        raise ValueError("Question text is required.")
    if not all([opt_a, opt_b, opt_c, opt_d]):
        raise ValueError("All four answer options (A, B, C, D) are required and cannot be blank.")
    if correct_answer not in ("A", "B", "C", "D"):
        raise ValueError("Correct answer must be one of A, B, C, or D.")
    if difficulty not in ("Easy", "Medium", "Hard"):
        difficulty = "Medium"

    return {
        "question_text": question_text[:1000],
        "option_a": opt_a[:400],
        "option_b": opt_b[:400],
        "option_c": opt_c[:400],
        "option_d": opt_d[:400],
        "correct_answer": correct_answer,
        "explanation": explanation,
        "difficulty": difficulty,
        "topic": topic or "General",
        "is_active": is_active,
    }


@admin_bp.route("/api/admin/skills/<int:skill_id>/questions", methods=["GET"])
def api_admin_list_questions(skill_id):
    db, err = _require_admin_api()
    if err:
        return err

    skill = db.execute("SELECT id, name, slug FROM technical_skills WHERE id = ?", (skill_id,)).fetchone()
    if not skill:
        return jsonify({"error": "Skill not found."}), 404

    rows = db.execute("""
        SELECT * FROM technical_questions
        WHERE skill_id = ?
        ORDER BY is_active DESC, id DESC
    """, (skill_id,)).fetchall()
    return jsonify({
        "success": True,
        "skill": dict(skill),
        "count": len(rows),
        "questions": [dict(r) for r in rows],
    })


@admin_bp.route("/api/admin/questions", methods=["POST"])
def api_admin_create_question():
    db, err = _require_admin_api()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    skill_id = data.get("skill_id")
    if not skill_id:
        return jsonify({"error": "skill_id is required."}), 400

    skill = db.execute("SELECT id, name FROM technical_skills WHERE id = ?", (int(skill_id),)).fetchone()
    if not skill:
        return jsonify({"error": "Selected skill does not exist."}), 404

    try:
        clean = _validate_question_payload(data)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    now_str = datetime.now().isoformat(timespec="seconds")
    cur = db.execute("""
        INSERT INTO technical_questions (
            skill_id, question_text, option_a, option_b, option_c, option_d,
            correct_answer, explanation, difficulty, topic, is_active, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        skill["id"], clean["question_text"], clean["option_a"], clean["option_b"],
        clean["option_c"], clean["option_d"], clean["correct_answer"], clean["explanation"],
        clean["difficulty"], clean["topic"], clean["is_active"], now_str,
    ))
    db.commit()

    created = dict(db.execute("SELECT * FROM technical_questions WHERE id = ?", (cur.lastrowid,)).fetchone())
    return jsonify({"success": True, "question": created, "message": f"Question added to {skill['name']}."}), 201


@admin_bp.route("/api/admin/questions/<int:question_id>", methods=["PUT"])
def api_admin_update_question(question_id):
    db, err = _require_admin_api()
    if err:
        return err

    existing = db.execute("SELECT * FROM technical_questions WHERE id = ?", (question_id,)).fetchone()
    if not existing:
        return jsonify({"error": "Question not found."}), 404

    data = request.get_json(silent=True) or {}
    merged = dict(existing)
    merged.update(data)

    try:
        clean = _validate_question_payload(merged)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    skill_id = int(data.get("skill_id", existing["skill_id"]))
    if not db.execute("SELECT id FROM technical_skills WHERE id = ?", (skill_id,)).fetchone():
        return jsonify({"error": "Target skill does not exist."}), 404

    db.execute("""
        UPDATE technical_questions
        SET skill_id = ?, question_text = ?, option_a = ?, option_b = ?, option_c = ?, option_d = ?,
            correct_answer = ?, explanation = ?, difficulty = ?, topic = ?, is_active = ?
        WHERE id = ?
    """, (
        skill_id, clean["question_text"], clean["option_a"], clean["option_b"],
        clean["option_c"], clean["option_d"], clean["correct_answer"], clean["explanation"],
        clean["difficulty"], clean["topic"], clean["is_active"], question_id,
    ))
    db.commit()

    updated = dict(db.execute("SELECT * FROM technical_questions WHERE id = ?", (question_id,)).fetchone())
    return jsonify({"success": True, "question": updated, "message": "Question updated successfully."})


@admin_bp.route("/api/admin/questions/<int:question_id>/toggle", methods=["POST"])
def api_admin_toggle_question(question_id):
    db, err = _require_admin_api()
    if err:
        return err

    row = db.execute("SELECT id, is_active FROM technical_questions WHERE id = ?", (question_id,)).fetchone()
    if not row:
        return jsonify({"error": "Question not found."}), 404

    new_state = 0 if row["is_active"] else 1
    db.execute("UPDATE technical_questions SET is_active = ? WHERE id = ?", (new_state, question_id))
    db.commit()
    return jsonify({"success": True, "question_id": question_id, "is_active": bool(new_state)})


@admin_bp.route("/api/admin/questions/<int:question_id>", methods=["DELETE"])
def api_admin_delete_question(question_id):
    db, err = _require_admin_api()
    if err:
        return err

    row = db.execute("SELECT id FROM technical_questions WHERE id = ?", (question_id,)).fetchone()
    if not row:
        return jsonify({"error": "Question not found."}), 404

    db.execute("DELETE FROM technical_questions WHERE id = ?", (question_id,))
    db.commit()
    return jsonify({"success": True, "message": "Question deleted."})
