from datetime import datetime
from app.services.assessment_service import MAX_SWAP_RETESTS, resolve_technical_skill
from app.services.assessment_engine import calculate_proficiency_level
from app.services.crypto_verification import record_verification
from app.services.gamification import award_skill_points, check_and_unlock_achievements

VALID_SWAP_STATUSES = {
    "REQUESTED",
    "ACCEPTED",
    "IN_PROGRESS",
    "ASSESSMENT_PENDING",
    "ASSESSMENT_SUBMITTED",
    "COMPLETED",
    "REJECTED",
    "CANCELLED",
}

LEGACY_STATUS_MAP = {
    "Pending": "REQUESTED",
    "Accepted": "ACCEPTED",
    "Completed": "COMPLETED",
    "Cancelled": "CANCELLED",
    "Rejected": "REJECTED",
}


def normalize_swap_status(status: str) -> str:
    if not status:
        return "REQUESTED"
    return LEGACY_STATUS_MAP.get(status, status.upper())


def _log_history(cur, swap_id, from_status, to_status, changed_by, note=""):
    now = datetime.now().isoformat(timespec="seconds")
    cur.execute(
        """
        INSERT INTO skill_swap_status_history (swap_request_id, from_status, to_status, changed_by, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (swap_id, from_status or "", to_status, changed_by, note[:500], now),
    )


def get_swap_peer_matches(db_conn, current_user_id):
    """
    Computes reciprocal peer matches for the logged-in student:
    - ONLY verified technical skills (from `skill_assessments`) qualify for 'I can teach'.
    - 'I want to learn' comes from `learning_skills`.
    - Privacy-conscious: Returns only student name, course, verified skills, and learning goals.
    """
    cur = db_conn.cursor()

    cur.execute("SELECT skill FROM learning_skills WHERE user_id = ? ORDER BY skill", (current_user_id,))
    my_learning = {r["skill"] for r in cur.fetchall()}

    cur.execute("SELECT skill, level, score FROM skill_assessments WHERE user_id = ? AND score >= 60 ORDER BY skill", (current_user_id,))
    my_teach_rows = cur.fetchall()
    my_teach = {r["skill"]: {"level": r["level"], "score": r["score"]} for r in my_teach_rows}

    cur.execute(
        """
        SELECT id, name, course, year
        FROM users
        WHERE id != ? AND role = 'student'
        ORDER BY name
        """,
        (current_user_id,),
    )
    peers = cur.fetchall()

    matches = []
    for p in peers:
        peer_id = p["id"]
        cur.execute("SELECT skill, level, score FROM skill_assessments WHERE user_id = ? AND score >= 60 ORDER BY skill", (peer_id,))
        peer_verified = {r["skill"]: {"level": r["level"], "score": r["score"]} for r in cur.fetchall()}

        cur.execute("SELECT skill FROM learning_skills WHERE user_id = ? ORDER BY skill", (peer_id,))
        peer_learning = {r["skill"] for r in cur.fetchall()}

        skills_peer_can_teach_me = sorted(my_learning & set(peer_verified.keys()))
        skills_i_can_teach_peer = sorted(set(my_teach.keys()) & peer_learning)

        if my_learning:
            if not skills_peer_can_teach_me:
                continue
            overlap_count = len(skills_peer_can_teach_me)
            base_ratio = overlap_count / max(len(my_learning), 1)
            match_pct = round(base_ratio * 70)
            if skills_i_can_teach_peer:
                match_pct = min(98, match_pct + 28)
            match_pct = max(30, match_pct)
        elif my_teach and skills_i_can_teach_peer and peer_verified:
            match_pct = 50
        else:
            continue

        teach_details = [
            {"skill": s, "level": peer_verified[s]["level"], "score": peer_verified[s]["score"]}
            for s in sorted(peer_verified.keys())
        ]

        matches.append({
            "peer_id": peer_id,
            "name": p["name"],
            "course": p["course"],
            "year": p["year"],
            "match": match_pct,
            "teach_skills": teach_details,
            "learn_skills": sorted(peer_learning),
            "relevant_teach": skills_peer_can_teach_me,
            "relevant_learn": skills_i_can_teach_peer,
        })

    matches.sort(key=lambda x: x["match"], reverse=True)
    return matches


def create_swap_request(db_conn, sender_id, receiver_id, teach_skill, learn_skill, notes=""):
    """
    STAGE 1: REQUESTED
    Creates a new skill-learning request from Learner (`sender_id`) to Mentor (`receiver_id`).
    """
    if sender_id == receiver_id:
        raise ValueError("You cannot send a Skill Swap request to yourself.")

    cur = db_conn.cursor()
    peer = cur.execute("SELECT id, name FROM users WHERE id = ?", (receiver_id,)).fetchone()
    if not peer:
        raise ValueError("Selected peer mentor does not exist.")

    # Verify mentor actually holds a verified credential for learn_skill (when a specific skill is requested)
    if learn_skill and learn_skill != "Mutual Learning":
        mentor_ver = cur.execute(
            "SELECT id, score FROM skill_assessments WHERE user_id = ? AND LOWER(skill) = LOWER(?) AND score >= 60",
            (receiver_id, learn_skill),
        ).fetchone()
        if not mentor_ver:
            raise ValueError(f"{peer['name']} has not verified {learn_skill} yet and cannot mentor this skill.")

    # Check if an active non-terminal request already exists for the same skill pair
    cur.execute(
        """
        SELECT id FROM skill_swap_requests
        WHERE sender_id = ? AND receiver_id = ? AND LOWER(learn_skill) = LOWER(?)
          AND status IN ('Pending', 'REQUESTED', 'ACCEPTED', 'Accepted', 'IN_PROGRESS', 'ASSESSMENT_PENDING', 'ASSESSMENT_SUBMITTED')
        """,
        (sender_id, receiver_id, learn_skill),
    )
    if cur.fetchone():
        raise ValueError("You already have an active Skill Swap request for this skill with this mentor.")

    now = datetime.now().isoformat(timespec="seconds")
    cur.execute(
        """
        INSERT INTO skill_swap_requests (
            sender_id, receiver_id, teach_skill, learn_skill, status, assessment_status, notes, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, 'REQUESTED', 'NOT_STARTED', ?, ?, ?)
        """,
        (sender_id, receiver_id, teach_skill, learn_skill, notes[:500], now, now),
    )
    req_id = cur.lastrowid
    _log_history(cur, req_id, "", "REQUESTED", sender_id, f"Requested to learn {learn_skill} (offering {teach_skill})")
    db_conn.commit()
    return req_id


def respond_to_swap_request(db_conn, request_id, user_id, action, reason=""):
    """
    STAGE 2: REQUESTED -> ACCEPTED | REJECTED | CANCELLED
    Accepting strictly sets status = 'ACCEPTED' (NEVER 'COMPLETED').
    """
    action_u = (action or "").strip().upper()
    if action_u in ("ACCEPT", "ACCEPTED"):
        target = "ACCEPTED"
    elif action_u in ("REJECT", "REJECTED", "DECLINE"):
        target = "REJECTED"
    elif action_u in ("CANCEL", "CANCELLED"):
        target = "CANCELLED"
    else:
        raise ValueError("Invalid response action. Use accept, reject, or cancel.")

    cur = db_conn.cursor()
    row = cur.execute("SELECT * FROM skill_swap_requests WHERE id = ?", (request_id,)).fetchone()
    if not row:
        raise ValueError("Skill Swap request not found.")
    req = dict(row)
    current = normalize_swap_status(req["status"])

    if user_id not in (req["sender_id"], req["receiver_id"]):
        raise PermissionError("You are not authorized to act on this Skill Swap request.")

    if target in ("ACCEPTED", "REJECTED"):
        if user_id != req["receiver_id"]:
            raise PermissionError("Only the receiving mentor can accept or reject this request.")
        if current != "REQUESTED":
            raise ValueError(f"Cannot {target.lower()} a request in '{current}' status.")
    elif target == "CANCELLED":
        if current not in ("REQUESTED", "ACCEPTED", "IN_PROGRESS"):
            raise ValueError(f"Cannot cancel a request in '{current}' status.")

    now = datetime.now().isoformat(timespec="seconds")
    cur.execute(
        """
        UPDATE skill_swap_requests
        SET status = ?, rejected_reason = ?, updated_at = ?
        WHERE id = ?
        """,
        (target, (reason or "")[:300], now, request_id),
    )
    _log_history(cur, request_id, current, target, user_id, reason or f"Request {target.lower()}.")
    db_conn.commit()
    return target


def record_and_confirm_session(db_conn, request_id, user_id, scheduled_date, scheduled_time, teaching_notes="", confirm_completed=True):
    """
    STAGE 3: ACCEPTED -> IN_PROGRESS
    Records teaching session details (date, time, skill, notes).
    Mentor (`receiver_id`) confirms that the teaching session took place to transition to IN_PROGRESS.
    """
    cur = db_conn.cursor()
    row = cur.execute("SELECT * FROM skill_swap_requests WHERE id = ?", (request_id,)).fetchone()
    if not row:
        raise ValueError("Skill Swap request not found.")
    req = dict(row)
    current = normalize_swap_status(req["status"])

    if user_id not in (req["sender_id"], req["receiver_id"]):
        raise PermissionError("You are not authorized to manage sessions for this swap.")

    if current not in ("ACCEPTED", "IN_PROGRESS"):
        raise ValueError("Teaching session can only be recorded after the request is ACCEPTED.")

    s_date = (scheduled_date or "").strip()
    s_time = (scheduled_time or "").strip()
    notes = (teaching_notes or "").strip()[:800]
    if not s_date or not s_time:
        raise ValueError("Session date and time are required.")

    is_mentor = (user_id == req["receiver_id"])
    confirmed = 1 if (is_mentor and confirm_completed) else 0
    now = datetime.now().isoformat(timespec="seconds")

    cur.execute(
        """
        INSERT INTO skill_swap_sessions
        (swap_request_id, scheduled_date, scheduled_time, skill_name, teaching_notes, confirmed_by_mentor, confirmed_at, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            request_id, s_date, s_time, req["learn_skill"], notes,
            confirmed, now if confirmed else "", user_id, now,
        ),
    )
    session_id = cur.lastrowid

    new_status = current
    if confirmed and current == "ACCEPTED":
        new_status = "IN_PROGRESS"
        cur.execute(
            "UPDATE skill_swap_requests SET status = 'IN_PROGRESS', updated_at = ? WHERE id = ?",
            (now, request_id),
        )
        _log_history(
            cur, request_id, current, "IN_PROGRESS", user_id,
            f"Mentor confirmed teaching session on {s_date} at {s_time}. {notes}".strip(),
        )
    else:
        _log_history(
            cur, request_id, current, current, user_id,
            f"Session scheduled for {s_date} at {s_time} (awaiting mentor confirmation).",
        )

    db_conn.commit()
    return {"session_id": session_id, "status": new_status, "confirmed_by_mentor": bool(confirmed)}


def unlock_swap_assessment(db_conn, request_id, user_id):
    """
    STAGE 4: IN_PROGRESS -> ASSESSMENT_PENDING (or failed ASSESSMENT_SUBMITTED -> ASSESSMENT_PENDING for retest)
    Requires at least one mentor-confirmed teaching session and a valid technical question bank for learn_skill.
    """
    cur = db_conn.cursor()
    row = cur.execute("SELECT * FROM skill_swap_requests WHERE id = ?", (request_id,)).fetchone()
    if not row:
        raise ValueError("Skill Swap request not found.")
    req = dict(row)
    current = normalize_swap_status(req["status"])

    if user_id not in (req["sender_id"], req["receiver_id"]):
        raise PermissionError("You are not authorized for this Skill Swap.")

    # Verify mentor-confirmed teaching session exists
    conf_session = cur.execute(
        "SELECT id FROM skill_swap_sessions WHERE swap_request_id = ? AND confirmed_by_mentor = 1 LIMIT 1",
        (request_id,),
    ).fetchone()
    if not conf_session:
        raise ValueError("Mentor must record and confirm the teaching session before unlocking the assessment.")

    # Check target skill has active questions in DB
    skill = resolve_technical_skill(db_conn, req["learn_skill"])
    if not skill:
        raise ValueError(f"No active technical question bank exists for '{req['learn_skill']}'. Ask an admin to add it.")
    q_cnt = cur.execute(
        "SELECT COUNT(*) FROM technical_questions WHERE skill_id = ? AND is_active = 1",
        (skill["id"],),
    ).fetchone()[0]
    if q_cnt == 0:
        raise ValueError(f"'{req['learn_skill']}' currently has 0 active assessment questions.")

    if current == "IN_PROGRESS":
        if user_id != req["receiver_id"]:
            raise PermissionError("Only the mentor can unlock the skill verification assessment after teaching.")
        note = f"Mentor unlocked {req['learn_skill']} verification assessment for learner."
    elif current == "ASSESSMENT_SUBMITTED" and req.get("assessment_status") == "FAILED":
        attempts = cur.execute(
            "SELECT COUNT(*) FROM skill_swap_assessments WHERE swap_request_id = ?",
            (request_id,),
        ).fetchone()[0]
        if attempts >= MAX_SWAP_RETESTS:
            raise ValueError(f"Maximum permitted retests ({MAX_SWAP_RETESTS}) have been used for this exchange.")
        note = f"Retest unlocked (attempt {attempts + 1} of {MAX_SWAP_RETESTS}) after previous score {req.get('latest_score')}%."
    elif current == "ASSESSMENT_PENDING":
        return {"status": "ASSESSMENT_PENDING", "assessment_status": "PENDING"}
    else:
        raise ValueError(f"Cannot unlock assessment from status '{current}'.")

    now = datetime.now().isoformat(timespec="seconds")
    cur.execute(
        """
        UPDATE skill_swap_requests
        SET status = 'ASSESSMENT_PENDING', assessment_status = 'PENDING', updated_at = ?
        WHERE id = ?
        """,
        (now, request_id),
    )
    _log_history(cur, request_id, current, "ASSESSMENT_PENDING", user_id, note)
    db_conn.commit()
    return {"status": "ASSESSMENT_PENDING", "assessment_status": "PENDING"}


def approve_swap_completion(db_conn, request_id, user_id, review_note=""):
    """
    STAGE 6 & 7: ASSESSMENT_SUBMITTED -> COMPLETED
    Strictly enforces:
    1. Caller is the Mentor (`receiver_id`).
    2. Request is NOT already COMPLETED (prevents duplicate completion approvals).
    3. Mentor-confirmed teaching session exists in `skill_swap_sessions`.
    4. Learner submitted and PASSED the technical assessment (`passed = 1`).
    On success:
    - Marks COMPLETED with `completed_at`.
    - Promotes learner's skill to Mentor-Verified.
    - Awards Skill Swap points (+40) idempotently to both Mentor and Learner.
    """
    cur = db_conn.cursor()
    row = cur.execute("SELECT * FROM skill_swap_requests WHERE id = ?", (request_id,)).fetchone()
    if not row:
        raise ValueError("Skill Swap request not found.")
    req = dict(row)
    current = normalize_swap_status(req["status"])

    if user_id != req["receiver_id"]:
        raise PermissionError("Only the teaching mentor can review and approve Skill Swap completion.")
    if current == "COMPLETED":
        raise ValueError("This Skill Swap exchange has already been completed.")
    if current != "ASSESSMENT_SUBMITTED":
        raise ValueError(
            "Completion cannot be approved until the teaching session is confirmed and the learner submits the skill assessment."
        )

    conf_session = cur.execute(
        "SELECT id FROM skill_swap_sessions WHERE swap_request_id = ? AND confirmed_by_mentor = 1 LIMIT 1",
        (request_id,),
    ).fetchone()
    if not conf_session:
        raise ValueError("No mentor-confirmed teaching session record exists for this swap.")

    passed_assess = cur.execute(
        """
        SELECT * FROM skill_swap_assessments
        WHERE swap_request_id = ? AND learner_id = ? AND passed = 1
        ORDER BY id DESC LIMIT 1
        """,
        (request_id, req["sender_id"]),
    ).fetchone()
    if not passed_assess or req.get("assessment_status") != "PASSED":
        raise ValueError(
            "Completion rejected: learner has not passed the required technical assessment for this skill."
        )

    now = datetime.now().isoformat(timespec="seconds")
    cur.execute(
        """
        UPDATE skill_swap_requests
        SET status = 'COMPLETED', completed_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (now, now, request_id),
    )
    _log_history(
        cur, request_id, current, "COMPLETED", user_id,
        review_note or f"Mentor verified passing assessment ({passed_assess['score']}%) and approved completion.",
    )

    # Promote learner's skill to Mentor-Verified
    learner_id = req["sender_id"]
    mentor_id = req["receiver_id"]
    learn_skill = req["learn_skill"]
    score = passed_assess["score"]
    level = calculate_proficiency_level(score)

    learner_row = cur.execute("SELECT name FROM users WHERE id = ?", (learner_id,)).fetchone()
    learner_name = learner_row["name"] if learner_row else "Student"
    mentor_row = cur.execute("SELECT name FROM users WHERE id = ?", (mentor_id,)).fetchone()
    mentor_name = mentor_row["name"] if mentor_row else "Mentor"

    token = record_verification(
        db_conn, learner_id, learner_name, "peer_exchange",
        f"Mentor-Verified {learn_skill} (Swap #{request_id})", score, level,
    )

    cur.execute(
        """
        INSERT INTO skill_assessments (user_id, skill, score, level, correct, total, verification_hash, verification_source, taken_at)
        VALUES (?, ?, ?, ?, ?, 10, ?, 'mentor_verified', ?)
        ON CONFLICT(user_id, skill) DO UPDATE SET
            score = CASE WHEN excluded.score > skill_assessments.score THEN excluded.score ELSE skill_assessments.score END,
            level = CASE WHEN excluded.score > skill_assessments.score THEN excluded.level ELSE skill_assessments.level END,
            verification_source = 'mentor_verified',
            verification_hash = excluded.verification_hash,
            taken_at = excluded.taken_at
        """,
        (learner_id, learn_skill, score, level, round(score / 10), token["verification_hash"], now),
    )
    cur.execute(
        """
        UPDATE extracted_skills
        SET verification_status = 'mentor_verified'
        WHERE user_id = ? AND LOWER(skill) = LOWER(?)
        """,
        (learner_id, learn_skill),
    )

    # Award legitimate completion points idempotently to both Mentor and Learner
    award_skill_points(db_conn, mentor_id, "complete_skill_swap", reference_id=f"swap_{request_id}")
    award_skill_points(db_conn, learner_id, "complete_skill_swap", reference_id=f"swap_{request_id}")
    check_and_unlock_achievements(db_conn, mentor_id)
    check_and_unlock_achievements(db_conn, learner_id)
    db_conn.commit()

    return {
        "status": "COMPLETED",
        "completed_at": now,
        "verification_id": token["verification_id"],
        "verification_hash": token["verification_hash"],
        "mentor_name": mentor_name,
        "learner_name": learner_name,
        "score": score,
    }


def update_swap_request_status(db_conn, request_id, user_id, new_status):
    """
    Backward-compatible wrapper that strictly blocks skipping directly to Completed!
    """
    norm = normalize_swap_status(new_status)
    if norm == "COMPLETED":
        raise ValueError(
            "Direct completion is disabled. Complete the teaching session, pass the technical assessment, and obtain mentor approval."
        )
    if norm in ("ACCEPTED", "REJECTED", "CANCELLED"):
        return respond_to_swap_request(db_conn, request_id, user_id, norm)
    raise ValueError("Invalid or unsupported status transition.")


def get_swap_detail_history(db_conn, request_id, user_id, user_role="student"):
    """Fetches full lifecycle audit trail, sessions, and assessment attempts for authorized participants."""
    cur = db_conn.cursor()
    row = cur.execute(
        """
        SELECT r.*, sender.name AS sender_name, receiver.name AS receiver_name
        FROM skill_swap_requests r
        JOIN users sender ON r.sender_id = sender.id
        JOIN users receiver ON r.receiver_id = receiver.id
        WHERE r.id = ?
        """,
        (request_id,),
    ).fetchone()
    if not row:
        raise ValueError("Skill Swap request not found.")
    req = dict(row)
    if user_role != "admin" and user_id not in (req["sender_id"], req["receiver_id"]):
        raise PermissionError("You are not authorized to view this Skill Swap history.")

    req["status"] = normalize_swap_status(req["status"])

    sessions = [
        dict(r)
        for r in cur.execute(
            "SELECT * FROM skill_swap_sessions WHERE swap_request_id = ? ORDER BY id DESC",
            (request_id,),
        ).fetchall()
    ]
    assessments = [
        dict(r)
        for r in cur.execute(
            "SELECT * FROM skill_swap_assessments WHERE swap_request_id = ? ORDER BY id DESC",
            (request_id,),
        ).fetchall()
    ]
    history = [
        dict(r)
        for r in cur.execute(
            """
            SELECT h.*, u.name AS actor_name
            FROM skill_swap_status_history h
            JOIN users u ON h.changed_by = u.id
            WHERE h.swap_request_id = ?
            ORDER BY h.id ASC
            """,
            (request_id,),
        ).fetchall()
    ]
    return {
        "request": req,
        "sessions": sessions,
        "assessments": assessments,
        "history": history,
    }


def get_user_swap_requests(db_conn, user_id):
    """
    Fetches all incoming and outgoing swap requests with normalized statuses,
    session confirmation state, assessment attempt summary, and pending actions.
    """
    cur = db_conn.cursor()
    cur.execute(
        """
        SELECT r.*,
               sender.name AS sender_name,
               receiver.name AS receiver_name
        FROM skill_swap_requests r
        JOIN users sender ON r.sender_id = sender.id
        JOIN users receiver ON r.receiver_id = receiver.id
        WHERE r.sender_id = ? OR r.receiver_id = ?
        ORDER BY r.updated_at DESC
        """,
        (user_id, user_id),
    )
    rows = [dict(row) for row in cur.fetchall()]
    for r in rows:
        r["status"] = normalize_swap_status(r["status"])
        r["assessment_status"] = r.get("assessment_status") or "NOT_STARTED"

        sess = cur.execute(
            "SELECT scheduled_date, scheduled_time, teaching_notes, confirmed_by_mentor FROM skill_swap_sessions WHERE swap_request_id = ? ORDER BY id DESC LIMIT 1",
            (r["id"],),
        ).fetchone()
        r["latest_session"] = dict(sess) if sess else None

        att_cnt = cur.execute(
            "SELECT COUNT(*) FROM skill_swap_assessments WHERE swap_request_id = ?",
            (r["id"],),
        ).fetchone()[0]
        r["assessment_attempts_count"] = att_cnt
        r["max_retests"] = MAX_SWAP_RETESTS

    return rows
