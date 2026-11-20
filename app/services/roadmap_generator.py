from datetime import datetime
from app.config import CAREER_CATALOG, LEARNING_RESOURCES, DEFAULT_RESOURCES


def generate_default_roadmap_steps(career_name, missing_skills):
    """
    Constructs an 8-stage personalized curriculum tailored to the target role,
    prioritizing the student's identified missing/unverified skills.
    """
    config = CAREER_CATALOG.get(career_name, CAREER_CATALOG["Data Analyst"])
    core = config["core_skills"]

    primary_missing = missing_skills if missing_skills else core

    s1 = primary_missing[0] if len(primary_missing) > 0 else core[0]
    s2 = primary_missing[1] if len(primary_missing) > 1 else (core[1] if len(core) > 1 else "Database Systems")
    s3 = primary_missing[2] if len(primary_missing) > 2 else (core[2] if len(core) > 2 else "Core Programming")
    s4 = primary_missing[3] if len(primary_missing) > 3 else (core[3] if len(core) > 3 else "Modern Frameworks")

    return [
        {
            "step_id": 1,
            "skill_name": s1,
            "title": f"Foundation Mastery: {s1}",
            "description": f"Study core syntax, foundational principles, and practical tooling for {s1}, then pass the technical MCQ assessment.",
            "category": "Foundations",
        },
        {
            "step_id": 2,
            "skill_name": s2,
            "title": f"Data Architecture & Querying: {s2}",
            "description": f"Practice core design patterns, workflows, and implementation exercises with {s2}.",
            "category": "Data & Backend",
        },
        {
            "step_id": 3,
            "skill_name": s3,
            "title": f"Production Engineering: {s3}",
            "description": f"Apply modular architecture, debugging, and clean engineering practices using {s3}.",
            "category": "Core Development",
        },
        {
            "step_id": 4,
            "skill_name": s4,
            "title": f"Specialized Tooling & Ecosystem: {s4}",
            "description": f"Deep-dive into industry-standard tooling, libraries, and best practices in {s4}.",
            "category": "Specialization",
        },
        {
            "step_id": 5,
            "skill_name": "",
            "title": "System Design & Quality Assurance",
            "description": "Understand testing methodologies, scalability tradeoffs, security baselines, and CI/CD pipelines.",
            "category": "Architecture",
        },
        {
            "step_id": 6,
            "skill_name": "",
            "title": "Production Capstone Portfolio Project",
            "description": f"Architect and deploy an end-to-end project showcasing verified {career_name} competencies on GitHub.",
            "category": "Portfolio",
        },
        {
            "step_id": 7,
            "skill_name": "",
            "title": "Resume Enhancement & Project Documentation",
            "description": "Craft an evidence-backed technical resume, articulate project metrics, and document architecture diagrams.",
            "category": "Career Prep",
        },
        {
            "step_id": 8,
            "skill_name": "",
            "title": "Technical Viva & Mock Interview Practice",
            "description": "Complete timed technical assessments, algorithm problem sets, and structured viva preparation.",
            "category": "Interview",
        },
    ]


def sync_user_roadmap(db_conn, user_id, career_name, missing_skills):
    """
    Ensures the user has active database records in `roadmap_progress` for the specified career.
    Preserves any existing learning statuses.
    """
    cur = db_conn.cursor()
    cur.execute(
        "SELECT step_id, status FROM roadmap_progress WHERE user_id = ? AND career_name = ?",
        (user_id, career_name),
    )
    existing_map = {r["step_id"]: r["status"] for r in cur.fetchall()}

    default_steps = generate_default_roadmap_steps(career_name, missing_skills)
    now = datetime.now().isoformat(timespec="seconds")

    for step in default_steps:
        sid = step["step_id"]
        if sid not in existing_map:
            cur.execute("""
                INSERT INTO roadmap_progress (user_id, career_name, step_id, title, description, category, status, skill_name, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'Not Started', ?, ?)
            """, (user_id, career_name, sid, step["title"], step["description"], step["category"], step.get("skill_name", ""), now))

    db_conn.commit()


def get_user_roadmap(db_conn, user_id, career_name, verified_map=None):
    """
    Retrieves the 8-step roadmap for a user, calculating learning completion metrics
    while explicitly separating Learning Status from Assessment/Proficiency Status.
    """
    cur = db_conn.cursor()
    cur.execute("""
        SELECT step_id, title, description, category, status, skill_name, updated_at
        FROM roadmap_progress
        WHERE user_id = ? AND career_name = ?
        ORDER BY step_id ASC
    """, (user_id, career_name))
    raw_rows = [dict(r) for r in cur.fetchall()]

    ver_lower = {k.lower(): v for k, v in (verified_map or {}).items()}
    rows = []
    for r in raw_rows:
        # Derive linked skill_name for legacy rows
        sname = (r.get("skill_name") or "").strip()
        if not sname and ":" in (r.get("title") or ""):
            sname = r["title"].split(":", 1)[1].strip()
        r["skill_name"] = sname

        raw_status = r.get("status") or "Not Started"
        if raw_status in ("Completed", "Learning Completed"):
            r["learning_status"] = "Learning Completed"
        elif raw_status == "In Progress":
            r["learning_status"] = "In Progress"
        else:
            r["learning_status"] = "Not Started"

        # Derive independent assessment & proficiency status for skill-linked steps
        if sname:
            v = ver_lower.get(sname.lower())
            if v and v.get("score", 0) >= 60:
                r["assessment_status"] = "Assessment Passed"
                r["proficiency_status"] = "Mentor-Verified" if v.get("verification_source") == "mentor_verified" else "Verified"
                r["verified_score"] = v.get("score")
            elif v:
                r["assessment_status"] = "Needs Improvement"
                r["proficiency_status"] = "Not Verified"
                r["verified_score"] = v.get("score")
            elif r["learning_status"] == "Learning Completed":
                r["assessment_status"] = "Assessment Pending"
                r["proficiency_status"] = "Not Verified"
                r["verified_score"] = None
            else:
                r["assessment_status"] = "Not Assessed"
                r["proficiency_status"] = "Not Verified"
                r["verified_score"] = None
        else:
            r["assessment_status"] = None
            r["proficiency_status"] = None
            r["verified_score"] = None

        rows.append(r)

    completed_count = sum(1 for r in rows if r["learning_status"] == "Learning Completed")
    in_progress_count = sum(1 for r in rows if r["learning_status"] == "In Progress")
    total_steps = len(rows) if rows else 8
    completion_pct = round((completed_count / total_steps) * 100) if total_steps > 0 else 0

    return {
        "career_name": career_name,
        "steps": rows,
        "total_steps": total_steps,
        "completed_count": completed_count,
        "in_progress_count": in_progress_count,
        "completion_pct": completion_pct,
    }


def get_resources_for_skills(skills_list):
    """Gathers curated learning resource cards for missing/unverified skills."""
    resources = []
    seen = set()

    for s in skills_list:
        norm_s = s.strip()
        skill_res = LEARNING_RESOURCES.get(norm_s)
        if not skill_res:
            for k, val in LEARNING_RESOURCES.items():
                if k.lower() == norm_s.lower():
                    skill_res = val
                    break

        if skill_res:
            for item in skill_res:
                key = (item["name"], item["provider"])
                if key not in seen:
                    seen.add(key)
                    res_copy = dict(item)
                    res_copy["skill"] = norm_s
                    resources.append(res_copy)

    if not resources:
        for item in DEFAULT_RESOURCES:
            res_copy = dict(item)
            res_copy["skill"] = "General Engineering"
            resources.append(res_copy)

    return resources
