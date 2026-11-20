import hashlib
import json
from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, session, jsonify, request
from app.db import get_db
from app.services.recommendation import calculate_career_matches, perform_skill_gap_analysis
from app.services.roadmap_generator import get_user_roadmap
from app.services.gamification import get_user_achievements_summary
from app.services.security import check_rate_limit

report_bp = Blueprint("report", __name__)


def _build_student_report_payload(db, target_user_id):
    """
    Computes the authoritative server-side Career Assessment & Readiness Dossier
    from real database records using a single source of truth.
    """
    user = db.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    if not user:
        return None

    # Latest 5-domain competency assessment
    assessment_row = db.execute(
        "SELECT * FROM assessments WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (target_user_id,),
    ).fetchone()
    has_competency_assessment = bool(assessment_row is not None)
    if assessment_row:
        assessment = dict(assessment_row)
    else:
        assessment = {
            "overall": None, "technical": None, "problem_solving": None,
            "communication": None, "domain_knowledge": None, "learning_ability": None,
            "correct": 0, "total": 10, "taken_at": "Not Assessed",
        }

    # Latest objective competency attempt UUID if present
    comp_attempt = db.execute(
        "SELECT attempt_uuid, overall_score, submitted_at FROM competency_assessments WHERE user_id = ? AND status = 'SUBMITTED' ORDER BY id DESC LIMIT 1",
        (target_user_id,),
    ).fetchone()

    # Extracted & self-reported skills with explicit classification
    ext_rows = db.execute(
        "SELECT skill, category, source, verification_status FROM extracted_skills WHERE user_id = ? ORDER BY category, skill",
        (target_user_id,),
    ).fetchall()
    extracted_skills = [r["skill"] for r in ext_rows]
    extracted_meta = {r["skill"].lower(): dict(r) for r in ext_rows}

    # Verified technical skills
    ver_rows = db.execute("""
        SELECT skill, level, score, correct, total, verification_hash, verification_source, taken_at
        FROM skill_assessments
        WHERE user_id = ?
        ORDER BY score DESC
    """, (target_user_id,)).fetchall()
    all_assessed_skills = [dict(r) for r in ver_rows]
    verified_skills = [v for v in all_assessed_skills if v.get("score", 0) >= 60]
    verified_map = {v["skill"]: v for v in all_assessed_skills}
    verified_lower = {v["skill"].lower(): v for v in all_assessed_skills}

    # Build classified skill lists (no overlap/contradiction)
    classified_claimed = []
    for r in ext_rows:
        rd = dict(r)
        v = verified_lower.get(rd["skill"].lower())
        if v and v.get("score", 0) >= 60:
            label = "Mentor-Verified" if v.get("verification_source") == "mentor_verified" else "Assessment-Verified"
            badge = "success"
        elif rd.get("source") == "file_upload":
            label = "Resume-Extracted (Unverified)"
            badge = "info"
        else:
            label = "Self-Reported (Unverified)"
            badge = "warning"
        classified_claimed.append({
            "skill": rd["skill"],
            "category": rd.get("category") or "General",
            "source": rd.get("source") or "text",
            "label": label,
            "badge": badge,
        })

    # Target career
    pref_row = db.execute("SELECT preferred_career FROM career_preferences WHERE user_id = ?", (target_user_id,)).fetchone()
    preferred_career = pref_row["preferred_career"] if pref_row else None

    has_evidence = bool(extracted_skills or has_competency_assessment or all_assessed_skills)

    # Calculate career matches using consistent weights & classifications
    calc_assessment = assessment if has_competency_assessment else {}
    career_matches = (
        calculate_career_matches(
            extracted_skills, verified_map, calc_assessment, preferred_career, extracted_meta=extracted_meta
        )
        if has_evidence
        else []
    )
    top_career = career_matches[0] if career_matches else None
    target_career = preferred_career or (top_career["name"] if top_career else None)

    # Active roadmap (with separate Learning Status vs Assessment/Proficiency Status)
    roadmap = (
        get_user_roadmap(db, target_user_id, target_career, verified_map=verified_map)
        if target_career
        else {"steps": [], "completed_count": 0, "total_steps": 0, "completion_pct": 0}
    )

    # Single-source-of-truth gap analysis synced with roadmap learning status
    gap_data = (
        perform_skill_gap_analysis(
            target_career, extracted_skills, verified_map,
            extracted_meta=extracted_meta, roadmap_steps=roadmap.get("steps", []),
        )
        if target_career
        else None
    )

    # Collect recent submitted attempt references for cryptographic report provenance
    tech_attempts = db.execute(
        """
        SELECT attempt_uuid, skill_name, score, passed, submitted_at
        FROM assessment_attempts
        WHERE user_id = ? AND status = 'SUBMITTED'
        ORDER BY id DESC LIMIT 10
        """,
        (target_user_id,),
    ).fetchall()
    attempt_refs = [
        {"type": "technical", "attempt_id": r["attempt_uuid"], "skill": r["skill_name"], "score": r["score"], "passed": bool(r["passed"])}
        for r in tech_attempts
    ]
    if comp_attempt:
        attempt_refs.insert(0, {
            "type": "competency_5_domain",
            "attempt_id": comp_attempt["attempt_uuid"],
            "score": comp_attempt["overall_score"],
            "submitted_at": comp_attempt["submitted_at"],
        })

    # Structured Visual Reasoning Summary (Strictly Evidence-Based)
    strengths_list = []
    if verified_skills:
        strengths_list.extend([
            f"{v['skill']} ({'Mentor-Verified' if v.get('verification_source') == 'mentor_verified' else 'Assessment-Verified'} {v['score']}%)"
            for v in verified_skills[:4]
        ])
    if has_competency_assessment:
        domain_pairs = [
            ("Technical Skills", assessment["technical"]),
            ("Problem Solving", assessment["problem_solving"]),
            ("Communication", assessment["communication"]),
            ("Domain Knowledge", assessment["domain_knowledge"]),
            ("Learning Ability", assessment["learning_ability"]),
        ]
        top_domains = [f"{name} ({sc}%)" for name, sc in sorted(domain_pairs, key=lambda x: x[1], reverse=True) if sc >= 50][:2]
        strengths_list.extend(top_domains)

    gaps_list = []
    if gap_data:
        for m in gap_data["missing"][:3]:
            gaps_list.append(f"{m['skill']} ({m['assessment_status']})")
        for n in gap_data["needs_improvement"][:3]:
            gaps_list.append(f"{n['skill']} ({n['status']})")

    next_steps = []
    if gap_data:
        for row in gap_data["unified_matrix"]:
            if row["proficiency_status"] == "Not Verified":
                if row["learning_status"] == "Learning Completed":
                    next_steps.append(f"Take the {row['skill']} technical MCQ to verify completed learning")
                elif row["bucket"] == "unverified_claimed":
                    next_steps.append(f"Verify claimed skill {row['skill']} via MCQ assessment")
                else:
                    next_steps.append(f"Study {row['skill']} and complete its verification assessment")
            if len(next_steps) >= 3:
                break
    if not has_competency_assessment:
        next_steps.insert(0, "Complete the 10-question 5-Domain Competency MCQ Assessment")

    reasoning_diagram = {
        "has_evidence": has_evidence,
        "verified_results_summary": (
            f"{len(verified_skills)} verified technical skill(s)"
            + (f" • 5-Domain Competency: {assessment['overall']}%" if has_competency_assessment else " • 5-Domain Competency: Not Assessed")
        ),
        "strengths": strengths_list,
        "gaps": gaps_list,
        "compatibility_summary": (
            f"{top_career['name']} ({top_career['match']}% — {top_career['state_label']})"
            if top_career
            else "Not Assessed — complete assessments to calculate career compatibility"
        ),
        "recommended_pathway": top_career["name"] if top_career else "Not Assessed",
        "recommended_reason": top_career["reason"] if top_career else "No verified or extracted evidence available yet.",
        "contributing_assessments": [
            f"{v['skill']} ({v['score']}%)" for v in verified_skills[:5]
        ] + ([f"5-Domain Competency MCQ ({assessment['overall']}%)"] if has_competency_assessment else []),
        "next_steps": next_steps,
    }

    # Chart payloads (100% real DB values — never hardcoded)
    chart_data = {
        "has_career_data": bool(career_matches),
        "career_bar": {
            "labels": [c["name"] for c in career_matches[:6]],
            "values": [c["match"] for c in career_matches[:6]],
            "states": [c["state_label"] for c in career_matches[:6]],
        },
        "has_domain_data": has_competency_assessment,
        "domain_radar": {
            "labels": ["Technical Skills", "Problem Solving", "Communication", "Domain Knowledge", "Learning Ability"],
            "values": (
                [
                    assessment["technical"],
                    assessment["problem_solving"],
                    assessment["communication"],
                    assessment["domain_knowledge"],
                    assessment["learning_ability"],
                ]
                if has_competency_assessment
                else []
            ),
        },
        "has_skill_dist": bool(gap_data),
        "skill_distribution": {
            "labels": [
                "Verified Skills",
                "Claimed (Unverified)",
                "Needs Improvement",
                "Missing Core Skills",
            ],
            "values": (
                [
                    gap_data["distribution"]["verified"],
                    gap_data["distribution"]["unverified_claimed"],
                    gap_data["distribution"]["needs_improvement"],
                    gap_data["distribution"]["missing"],
                ]
                if gap_data
                else [0, 0, 0, 0]
            ),
        },
    }

    achievements = get_user_achievements_summary(db, target_user_id)

    # Persist/retrieve cryptographic server-side Report Verification record
    snapshot_payload = {
        "protocol": "SkillGuide-Report-v2",
        "student_display_name": user["name"],
        "course": user["course"],
        "year": user["year"],
        "overall_score": assessment["overall"] if has_competency_assessment else None,
        "verified_skills_count": len(verified_skills),
        "verified_skills": [
            {"skill": v["skill"], "score": v["score"], "level": v["level"], "source": v.get("verification_source", "assessment_verified")}
            for v in verified_skills
        ],
        "top_career": top_career["name"] if top_career else "Not Assessed",
        "top_career_match": top_career["match"] if top_career else None,
        "attempt_refs": attempt_refs,
    }
    canonical_json = json.dumps(snapshot_payload, sort_keys=True)
    digest = hashlib.sha256(f"{target_user_id}:{canonical_json}".encode("utf-8")).hexdigest()
    report_id = f"SG-RPT-{digest[:12].upper()}"
    now_iso = datetime.now().isoformat(timespec="seconds")

    existing_rep = db.execute("SELECT * FROM report_verifications WHERE report_id = ?", (report_id,)).fetchone()
    if not existing_rep:
        db.execute("""
            INSERT INTO report_verifications (
                report_id, user_id, verification_hash, overall_score, verified_skills_count,
                top_career, attempt_refs_json, snapshot_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            report_id,
            target_user_id,
            digest,
            assessment["overall"] if has_competency_assessment else None,
            len(verified_skills),
            top_career["name"] if top_career else "Not Assessed",
            json.dumps(attempt_refs),
            canonical_json,
            now_iso,
        ))
        db.commit()
        rep_created_at = now_iso
    else:
        rep_created_at = existing_rep["created_at"]

    return {
        "user": user,
        "assessment": assessment,
        "has_competency_assessment": has_competency_assessment,
        "extracted_skills": extracted_skills,
        "classified_claimed": classified_claimed,
        "verified_skills": verified_skills,
        "all_assessed_skills": all_assessed_skills,
        "career_matches": career_matches[:6],
        "top_career": top_career,
        "target_career": target_career,
        "gap_data": gap_data,
        "roadmap": roadmap,
        "achievements": achievements,
        "reasoning_diagram": reasoning_diagram,
        "chart_data": chart_data,
        "report_verification": {
            "report_id": report_id,
            "verification_hash": digest,
            "created_at": rep_created_at,
            "attempt_refs": attempt_refs,
        },
        "generated_date": datetime.now().strftime("%B %d, %Y - %I:%M %p"),
    }


@report_bp.route("/report")
@report_bp.route("/report/<int:student_id>")
def report_view(student_id=None):
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("auth.login"))

    db = get_db()
    caller = db.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not caller:
        session.clear()
        return redirect(url_for("auth.login"))

    target_id = user_id if student_id is None else student_id
    # Strict ownership & RBAC validation: students can NEVER view another student's private report
    if target_id != user_id and caller["role"] != "admin":
        return render_template("403.html"), 403

    payload = _build_student_report_payload(db, target_id)
    if not payload:
        return render_template("404.html"), 404

    verify_url = url_for("report.verify_report_page", report_id=payload["report_verification"]["report_id"], _external=True)

    return render_template(
        "report.html",
        page="reports",
        verify_url=verify_url,
        **payload,
    )


@report_bp.route("/api/report-charts", methods=["GET"])
def api_report_charts():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Unauthorized"}), 401
    db = get_db()
    payload = _build_student_report_payload(db, user_id)
    if not payload:
        return jsonify({"error": "Student record not found."}), 404
    return jsonify({
        "success": True,
        "report_id": payload["report_verification"]["report_id"],
        "charts": payload["chart_data"],
    })


@report_bp.route("/verify-report/<report_id>", methods=["GET"])
def verify_report_page(report_id):
    """
    Public, privacy-safe report authenticity verification page.
    NEVER exposes student email, password, or private attempt internals.
    """
    db = get_db()
    row = db.execute(
        """
        SELECT rv.*, u.name AS student_name, u.course, u.year
        FROM report_verifications rv
        JOIN users u ON rv.user_id = u.id
        WHERE UPPER(rv.report_id) = UPPER(?)
        LIMIT 1
        """,
        (report_id.strip(),),
    ).fetchone()

    record = None
    if row:
        rd = dict(row)
        try:
            snap = json.loads(rd.get("snapshot_json") or "{}")
        except Exception:
            snap = {}
        record = {
            "report_id": rd["report_id"],
            "verification_hash": rd["verification_hash"],
            "student_name": rd["student_name"],
            "course": rd["course"],
            "year": rd["year"],
            "overall_score": rd["overall_score"],
            "verified_skills_count": rd["verified_skills_count"],
            "top_career": rd["top_career"],
            "verified_skills": snap.get("verified_skills", []),
            "created_at": rd["created_at"],
        }

    return render_template(
        "verify_report.html",
        page="verification",
        report_id=report_id,
        record=record,
    )


@report_bp.route("/api/verify-report/<report_id>", methods=["GET"])
def api_verify_report(report_id):
    allowed, retry_after = check_rate_limit("verify_report", max_requests=40, window_seconds=300)
    if not allowed:
        return jsonify({"error": f"Too many verification requests. Retry in {retry_after}s."}), 429

    db = get_db()
    row = db.execute(
        """
        SELECT rv.report_id, rv.verification_hash, rv.overall_score, rv.verified_skills_count,
               rv.top_career, rv.snapshot_json, rv.created_at,
               u.name AS student_name, u.course, u.year
        FROM report_verifications rv
        JOIN users u ON rv.user_id = u.id
        WHERE UPPER(rv.report_id) = UPPER(?)
        LIMIT 1
        """,
        (report_id.strip(),),
    ).fetchone()

    if not row:
        return jsonify({"valid": False, "message": "Report verification ID not found."}), 404

    rd = dict(row)
    try:
        snap = json.loads(rd.get("snapshot_json") or "{}")
    except Exception:
        snap = {}

    return jsonify({
        "valid": True,
        "report": {
            "report_id": rd["report_id"],
            "verification_hash": rd["verification_hash"],
            "student_name": rd["student_name"],
            "course": rd["course"],
            "year": rd["year"],
            "overall_score": rd["overall_score"],
            "competency_status": f"{rd['overall_score']}%" if rd["overall_score"] is not None else "Not Assessed",
            "verified_skills_count": rd["verified_skills_count"],
            "verified_skills": snap.get("verified_skills", []),
            "top_career": rd["top_career"],
            "created_at": rd["created_at"],
        },
    })
