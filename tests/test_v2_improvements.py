import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from app import create_app
from app.db import init_db, get_direct_db
from app.services.security import rate_limiter


class SkillGuideV2TestCase(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "SECRET_KEY": "test-v2-secret-key",
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            init_db(self.db_path)

    def tearDown(self):
        os.close(self.db_fd)
        try:
            os.unlink(self.db_path)
        except PermissionError:
            pass

    def register_and_login(self, name, email, password="password123"):
        self.client.get("/logout")
        res = self.client.post("/signup", data={
            "name": name,
            "email": email,
            "password": password,
            "confirm_password": password,
            "course": "B.Tech CSE",
            "year": "3rd Year",
        }, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        from app.services.email_service import get_test_outbox
        outbox = get_test_outbox()
        if outbox:
            self.client.post("/verify-otp", data={"email": email, "otp": outbox[-1]["otp"]}, follow_redirects=True)
        return self.client.post("/login", data={"email": email, "password": password}, follow_redirects=True)

    def login_as(self, email, password="password123"):
        self.client.get("/logout")
        res = self.client.post("/login", data={"email": email, "password": password}, follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        return res

    # =========================================================================
    # MODULE 1: TECHNICAL ASSESSMENTS, PROBLEM SKILLS, RANDOMIZATION & ADMIN CRUD
    # =========================================================================

    def test_all_five_problem_skills_load_and_render_safely(self):
        self.register_and_login("Tech Student", "tech@test.edu")

        # Test all 5 reported problem skills via new REST API AND legacy URL-encoded routes
        for skill_name in ["HTML", "C", "C++", "Machine Learning", "Data Analysis"]:
            start_res = self.client.post("/api/assessments/start", json={"skill": skill_name})
            self.assertEqual(start_res.status_code, 201, f"Failed starting {skill_name}: {start_res.data}")
            payload = start_res.get_json()
            self.assertEqual(payload["skill"], skill_name)
            self.assertEqual(payload["total_questions"], 10)
            self.assertTrue(payload["attempt_id"])

            # Verify no correct_answer or explanation is leaked before submission
            for q in payload["questions"]:
                self.assertNotIn("correct_answer", q)
                self.assertNotIn("explanation", q)
                self.assertEqual(len(q["options"]), 4)
                for opt in q["options"]:
                    self.assertTrue(opt["text"].strip(), f"Blank option in {skill_name}")

        # Verify legacy URL edge cases (C++, C%2B%2B, C  , Machine%20Learning, Data%20Analysis)
        for url_skill in ["HTML", "C", "C++", "C%2B%2B", "C  ", "cpp", "Machine%20Learning", "Data%20Analysis"]:
            res = self.client.get(f"/api/technical-questions/{url_skill}")
            self.assertEqual(res.status_code, 200, f"Legacy route failed for '{url_skill}'")
            data = res.get_json()
            self.assertEqual(data["total"], 10)

        # Verify static/app.js escapes HTML options to prevent blank HTML/C options & XSS
        with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "app.js"), "r", encoding="utf-8") as f:
            js_code = f.read()
        self.assertIn("function escapeHtml(", js_code)
        self.assertIn("${escapeHtml(opt.text)}", js_code)

    def test_assessment_page_start_buttons_and_all_15_seeded_skills(self):
        self.register_and_login("All Skills Student", "all15@test.edu")

        # 1. Rendered /assessment HTML must have valid data-* attributes and ZERO broken onclick="..."" attributes
        page_res = self.client.get("/assessment")
        self.assertEqual(page_res.status_code, 200)
        html = page_res.data.decode("utf-8")
        self.assertIn("js-start-tech-assessment", html)
        self.assertNotIn('onclick="startTechnicalAssessment(', html)
        # Verify required modal UI elements are present
        for elem_id in [
            "techAssessmentModal",
            "techAssessmentTimerBadge",
            "techQuestionCounter",
            "techProgressBar",
            "techPrevBtn",
            "techNextBtn",
            "submitTechAssessmentBtn",
        ]:
            self.assertIn(elem_id, html, f"Missing assessment UI element: {elem_id}")

        # 2. Fetch all 15 seeded skills and start an assessment by skill_id for every single one
        skills_res = self.client.get("/api/assessments/skills")
        self.assertEqual(skills_res.status_code, 200)
        skills = skills_res.get_json()["skills"]
        self.assertEqual(len(skills), 15)

        expected_names = {
            "Python", "Java", "SQL", "JavaScript", "HTML", "CSS", "C", "C++",
            "Machine Learning", "Data Analysis", "Flask", "React", "Node.js", "Git", "Docker",
        }
        self.assertEqual({s["name"] for s in skills}, expected_names)

        option_orders_seen = set()
        for sk in skills:
            self.assertIn(f'data-skill-id="{sk["id"]}"', html)
            self.assertIn(f'data-skill-name="{sk["name"]}"', html)

            start_res = self.client.post("/api/assessments/start", json={"skill_id": sk["id"]})
            self.assertEqual(start_res.status_code, 201, f"Start failed for {sk['name']}: {start_res.data}")
            payload = start_res.get_json()
            self.assertEqual(payload["skill"], sk["name"])
            self.assertEqual(payload["skill_id"], sk["id"])
            self.assertEqual(payload["total_questions"], 10)
            self.assertEqual(payload["time_limit_seconds"], 900)
            self.assertTrue(payload["expires_at"])

            # Verify no duplicate questions in attempt, 4 shuffled options, no leaked answers
            q_ids = [q["question_id"] for q in payload["questions"]]
            self.assertEqual(len(q_ids), len(set(q_ids)))
            for q in payload["questions"]:
                self.assertNotIn("correct_answer", q)
                self.assertNotIn("explanation", q)
                keys = tuple(opt["key"] for opt in q["options"])
                self.assertEqual(set(keys), {"A", "B", "C", "D"})
                option_orders_seen.add(keys)

        # Across 150 questions, option shuffling must produce multiple distinct permutations
        self.assertGreater(len(option_orders_seen), 1, "Answer options do not appear to be shuffled")

    def test_invalid_skill_ids_empty_question_bank_and_unauth(self):
        # Unauthenticated student rejected with 401
        unauth = self.client.post("/api/assessments/start", json={"skill_id": 1})
        self.assertEqual(unauth.status_code, 401)

        # Admin creates a brand-new skill with 0 questions (empty question bank)
        self.login_as("admin@skillguide.edu", "admin123")
        cr = self.client.post("/api/admin/skills", json={
            "name": "Rust",
            "category": "Programming",
            "description": "Systems programming in Rust",
            "passing_score": 60,
        })
        self.assertEqual(cr.status_code, 201)
        empty_skill_id = cr.get_json()["skill"]["id"]

        # Switch to student and test edge cases
        self.register_and_login("Edge Student", "edge@test.edu")

        # Empty question bank -> 400 with helpful error
        r_empty = self.client.post("/api/assessments/start", json={"skill_id": empty_skill_id})
        self.assertEqual(r_empty.status_code, 400)
        self.assertIn("No active assessment questions", r_empty.get_json()["error"])

        # Invalid skill IDs -> 400 with helpful error
        for bad_payload in [{"skill_id": 999999}, {"skill_id": 0}, {"skill": ""}, {}]:
            r_bad = self.client.post("/api/assessments/start", json=bad_payload)
            self.assertEqual(r_bad.status_code, 400, f"Expected 400 for {bad_payload}, got {r_bad.status_code}")
            self.assertTrue(r_bad.get_json().get("error"))

    def test_randomized_attempts_unseen_priority_scoring_and_ownership(self):
        self.register_and_login("Student One", "s1@test.edu")

        # Start Attempt 1 for Python (15 questions in pool, serve 10)
        res1 = self.client.post("/api/assessments/start", json={"skill": "Python"})
        self.assertEqual(res1.status_code, 201)
        a1 = res1.get_json()
        q_ids_1 = {q["question_id"] for q in a1["questions"]}
        self.assertEqual(len(q_ids_1), 10)
        self.assertFalse(a1["question_pool_exhausted"])

        # Fetch questions via GET endpoint
        q_res = self.client.get(f"/api/assessments/attempt/{a1['attempt_id']}/questions")
        self.assertEqual(q_res.status_code, 200)
        for q in q_res.get_json()["questions"]:
            self.assertNotIn("correct_answer", q)

        # Look up real answers in DB to simulate answering all 10 correctly
        conn = get_direct_db(self.db_path)
        correct_map = {
            str(r["id"]): r["correct_answer"]
            for r in conn.execute("SELECT id, correct_answer FROM technical_questions").fetchall()
        }
        answers_1 = {str(qid): correct_map[str(qid)] for qid in q_ids_1}

        # Submit Attempt 1
        sub1 = self.client.post(f"/api/assessments/attempt/{a1['attempt_id']}/submit", json={"answers": answers_1})
        self.assertEqual(sub1.status_code, 200)
        s1_data = sub1.get_json()
        self.assertEqual(s1_data["score"], 100)
        self.assertTrue(s1_data["passed"])
        self.assertTrue(s1_data["verification_hash"])

        # Duplicate submission must fail with 409 Conflict
        dup = self.client.post(f"/api/assessments/attempt/{a1['attempt_id']}/submit", json={"answers": answers_1})
        self.assertEqual(dup.status_code, 409)

        # Result endpoint works for owner
        res_view = self.client.get(f"/api/assessments/attempt/{a1['attempt_id']}/result")
        self.assertEqual(res_view.status_code, 200)
        self.assertEqual(res_view.get_json()["score"], 100)

        # Attempt 2 should include the 5 unseen questions first + transparently flag pool exhaustion
        res2 = self.client.post("/api/assessments/start", json={"skill": "Python"})
        self.assertEqual(res2.status_code, 201)
        a2 = res2.get_json()
        q_ids_2 = {q["question_id"] for q in a2["questions"]}
        self.assertEqual(len(q_ids_2), 10)  # No duplicates within same attempt
        self.assertTrue(a2["question_pool_exhausted"])
        self.assertEqual(a2["reused_questions_count"], 5)
        self.assertEqual(len(q_ids_2 - q_ids_1), 5)  # All 5 remaining unseen questions were served!

        # Student Two cannot access or submit Student One's attempt (403)
        self.register_and_login("Student Two", "s2@test.edu")
        self.assertEqual(self.client.get(f"/api/assessments/attempt/{a2['attempt_id']}/questions").status_code, 403)
        self.assertEqual(self.client.post(f"/api/assessments/attempt/{a2['attempt_id']}/submit", json={"answers": {}}).status_code, 403)
        self.assertEqual(self.client.get(f"/api/assessments/attempt/{a1['attempt_id']}/result").status_code, 403)

    def test_attempt_expiry_and_daily_retest_limit(self):
        self.register_and_login("Timer Student", "timer@test.edu")
        res = self.client.post("/api/assessments/start", json={"skill": "HTML"})
        attempt_id = res.get_json()["attempt_id"]

        # Force expiry in DB to verify server-side expiry rejection
        conn = get_direct_db(self.db_path)
        past = (datetime.now() - timedelta(minutes=5)).isoformat(timespec="seconds")
        conn.execute("UPDATE assessment_attempts SET expires_at = ? WHERE attempt_uuid = ?", (past, attempt_id))
        conn.commit()

        exp_res = self.client.post(f"/api/assessments/attempt/{attempt_id}/submit", json={"answers": {}})
        self.assertEqual(exp_res.status_code, 410)

        # Test daily attempt limit (5 submitted attempts in 24h -> 6th blocked with 429)
        for _ in range(5):
            r = self.client.post("/api/assessments/start", json={"skill": "CSS"})
            self.assertEqual(r.status_code, 201)
            aid = r.get_json()["attempt_id"]
            s = self.client.post(f"/api/assessments/attempt/{aid}/submit", json={"answers": {}})
            self.assertEqual(s.status_code, 200)

        blocked = self.client.post("/api/assessments/start", json={"skill": "CSS"})
        self.assertEqual(blocked.status_code, 429)

    def test_admin_dynamic_skill_and_question_crud(self):
        # Regular student blocked from admin APIs
        self.register_and_login("Regular", "reg@test.edu")
        self.assertEqual(self.client.post("/api/admin/skills", json={"name": "Kubernetes"}).status_code, 403)

        # Login as admin
        self.login_as("admin@skillguide.edu", "admin123")

        # Create dynamic skill 'Kubernetes'
        create_res = self.client.post("/api/admin/skills", json={
            "name": "Kubernetes",
            "category": "Cloud & DevOps",
            "description": "Container orchestration concepts",
            "passing_score": 60,
        })
        self.assertEqual(create_res.status_code, 201)
        skill = create_res.get_json()["skill"]
        skill_id = skill["id"]

        # Add 2 MCQs to Kubernetes dynamically
        for idx in range(1, 3):
            q_res = self.client.post("/api/admin/questions", json={
                "skill_id": skill_id,
                "question_text": f"Kubernetes Question #{idx}?",
                "option_a": "Pod",
                "option_b": "Table",
                "option_c": "CSS Grid",
                "option_d": "HTML Tag",
                "correct_answer": "A",
                "explanation": "A Pod is the smallest deployable unit in Kubernetes.",
                "difficulty": "Easy",
                "topic": "Core Objects",
            })
            self.assertEqual(q_res.status_code, 201)

        # Student can immediately take the new dynamic Kubernetes assessment (graceful handling of 2-question pool!)
        self.login_as("reg@test.edu")
        start_res = self.client.post("/api/assessments/start", json={"skill_id": skill_id})
        self.assertEqual(start_res.status_code, 201)
        data = start_res.get_json()
        self.assertEqual(data["skill"], "Kubernetes")
        self.assertEqual(data["total_questions"], 2)  # Graceful handling without repeating questions!

        # Submit all correct
        answers = {str(q["question_id"]): "A" for q in data["questions"]}
        sub_res = self.client.post(f"/api/assessments/attempt/{data['attempt_id']}/submit", json={"answers": answers})
        self.assertEqual(sub_res.status_code, 200)
        self.assertEqual(sub_res.get_json()["score"], 100)
        self.assertTrue(sub_res.get_json()["passed"])

    def test_resume_file_validation_and_skill_classification(self):
        self.register_and_login("Classifier", "cls@test.edu")

        # 1. Spoofed PDF (non-PDF magic bytes) rejected
        bad_pdf = {"resume_file": (io.BytesIO(b"MZ_FAKE_EXECUTABLE"), "spoofed.pdf")}
        r_bad = self.client.post("/api/upload-resume", data=bad_pdf, content_type="multipart/form-data")
        self.assertEqual(r_bad.status_code, 400)
        self.assertIn("Invalid PDF", r_bad.get_json()["error"])

        # 2. Valid TXT upload -> classified as resume_extracted
        good_txt = {"resume_file": (io.BytesIO(b"Experienced with Python and SQL databases."), "resume.txt")}
        r_good = self.client.post("/api/upload-resume", data=good_txt, content_type="multipart/form-data")
        self.assertEqual(r_good.status_code, 200)
        self.assertEqual(r_good.get_json()["classification"], "Resume-Extracted (Unverified)")

        # 3. Pasted text -> classified as self_reported (does NOT overwrite resume_extracted Python!)
        r_paste = self.client.post("/api/extract-text-skills", json={"text": "Python, Docker, Machine Learning"})
        self.assertEqual(r_paste.status_code, 200)
        self.assertEqual(r_paste.get_json()["classification"], "Self-Reported (Unverified)")

        conn = get_direct_db(self.db_path)
        uid = conn.execute("SELECT id FROM users WHERE email = 'cls@test.edu'").fetchone()["id"]
        rows = {
            r["skill"]: (r["source"], r["verification_status"], r["category"])
            for r in conn.execute("SELECT skill, source, verification_status, category FROM extracted_skills WHERE user_id = ?", (uid,)).fetchall()
        }
        self.assertEqual(rows["Python"][0], "file_upload")
        self.assertEqual(rows["Python"][1], "resume_extracted")
        self.assertEqual(rows["Python"][2], "Programming")  # Category bug fixed!
        self.assertEqual(rows["Docker"][0], "text")
        self.assertEqual(rows["Docker"][1], "self_reported")
        self.assertEqual(rows["Docker"][2], "Cloud & DevOps")

    # =========================================================================
    # MODULE 2: OBJECTIVE 10-QUESTION 5-DOMAIN COMPETENCY ASSESSMENT
    # =========================================================================

    def test_five_domain_objective_competency_mcq(self):
        self.register_and_login("Comp Student", "comp@test.edu")

        res = self.client.post("/api/competency/start")
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        self.assertEqual(data["total_questions"], 10)
        self.assertEqual(len(data["questions"]), 10)

        # Verify exactly 2 questions per each of the 5 domains, no answers leaked
        domain_counts = {}
        for q in data["questions"]:
            self.assertNotIn("correct_answer", q)
            self.assertEqual(len(q["options"]), 4)
            domain_counts[q["domain"]] = domain_counts.get(q["domain"], 0) + 1

        self.assertEqual(len(domain_counts), 5)
        for dom, cnt in domain_counts.items():
            self.assertEqual(cnt, 2, f"Expected 2 questions for {dom}, got {cnt}")

        # Fetch true answers from DB and answer 8/10 correctly (get both Communication wrong -> 0%, others 100%)
        conn = get_direct_db(self.db_path)
        correct_map = {
            r["id"]: r["correct_answer"]
            for r in conn.execute("SELECT id, correct_answer FROM competency_questions").fetchall()
        }
        answers = {}
        for q in data["questions"]:
            true_ans = correct_map[q["question_id"]]
            if q["domain"] == "Communication":
                wrong = next(k for k in ["A", "B", "C", "D"] if k != true_ans)
                answers[str(q["question_id"])] = wrong
            else:
                answers[str(q["question_id"])] = true_ans

        sub = self.client.post(f"/api/competency/{data['attempt_id']}/submit", json={"answers": answers})
        self.assertEqual(sub.status_code, 200)
        res_data = sub.get_json()
        self.assertEqual(res_data["overall"], 80)
        self.assertEqual(res_data["correct"], 8)
        self.assertEqual(res_data["categories"]["Technical Skills"], 100)
        self.assertEqual(res_data["categories"]["Communication"], 0)
        self.assertIn("Communication", res_data["weaknesses"])

        # Duplicate submission rejected
        dup = self.client.post(f"/api/competency/{data['attempt_id']}/submit", json={"answers": answers})
        self.assertEqual(dup.status_code, 409)

        # Verify persisted in competency_domain_scores
        uid = conn.execute("SELECT id FROM users WHERE email = 'comp@test.edu'").fetchone()["id"]
        dom_rows = conn.execute("SELECT domain, score FROM competency_domain_scores WHERE user_id = ?", (uid,)).fetchall()
        self.assertEqual(len(dom_rows), 5)

    # =========================================================================
    # MODULE 3: PEER-TO-PEER SKILL SWAP LIFECYCLE
    # =========================================================================

    def test_skill_swap_full_verified_lifecycle(self):
        # Register Tejaswini (Learner) and Ram (Mentor with verified Python)
        self.register_and_login("Tejaswini", "tejaswini@test.edu")
        self.register_and_login("Ram", "ram@test.edu")

        conn = get_direct_db(self.db_path)
        tej_id = conn.execute("SELECT id FROM users WHERE email = 'tejaswini@test.edu'").fetchone()["id"]
        ram_id = conn.execute("SELECT id FROM users WHERE email = 'ram@test.edu'").fetchone()["id"]

        # Give Ram verified Python credential
        conn.execute("""
            INSERT INTO skill_assessments (user_id, skill, score, level, correct, total, verification_source, taken_at)
            VALUES (?, 'Python', 90, 'Expert', 9, 10, 'assessment_verified', '2026-11-18T10:00:00')
        """, (ram_id,))
        conn.commit()

        # 1. Tejaswini requests to learn Python from Ram -> REQUESTED
        self.login_as("tejaswini@test.edu")
        req_res = self.client.post("/api/request-swap", json={
            "receiver_id": ram_id,
            "learn_skill": "Python",
            "teach_skill": "Peer Study Support",
            "notes": "Would love to learn Python decorators and generators",
        })
        self.assertEqual(req_res.status_code, 201)
        swap_id = req_res.get_json()["request_id"]
        self.assertEqual(req_res.get_json()["status"], "REQUESTED")

        # 2. Ram accepts -> status MUST be ACCEPTED (NOT COMPLETED!)
        self.login_as("ram@test.edu")
        acc_res = self.client.post(f"/api/swaps/{swap_id}/respond", json={"action": "accept"})
        self.assertEqual(acc_res.status_code, 200)
        self.assertEqual(acc_res.get_json()["status"], "ACCEPTED")

        # Attempting direct completion via legacy route MUST BE BLOCKED
        direct_comp = self.client.post("/api/update-swap-status", json={"request_id": swap_id, "status": "Completed"})
        self.assertEqual(direct_comp.status_code, 400)

        # Attempting approval before session & assessment MUST BE BLOCKED
        early_app = self.client.post(f"/api/swaps/{swap_id}/approve", json={})
        self.assertEqual(early_app.status_code, 400)

        # 3. Ram records and confirms teaching session -> IN_PROGRESS
        sess_res = self.client.post(f"/api/swaps/{swap_id}/session", json={
            "scheduled_date": "2026-11-18",
            "scheduled_time": "16:30",
            "teaching_notes": "Covered Python functions, dicts, generators, and OOP.",
            "confirm_completed": True,
        })
        self.assertEqual(sess_res.status_code, 200)
        self.assertEqual(sess_res.get_json()["status"], "IN_PROGRESS")

        # 4. Ram unlocks learner assessment -> ASSESSMENT_PENDING
        unlock_res = self.client.post(f"/api/swaps/{swap_id}/unlock-assessment")
        self.assertEqual(unlock_res.status_code, 200)
        self.assertEqual(unlock_res.get_json()["status"], "ASSESSMENT_PENDING")

        # 5. Tejaswini takes swap MCQ and FAILS (all wrong answers)
        self.login_as("tejaswini@test.edu")
        start_fail = self.client.post("/api/assessments/start", json={"skill": "Python", "swap_request_id": swap_id})
        self.assertEqual(start_fail.status_code, 201)
        f_data = start_fail.get_json()

        correct_map = {
            r["id"]: r["correct_answer"]
            for r in conn.execute("SELECT id, correct_answer FROM technical_questions").fetchall()
        }
        wrong_answers = {
            str(q["question_id"]): next(k for k in ["A", "B", "C", "D"] if k != correct_map[q["question_id"]])
            for q in f_data["questions"]
        }
        sub_fail = self.client.post(f"/api/assessments/attempt/{f_data['attempt_id']}/submit", json={"answers": wrong_answers})
        self.assertEqual(sub_fail.status_code, 200)
        self.assertFalse(sub_fail.get_json()["passed"])

        # Ram tries to approve FAILED assessment -> MUST BE BLOCKED (400)!
        self.login_as("ram@test.edu")
        fail_app = self.client.post(f"/api/swaps/{swap_id}/approve", json={})
        self.assertEqual(fail_app.status_code, 400)
        self.assertIn("not passed", fail_app.get_json()["error"].lower())

        # 6. Tejaswini requests retest, takes MCQ and PASSES (100%)
        self.login_as("tejaswini@test.edu")
        retest_unlock = self.client.post(f"/api/swaps/{swap_id}/unlock-assessment")
        self.assertEqual(retest_unlock.status_code, 200)
        start_pass = self.client.post("/api/assessments/start", json={"skill": "Python", "swap_request_id": swap_id})
        self.assertEqual(start_pass.status_code, 201)
        p_data = start_pass.get_json()
        right_answers = {str(q["question_id"]): correct_map[q["question_id"]] for q in p_data["questions"]}
        sub_pass = self.client.post(f"/api/assessments/attempt/{p_data['attempt_id']}/submit", json={"answers": right_answers})
        self.assertEqual(sub_pass.status_code, 200)
        self.assertTrue(sub_pass.get_json()["passed"])

        # Tejaswini (Learner) cannot self-approve -> 403
        self.assertEqual(self.client.post(f"/api/swaps/{swap_id}/approve", json={}).status_code, 403)

        # 7. Ram (Mentor) approves completion -> COMPLETED + points + Mentor-Verified!
        self.login_as("ram@test.edu")
        ok_app = self.client.post(f"/api/swaps/{swap_id}/approve", json={"review_note": "Great mastery!"})
        self.assertEqual(ok_app.status_code, 200)
        self.assertEqual(ok_app.get_json()["status"], "COMPLETED")

        # Duplicate completion approval MUST BE BLOCKED
        dup_app = self.client.post(f"/api/swaps/{swap_id}/approve", json={})
        self.assertEqual(dup_app.status_code, 400)

        # Verify audit trail recorded every stage
        hist_res = self.client.get(f"/api/swaps/{swap_id}/history")
        self.assertEqual(hist_res.status_code, 200)
        statuses = [h["to_status"] for h in hist_res.get_json()["history"]]
        for expected in ["REQUESTED", "ACCEPTED", "IN_PROGRESS", "ASSESSMENT_PENDING", "ASSESSMENT_SUBMITTED", "COMPLETED"]:
            self.assertIn(expected, statuses)

        # Verify Tejaswini's Python skill is now Mentor-Verified
        sa = conn.execute("SELECT verification_source FROM skill_assessments WHERE user_id = ? AND skill = 'Python'", (tej_id,)).fetchone()
        self.assertEqual(sa["verification_source"], "mentor_verified")

    # =========================================================================
    # MODULE 4 & 5: REPORT CONSISTENCY, CHARTS, VERIFICATION, PRIVACY & CSRF
    # =========================================================================

    def test_report_honesty_consistency_verification_and_ownership(self):
        self.register_and_login("Report Alice", "ralice@test.edu")

        # Unassessed student report must show "Not Assessed" (no fake 0% Verified Tier!)
        rep_unassessed = self.client.get("/report")
        self.assertEqual(rep_unassessed.status_code, 200)
        html_u = rep_unassessed.data.decode("utf-8")
        self.assertIn("Not Assessed", html_u)
        self.assertNotIn("Verified Tier", html_u)

        # Complete learning roadmap step for Flask WITHOUT passing Flask MCQ
        self.client.post("/api/set-career-goal", json={"career_name": "Full Stack Developer"})
        self.client.post("/api/extract-text-skills", json={"text": "HTML, CSS, JavaScript"})
        conn = get_direct_db(self.db_path)
        alice_id = conn.execute("SELECT id FROM users WHERE email = 'ralice@test.edu'").fetchone()["id"]
        conn.execute("""
            INSERT INTO roadmap_progress (user_id, career_name, step_id, title, description, category, status, skill_name, updated_at)
            VALUES (?, 'Full Stack Developer', 1, 'Foundation Mastery: Flask', 'Learn Flask', 'Foundations', 'Learning Completed', 'Flask', '2026-11-18T12:00:00')
        """, (alice_id,))
        conn.commit()

        # Report must show Flask as Learning Completed + Assessment Pending + Not Verified (zero contradiction!)
        rep_res = self.client.get("/report")
        self.assertEqual(rep_res.status_code, 200)
        html = rep_res.data.decode("utf-8")
        self.assertIn("Learning Completed", html)
        self.assertIn("Assessment Pending", html)
        self.assertIn("Not Verified", html)
        self.assertIn("VERIFIED ASSESSMENT RESULTS", html)
        self.assertIn("reportCareerBarChart", html)

        # Charts API returns real non-hardcoded values
        charts_res = self.client.get("/api/report-charts")
        self.assertEqual(charts_res.status_code, 200)
        cdata = charts_res.get_json()
        report_id = cdata["report_id"]
        self.assertTrue(report_id.startswith("SG-RPT-"))
        self.assertTrue(cdata["charts"]["has_career_data"])
        self.assertFalse(cdata["charts"]["has_domain_data"])  # Still not assessed!

        # Public report verification works and NEVER exposes student email!
        ver_api = self.client.get(f"/api/verify-report/{report_id}")
        self.assertEqual(ver_api.status_code, 200)
        vjson = ver_api.get_json()
        self.assertTrue(vjson["valid"])
        self.assertEqual(vjson["report"]["student_name"], "Report Alice")
        self.assertNotIn("ralice@test.edu", json.dumps(vjson))

        ver_page = self.client.get(f"/verify-report/{report_id}")
        self.assertEqual(ver_page.status_code, 200)
        self.assertNotIn(b"ralice@test.edu", ver_page.data)

        # Student Bob CANNOT view Alice's private report -> 403 Forbidden
        self.register_and_login("Report Bob", "rbob@test.edu")
        forbid = self.client.get(f"/report/{alice_id}")
        self.assertEqual(forbid.status_code, 403)

    def test_csrf_and_rate_limit_enforcement(self):
        # Create app with CSRF & rate limiting explicitly enabled during tests
        app_sec = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "SECRET_KEY": "csrf-sec-key",
            "CSRF_ENFORCE_IN_TESTS": True,
            "RATE_LIMIT_ENFORCE_IN_TESTS": True,
        })
        rate_limiter.reset()
        client = app_sec.test_client()

        # GET /login initializes session CSRF token
        r_get = client.get("/login")
        self.assertEqual(r_get.status_code, 200)

        # POST without CSRF token must be rejected with 403
        r_no_csrf = client.post("/login", data={"email": "admin@skillguide.edu", "password": "wrong"})
        self.assertEqual(r_no_csrf.status_code, 403)

        # Extract CSRF token from HTML form and test valid POST + rate limiting
        html = r_get.data.decode("utf-8")
        marker = 'name="csrf_token" value="'
        start = html.index(marker) + len(marker)
        token = html[start : html.index('"', start)]

        r_with_csrf = client.post("/login", data={"email": "admin@skillguide.edu", "password": "wrong", "csrf_token": token})
        self.assertEqual(r_with_csrf.status_code, 200)  # Re-renders login with invalid password error (NOT 403)

        # Hit login rate limit (15 attempts in 300s)
        got_429 = False
        for _ in range(16):
            rr = client.post("/login", data={"email": "admin@skillguide.edu", "password": "wrong", "csrf_token": token})
            if rr.status_code == 429:
                got_429 = True
                break
        self.assertTrue(got_429, "Expected HTTP 429 Too Many Requests after repeated failed logins")


if __name__ == "__main__":
    unittest.main()
