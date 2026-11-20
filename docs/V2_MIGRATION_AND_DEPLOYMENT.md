# SkillGuide v2.0 — Database Migration & Deployment Guide

## 1. Safe Supabase PostgreSQL Migration Instructions

All v2.0 database changes are strictly **additive and idempotent** (`CREATE TABLE IF NOT EXISTS` and `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`). Existing student accounts, assessments, roadmaps, achievements, and swap requests are preserved without dropping tables or deleting rows.

### Option A: Apply via Supabase SQL Editor (Recommended before Vercel deploy)
1. Open your Supabase project dashboard → **SQL Editor** → **New query**.
2. Paste and execute the contents of [`migrations/supabase_migration_v2.sql`](../migrations/supabase_migration_v2.sql).
3. Verify the query succeeds with zero errors.
4. On the next Flask startup (or Vercel cold start), `init_db()` automatically and idempotently seeds:
   - `technical_skills` (15 default technical skills)
   - `technical_questions` (200 MCQs with explanations, topics, and difficulty levels)
   - `competency_questions` (30 scenario-based 5-domain MCQs, 6 per domain)
   Existing skills or admin-edited questions are never overwritten.

### Option B: Fresh Supabase Project Setup
Run the complete [`supabase_schema.sql`](../supabase_schema.sql) once in Supabase SQL Editor.

### Supabase Row Level Security (RLS) Notes
SkillGuide connects to Supabase PostgreSQL through Flask's server-side `DATABASE_URL` (direct or transaction pooler) using a server role, and enforces authentication, session ownership, and admin RBAC in the Flask backend.
If you enable RLS on tables for Supabase PostgREST/Data API exposure:
- Disable anonymous (`anon`) PostgREST access to `users`, `technical_questions`, `competency_questions`, `assessment_attempts`, `assessment_attempt_questions`, `competency_assessments`, `skill_swap_requests`, and `report_verifications` so neither student PII nor correct MCQ answers are ever readable via Supabase client keys.
- Never expose `DATABASE_URL`, `SECRET_KEY`, or `service_role` keys in client-side JS or Git commits.

---

## 2. Environment Variables (Vercel & Local)

Configure these in **Vercel → Project → Settings → Environment Variables** (never commit real values to Git):

| Variable | Required in Prod | Description |
|---|---|---|
| `DATABASE_URL` | **Yes** | Supabase PostgreSQL URI (`postgresql://...`, SSL `require` applied automatically) |
| `SECRET_KEY` | **Yes** | Cryptographically random 32+ character string for Flask session signing & CSRF tokens |
| `APP_ENV` | **Yes** | Set to `production` on Vercel (enables `SESSION_COOKIE_SECURE` and disables SQLite fallback) |
| `ADMIN_EMAIL` | Optional | Initial admin account email if no admin exists yet (default: `admin@skillguide.edu`) |
| `ADMIN_INITIAL_PASSWORD` | Optional | Initial admin password for first-time seeding only (set a strong password in production) |

---

## 3. Running Locally

```powershell
# 1. Activate virtual environment
.\.venv\Scripts\Activate.ps1

# 2. Install/verify dependencies
pip install -r requirements.txt

# 3. Run the Flask development server (uses local SQLite if DATABASE_URL is unset)
python run.py

# 4. Run the full automated test suite
python -m unittest discover -s tests -p "test_*.py" -v
```

Open `http://127.0.0.1:5000` in your browser.

---

## 4. Deploying to Vercel

1. Ensure static files in `static/` and `public/static/` are synchronized (already synced in this update).
2. Confirm `vercel.json` and `api/index.py` are intact (preserved unchanged).
3. Run `migrations/supabase_migration_v2.sql` in Supabase SQL Editor.
4. Confirm `DATABASE_URL`, `SECRET_KEY`, and `APP_ENV=production` are set in Vercel Environment Variables.
5. Push your branch to GitHub (connected to Vercel) or run `vercel --prod` from the project root.
6. After deploy, verify:
   - `GET https://<your-app>.vercel.app/health` returns `{"status": "ok", "database": "connected"}`
   - `GET https://<your-app>.vercel.app/api/skills` returns all active technical skills
   - Static assets (`/static/app.js`, `/static/charts.js`, `/static/style.css`) load with HTTP 200.

---

## 5. Practical Anti-Cheating Controls & Honest Limitations

SkillGuide implements practical layered server-side controls for online MCQs:
- Correct answers and explanations are **never sent** to the browser prior to submission.
- Questions are randomized per attempt with **unseen-question prioritization** and transparent notice when a question pool is exhausted.
- Answer options (A–D) are **shuffled independently per question** on each attempt.
- Attempt ownership, duplicate-submission rejection (`409`), server-side countdown expiry (`410`), and daily/retest limits (`429`) are enforced authoritatively on the backend.
- **Limitation:** Like all unproctored browser-based online tests, this cannot prevent off-screen external lookup or third-party assistance. For high-stakes grading, pair MCQ verification with live faculty viva or proctored labs.
