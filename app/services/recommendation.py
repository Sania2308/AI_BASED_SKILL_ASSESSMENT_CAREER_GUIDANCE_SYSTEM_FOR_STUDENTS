from app.config import CAREER_CATALOG


def _extract_roadmap_skill_status(roadmap_steps):
    """
    Maps normalized skill name -> learning status from roadmap steps.
    Distinguishes learning activity completion from verified proficiency.
    """
    status_map = {}
    if not roadmap_steps:
        return status_map
    for st in roadmap_steps:
        sname = (st.get("skill_name") or "").strip()
        if not sname:
            title = st.get("title", "")
            if ":" in title:
                sname = title.split(":", 1)[1].strip()
        if sname:
            raw_st = st.get("status", "Not Started")
            if raw_st in ("Completed", "Learning Completed"):
                status_map[sname.lower()] = "Learning Completed"
            elif raw_st == "In Progress":
                status_map[sname.lower()] = "In Progress"
            else:
                status_map[sname.lower()] = "Not Started"
    return status_map


def calculate_career_matches(extracted_skills, verified_skill_map, overall_assessment, preferred_career=None, extracted_meta=None):
    """
    Explainable AI Career Recommendation Engine with Progressive Gating:

    STATE 1 — New Student (No resume + no assessment):
      Career recommendation = Not Available. Returns empty list.

    STATE 2 — Resume / Self-Reported Skills Only:
      Career recommendations = 'Preliminary Career Match', clearly marked unverified.

    STATE 3 — Overall 5-Domain Competency Assessment (+ optional skills):
      Career recommendations = 'Career Match'.

    STATE 4 — Verified Technical Assessment (+ competency / skills):
      Career recommendations = 'Verified Career Readiness'.

    Verified skills receive full weight; resume-extracted skills receive moderate
    unverified weight; self-reported pasted skills receive reduced unverified weight
    so manually typing fake skills cannot inflate verified readiness.
    """
    has_resume = bool(extracted_skills)
    has_overall = bool(
        overall_assessment
        and any(
            overall_assessment.get(k, 0) > 0
            for k in ["overall", "technical", "problem_solving", "communication", "domain_knowledge", "learning_ability"]
        )
    )
    passed_verified_map = {
        k: v for k, v in (verified_skill_map or {}).items()
        if v.get("score", 0) >= 60
    }
    has_technical = bool(passed_verified_map) or bool(verified_skill_map)

    if not has_resume and not has_overall and not has_technical:
        return []

    if passed_verified_map and (has_overall or has_resume):
        state_code = "STATE_4_VERIFIED"
        state_label = "Verified Career Readiness"
        state_badge = "success"
    elif passed_verified_map:
        state_code = "STATE_4_VERIFIED"
        state_label = "Verified Career Readiness"
        state_badge = "success"
    elif has_overall:
        state_code = "STATE_3_CAREER_MATCH"
        state_label = "Career Match"
        state_badge = "primary"
    else:
        state_code = "STATE_2_PRELIMINARY"
        state_label = "Preliminary Career Match"
        state_badge = "info"

    extracted_lower = {s.lower() for s in (extracted_skills or [])}
    verified_lower = {k.lower(): v for k, v in (verified_skill_map or {}).items()}
    meta_lower = {k.lower(): v for k, v in (extracted_meta or {}).items()}

    cat_scores = {
        "Technical Skills": overall_assessment.get("technical", 0) if has_overall else 0,
        "Problem Solving": overall_assessment.get("problem_solving", 0) if has_overall else 0,
        "Communication": overall_assessment.get("communication", 0) if has_overall else 0,
        "Domain Knowledge": overall_assessment.get("domain_knowledge", 0) if has_overall else 0,
        "Learning Ability": overall_assessment.get("learning_ability", 0) if has_overall else 0,
    }

    results = []

    for role_name, config in CAREER_CATALOG.items():
        core_skills = config["core_skills"]
        total_core = len(core_skills)
        matched_skills = []
        verified_core = []
        unverified_core = []
        needs_improvement_skills = []
        missing_skills = []
        weighted_points = 0.0

        for s in core_skills:
            s_low = s.lower()
            if s_low in verified_lower:
                ver = verified_lower[s_low]
                score = ver.get("score", 0)
                level = ver.get("level", "Intermediate")
                v_src = "Mentor-Verified" if ver.get("verification_source") == "mentor_verified" else "Assessment-Verified"
                if score >= 70:
                    weighted_points += 1.0
                    matched_skills.append(f"{s} ({v_src}: {level})")
                    verified_core.append(s)
                elif score >= 60:
                    weighted_points += 0.80
                    matched_skills.append(f"{s} ({v_src}: {score}%)")
                    verified_core.append(s)
                else:
                    weighted_points += 0.35
                    needs_improvement_skills.append(f"{s} (Needs Improvement: {score}%)")
            elif s_low in extracted_lower:
                src = (meta_lower.get(s_low) or {}).get("source", "file_upload")
                if src == "text":
                    weighted_points += 0.30
                    needs_improvement_skills.append(f"{s} (Self-Reported, Unverified)")
                else:
                    weighted_points += 0.45
                    needs_improvement_skills.append(f"{s} (Resume-Extracted, Unverified)")
                unverified_core.append(s)
            else:
                missing_skills.append(s)

        skill_ratio = (weighted_points / total_core) if total_core > 0 else 0.0

        ideal_domains = config.get("ideal_strengths", ["Technical Skills"])
        domain_avg = (sum(cat_scores.get(d, 0) for d in ideal_domains) / len(ideal_domains)) if has_overall else 0.0

        min_tech = config.get("recommended_min_technical", 60)
        max_verified_score = max([v.get("score", 0) for v in (verified_skill_map or {}).values()] or [0])
        actual_tech = max(cat_scores.get("Technical Skills", 0), max_verified_score)
        tech_factor = (min(1.0, actual_tech / max(min_tech, 1))) if (has_overall or has_technical) else 0.0

        if state_code == "STATE_2_PRELIMINARY":
            detected_core_count = sum(1 for s in core_skills if s.lower() in extracted_lower)
            composite_score = (detected_core_count / total_core) * 100 if total_core > 0 else 0.0
        elif state_code == "STATE_3_CAREER_MATCH":
            if has_resume:
                composite_score = (0.50 * (skill_ratio * 100)) + (0.35 * domain_avg) + (0.15 * (tech_factor * 100))
            else:
                composite_score = (0.70 * domain_avg) + (0.30 * (tech_factor * 100))
        else:
            composite_score = (0.60 * (skill_ratio * 100)) + (0.30 * domain_avg) + (0.10 * (tech_factor * 100))

        if preferred_career and preferred_career.lower() == role_name.lower():
            composite_score = min(99, composite_score + 3)

        match_pct = round(min(99, max(0, composite_score)))

        if state_code == "STATE_2_PRELIMINARY":
            if match_pct >= 60:
                readiness, readiness_badge = "High Preliminary Match", "info"
            elif match_pct >= 25:
                readiness, readiness_badge = "Preliminary Match", "info"
            elif match_pct > 0:
                readiness, readiness_badge = "Low Preliminary Match", "secondary"
            else:
                readiness, readiness_badge = "No Matching Skills", "secondary"
        elif state_code == "STATE_3_CAREER_MATCH":
            if match_pct >= 75:
                readiness, readiness_badge = "Strong Career Match", "primary"
            elif match_pct >= 55:
                readiness, readiness_badge = "Good Career Match", "primary"
            elif match_pct >= 35:
                readiness, readiness_badge = "Developing Match", "warning"
            else:
                readiness, readiness_badge = "Exploratory Match", "secondary"
        else:
            if match_pct >= 80:
                readiness, readiness_badge = "Role Ready", "success"
            elif match_pct >= 65:
                readiness, readiness_badge = "Verified Near Ready", "success"
            elif match_pct >= 45:
                readiness, readiness_badge = "Developing Competency", "warning"
            else:
                readiness, readiness_badge = "Early Exploration", "secondary"

        detected_matching = [s for s in core_skills if s.lower() in extracted_lower]

        if state_code == "STATE_2_PRELIMINARY":
            if detected_matching:
                reason = f"Preliminary match based on {len(detected_matching)} unverified skill(s) ({', '.join(detected_matching[:3])}). Complete the 5-domain MCQ and technical skill tests to verify readiness."
            else:
                reason = "No matching skills identified for this track yet. Complete assessments to evaluate aptitude."
        elif state_code == "STATE_3_CAREER_MATCH":
            parts = []
            if detected_matching:
                parts.append(f"unverified claimed skills ({', '.join(detected_matching[:3])})")
            if domain_avg > 0:
                parts.append(f"{domain_avg:.0f}% competency alignment across {', '.join(ideal_domains)}")
            reason = f"Career match derived from {' and '.join(parts)}. Pass technical skill assessments to verify proficiency."
        else:
            parts = []
            if verified_core:
                parts.append(f"verified proficiency in {', '.join(verified_core[:3])}")
            elif detected_matching:
                parts.append(f"unverified claimed skills in {', '.join(detected_matching[:3])}")
            if domain_avg > 0:
                parts.append(f"{domain_avg:.0f}% domain alignment in {', '.join(ideal_domains)}")
            if missing_skills:
                parts.append(f"bridging {', '.join(missing_skills[:2])} will strengthen role readiness")
            reason = " & ".join(parts).capitalize() if parts else "Evaluated using verified technical assessments and domain competency scores."

        results.append({
            "name": role_name,
            "category": config["category"],
            "icon": config["icon"],
            "description": config["description"],
            "match": match_pct,
            "readiness": readiness,
            "readiness_badge": readiness_badge,
            "state_label": state_label,
            "state_code": state_code,
            "matching_skills": matched_skills if matched_skills else detected_matching,
            "verified_core_skills": verified_core,
            "unverified_core_skills": unverified_core,
            "needs_improvement": needs_improvement_skills,
            "missing_skills": missing_skills,
            "core_skills": core_skills,
            "reason": reason,
            "is_target": bool(preferred_career and preferred_career.lower() == role_name.lower()),
        })

    results.sort(key=lambda x: x["match"], reverse=True)
    return results


def perform_skill_gap_analysis(selected_career_name, extracted_skills, verified_skill_map, extracted_meta=None, roadmap_steps=None):
    """
    Single-source-of-truth gap analysis for a chosen career target.
    Separates Learning Status from Assessment Status and Verified Proficiency Status
    so completed learning activities never contradict missing/unverified skills.
    """
    config = CAREER_CATALOG.get(selected_career_name)
    if not config:
        selected_career_name = "Data Analyst"
        config = CAREER_CATALOG["Data Analyst"]

    core_skills = config["core_skills"]
    extracted_lower = {s.lower() for s in (extracted_skills or [])}
    verified_lower = {k.lower(): v for k, v in (verified_skill_map or {}).items()}
    meta_lower = {k.lower(): v for k, v in (extracted_meta or {}).items()}
    learning_map = _extract_roadmap_skill_status(roadmap_steps)

    already_have = []
    needs_improvement = []
    unverified_claimed = []
    missing = []
    unified_matrix = []

    for s in core_skills:
        s_low = s.lower()
        learn_status = learning_map.get(s_low, "Not Started")

        if s_low in verified_lower:
            ver = verified_lower[s_low]
            score = ver.get("score", 0)
            level = ver.get("level", "Intermediate")
            v_src = ver.get("verification_source", "assessment_verified")
            prof_label = "Mentor-Verified" if v_src == "mentor_verified" else "Verified"

            if score >= 60:
                entry = {
                    "skill": s,
                    "level": level,
                    "score": score,
                    "learning_status": learn_status,
                    "assessment_status": "Assessment Passed",
                    "proficiency_status": prof_label,
                    "status": f"{prof_label} ({level} • {score}%)",
                    "bucket": "verified",
                }
                if score >= 70:
                    already_have.append(entry)
                else:
                    already_have.append(entry)
                unified_matrix.append(entry)
            else:
                entry = {
                    "skill": s,
                    "level": "Needs Improvement",
                    "score": score,
                    "learning_status": learn_status,
                    "assessment_status": "Needs Improvement",
                    "proficiency_status": "Not Verified",
                    "status": f"Assessed ({score}% — Needs Improvement)",
                    "bucket": "needs_improvement",
                }
                needs_improvement.append(entry)
                unified_matrix.append(entry)

        elif s_low in extracted_lower:
            src = (meta_lower.get(s_low) or {}).get("source", "file_upload")
            claim_label = "Self-Reported (Unverified)" if src == "text" else "Resume-Extracted (Unverified)"
            assess_st = "Assessment Pending" if learn_status == "Learning Completed" else "Not Assessed"
            entry = {
                "skill": s,
                "level": "Unverified",
                "score": None,
                "learning_status": learn_status,
                "assessment_status": assess_st,
                "proficiency_status": "Not Verified",
                "status": claim_label,
                "bucket": "unverified_claimed",
            }
            needs_improvement.append(entry)
            unverified_claimed.append(entry)
            unified_matrix.append(entry)

        else:
            assess_st = "Assessment Pending" if learn_status == "Learning Completed" else "Not Assessed"
            entry = {
                "skill": s,
                "level": "None",
                "score": None,
                "learning_status": learn_status,
                "assessment_status": assess_st,
                "proficiency_status": "Not Verified",
                "status": "Learning Completed — Assessment Pending" if learn_status == "Learning Completed" else "Missing Core Skill",
                "bucket": "missing",
            }
            missing.append(entry)
            unified_matrix.append(entry)

    total = len(core_skills)
    verified_count = len(already_have)
    partial_count = len(needs_improvement)
    readiness_pct = round(((verified_count * 1.0 + partial_count * 0.4) / max(total, 1)) * 100)

    return {
        "career_name": selected_career_name,
        "description": config["description"],
        "readiness_pct": readiness_pct,
        "already_have": already_have,
        "needs_improvement": needs_improvement,
        "unverified_claimed": unverified_claimed,
        "missing": missing,
        "unified_matrix": unified_matrix,
        "distribution": {
            "verified": len(already_have),
            "unverified_claimed": len(unverified_claimed),
            "needs_improvement": len([x for x in needs_improvement if x["bucket"] == "needs_improvement"]),
            "missing": len(missing),
        },
        "total_required": total,
    }
