from flask import Blueprint, render_template, request, redirect, url_for, session, jsonify
from app.db import get_db
from app.services.swap_service import (
    get_swap_peer_matches,
    create_swap_request,
    respond_to_swap_request,
    record_and_confirm_session,
    unlock_swap_assessment,
    approve_swap_completion,
    update_swap_request_status,
    get_user_swap_requests,
    get_swap_detail_history,
)
from app.config import ALL_SKILLS
import re

swap_bp = Blueprint("swap", __name__)


@swap_bp.route("/skill-swap")
def skill_swap_view():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login"))

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    # Verified skills I can teach (passing score >= 60%)
    cur = db.execute("""
        SELECT skill, level, score, verification_hash, verification_source
        FROM skill_assessments
        WHERE user_id = ? AND score >= 60
        ORDER BY score DESC
    """, (user_id,))
    verified_teach = [dict(r) for r in cur.fetchall()]

    # Skills I want to learn
    cur = db.execute("SELECT skill FROM learning_skills WHERE user_id = ? ORDER BY skill", (user_id,))
    learning_skills = [r["skill"] for r in cur.fetchall()]

    # Peer matches
    peer_matches = get_swap_peer_matches(db, user_id)

    # Active & historical swap requests with lifecycle metadata
    swap_requests = get_user_swap_requests(db, user_id)

    # Combine ALL_SKILLS + dynamic active technical skills from DB
    db_skill_names = [r["name"] for r in db.execute("SELECT name FROM technical_skills WHERE is_active = 1").fetchall()]
    all_supported = sorted(set(ALL_SKILLS) | set(db_skill_names))

    return render_template(
        "skill_swap.html",
        page="skill-swap",
        user=user,
        verified_teach=verified_teach,
        learning_skills=learning_skills,
        peer_matches=peer_matches,
        swap_requests=swap_requests,
        all_supported_skills=all_supported,
    )


@swap_bp.route("/api/learning-skills", methods=["POST"])
def add_learning_skills():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    raw_input = data.get("skills", "")

    if isinstance(raw_input, list):
        items = raw_input
    else:
        items = re.split(r"[,\n]+", str(raw_input))

    db = get_db()
    db_skill_names = [r["name"] for r in db.execute("SELECT name FROM technical_skills WHERE is_active = 1").fetchall()]
    canonical = {s.lower(): s for s in list(ALL_SKILLS) + db_skill_names}

    to_add = []
    for it in items:
        clean = it.strip().lower()
        if clean in canonical and canonical[clean] not in to_add:
            to_add.append(canonical[clean])

    if not to_add:
        return jsonify({"error": "Please specify at least one recognized skill from the taxonomy."}), 400

    for s in to_add:
        db.execute("""
            INSERT INTO learning_skills (user_id, skill)
            VALUES (?, ?)
            ON CONFLICT(user_id, skill) DO NOTHING
        """, (user_id, s))
    db.commit()

    cur = db.execute("SELECT skill FROM learning_skills WHERE user_id = ? ORDER BY skill", (user_id,))
    current_learning = [r["skill"] for r in cur.fetchall()]
    updated_matches = get_swap_peer_matches(db, user_id)

    return jsonify({
        "success": True,
        "skills": current_learning,
        "matches": updated_matches,
        "message": f"Added {len(to_add)} learning goal(s).",
    })


@swap_bp.route("/api/remove-learning-skill", methods=["POST"])
def remove_learning_skill():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    skill = data.get("skill", "").strip()

    db = get_db()
    db.execute("DELETE FROM learning_skills WHERE user_id = ? AND skill = ?", (user_id, skill))
    db.commit()

    cur = db.execute("SELECT skill FROM learning_skills WHERE user_id = ? ORDER BY skill", (user_id,))
    current_learning = [r["skill"] for r in cur.fetchall()]
    return jsonify({"success": True, "skills": current_learning})


@swap_bp.route("/api/request-swap", methods=["POST"])
def request_swap():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    receiver_id = data.get("receiver_id")
    teach_skill = (data.get("teach_skill") or "").strip()
    learn_skill = (data.get("learn_skill") or "").strip()
    notes = (data.get("notes") or "").strip()

    if not receiver_id:
        return jsonify({"error": "Target peer mentor is required."}), 400
    if not learn_skill:
        return jsonify({"error": "Requested learning skill is required."}), 400

    db = get_db()
    # Enforce rule: student can only offer VERIFIED technical skills when specifying one
    if teach_skill and teach_skill not in ("Peer Study Support", "Peer Guidance", "General Guidance"):
        cur = db.execute(
            "SELECT id FROM skill_assessments WHERE user_id = ? AND LOWER(skill) = LOWER(?) AND score >= 60",
            (user_id, teach_skill),
        )
        if not cur.fetchone():
            return jsonify({
                "error": f"You can only offer to teach verified technical skills. Please pass the {teach_skill} assessment first."
            }), 400
    else:
        teach_skill = "Peer Study Support"

    try:
        req_id = create_swap_request(db, user_id, int(receiver_id), teach_skill, learn_skill, notes)
        return jsonify({
            "success": True,
            "request_id": req_id,
            "status": "REQUESTED",
            "message": f"Skill learning request for {learn_skill} sent! Status: REQUESTED.",
        }), 201
    except (ValueError, PermissionError) as e:
        return jsonify({"error": str(e)}), 400


@swap_bp.route("/api/swaps/<int:swap_id>/respond", methods=["POST"])
def respond_swap(swap_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    action = data.get("action", "")
    reason = data.get("reason", "")

    db = get_db()
    try:
        new_status = respond_to_swap_request(db, swap_id, user_id, action, reason)
        msg_map = {
            "ACCEPTED": "Request ACCEPTED! Next step: schedule and confirm the teaching session.",
            "REJECTED": "Request declined.",
            "CANCELLED": "Request cancelled.",
        }
        return jsonify({"success": True, "status": new_status, "message": msg_map.get(new_status, f"Status updated to {new_status}.")})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@swap_bp.route("/api/swaps/<int:swap_id>/session", methods=["POST"])
def record_swap_session(swap_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    scheduled_date = data.get("scheduled_date", "")
    scheduled_time = data.get("scheduled_time", "")
    teaching_notes = data.get("teaching_notes", "")
    confirm_completed = bool(data.get("confirm_completed", True))

    db = get_db()
    try:
        res = record_and_confirm_session(
            db, swap_id, user_id, scheduled_date, scheduled_time, teaching_notes, confirm_completed
        )
        msg = (
            "Teaching session confirmed! Status updated to IN_PROGRESS. Unlock the skill assessment when ready."
            if res["confirmed_by_mentor"]
            else "Teaching session proposed and logged. Awaiting mentor confirmation."
        )
        return jsonify({"success": True, **res, "message": msg})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@swap_bp.route("/api/swaps/<int:swap_id>/unlock-assessment", methods=["POST"])
def unlock_assessment_route(swap_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    db = get_db()
    try:
        res = unlock_swap_assessment(db, swap_id, user_id)
        return jsonify({
            "success": True,
            **res,
            "message": "Skill verification assessment is now ASSESSMENT_PENDING for the learner.",
        })
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@swap_bp.route("/api/swaps/<int:swap_id>/approve", methods=["POST"])
def approve_swap_route(swap_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    review_note = data.get("review_note", "")

    db = get_db()
    try:
        res = approve_swap_completion(db, swap_id, user_id, review_note)
        return jsonify({
            "success": True,
            **res,
            "message": f"Skill Swap COMPLETED! Learner skill promoted to Mentor-Verified and skill points awarded.",
        })
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@swap_bp.route("/api/swaps/<int:swap_id>/history", methods=["GET"])
def swap_history_route(swap_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    db = get_db()
    user_role = session.get("user_role", "student")
    try:
        detail = get_swap_detail_history(db, swap_id, user_id, user_role=user_role)
        return jsonify({"success": True, **detail})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 404


@swap_bp.route("/api/update-swap-status", methods=["POST"])
def update_swap_status():
    """
    Backward-compatible endpoint hardened so direct transition to Completed is blocked.
    """
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    request_id = data.get("request_id")
    new_status = data.get("status")

    if not request_id:
        return jsonify({"error": "request_id is required."}), 400

    db = get_db()
    try:
        result_status = update_swap_request_status(db, int(request_id), user_id, new_status)
        return jsonify({"success": True, "status": result_status, "message": f"Exchange request updated to {result_status}."})
    except PermissionError as e:
        return jsonify({"error": str(e)}), 403
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
