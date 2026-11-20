import unittest
import os
import tempfile
import time
from datetime import datetime, timedelta
from app import create_app
from app.db import init_db, get_direct_db
from app.services.otp_service import (
    generate_secure_otp,
    hash_otp,
    verify_otp_hash,
    issue_user_otp,
    verify_user_otp,
    get_otp_cooldown_remaining,
    OTP_VALIDITY_SECONDS,
    MAX_OTP_ATTEMPTS
)
from app.services.email_service import get_test_outbox, clear_test_outbox, send_verification_email


class OTPAuthenticationTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.temp_db_path,
            "SECRET_KEY": "test-otp-secret-key-2026"
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            init_db(self.temp_db_path)
        clear_test_outbox()

    def tearDown(self):
        clear_test_outbox()
        os.close(self.temp_db_fd)
        if os.path.exists(self.temp_db_path):
            try:
                os.remove(self.temp_db_path)
            except PermissionError:
                pass

    # 1. Test Personal Email Registration (Gmail, Outlook, Yahoo)
    def test_personal_email_registration(self):
        clear_test_outbox()
        res = self.client.post("/signup", data={
            "name": "Alex Morgan",
            "email": "alex.morgan@gmail.com",
            "password": "password123",
            "confirm_password": "password123",
            "course": "Computer Science",
            "year": "3rd Year"
        }, follow_redirects=False)

        # Redirects to /verify-otp
        self.assertEqual(res.status_code, 302)
        self.assertIn("/verify-otp", res.headers["Location"])
        self.assertIn("alex.morgan@gmail.com", res.headers["Location"])

        # Check DB: user exists but is unverified
        conn = get_direct_db(self.temp_db_path)
        user = conn.execute("SELECT * FROM users WHERE email = 'alex.morgan@gmail.com'").fetchone()
        self.assertIsNotNone(user)
        self.assertEqual(user["email_verified"], 0)
        self.assertTrue(user["otp_hash"])
        self.assertNotEqual(user["otp_hash"], "")

        # Check Email outbox
        outbox = get_test_outbox()
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0]["to"], "alex.morgan@gmail.com")
        self.assertEqual(len(outbox[0]["otp"]), 6)
        self.assertTrue(outbox[0]["otp"].isdigit())

    # 2. Test College / University Email Registration
    def test_college_email_registration(self):
        clear_test_outbox()
        res = self.client.post("/signup", data={
            "name": "Sarah Chen",
            "email": "sarah.chen@university.edu",
            "password": "password123",
            "confirm_password": "password123",
            "course": "Information Technology",
            "year": "4th Year"
        }, follow_redirects=False)

        self.assertEqual(res.status_code, 302)
        self.assertIn("/verify-otp", res.headers["Location"])

        # College emails are not automatically trusted without OTP
        conn = get_direct_db(self.temp_db_path)
        user = conn.execute("SELECT * FROM users WHERE email = 'sarah.chen@university.edu'").fetchone()
        self.assertIsNotNone(user)
        self.assertEqual(user["email_verified"], 0)

        outbox = get_test_outbox()
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0]["to"], "sarah.chen@university.edu")

    # 3. Test Invalid Email Rejection
    def test_invalid_email_format(self):
        invalid_emails = ["not-an-email", "@missing-user.com", "user@", "user space@gmail.com"]
        for bad_email in invalid_emails:
            res = self.client.post("/signup", data={
                "name": "Invalid Tester",
                "email": bad_email,
                "password": "password123",
                "confirm_password": "password123"
            }, follow_redirects=True)
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Please provide a valid personal", res.data)

    # 4. Test Duplicate Email Registration
    def test_duplicate_email_registration(self):
        # Register and verify first student
        self.client.post("/signup", data={
            "name": "Original User",
            "email": "orig@test.com",
            "password": "password123",
            "confirm_password": "password123"
        }, follow_redirects=True)

        otp = get_test_outbox()[-1]["otp"]
        self.client.post("/verify-otp", data={"email": "orig@test.com", "otp": otp}, follow_redirects=True)

        # Attempt to register again with same verified email
        res_dup = self.client.post("/signup", data={
            "name": "Duplicate Imposter",
            "email": "orig@test.com",
            "password": "password999",
            "confirm_password": "password999"
        }, follow_redirects=True)
        self.assertEqual(res_dup.status_code, 200)
        self.assertIn(b"already exists and is verified", res_dup.data)

    # 5. Test Correct OTP Verification & Account Activation
    def test_correct_otp_verification(self):
        clear_test_outbox()
        self.client.post("/signup", data={
            "name": "Verify Me",
            "email": "verify@test.edu",
            "password": "mypassword",
            "confirm_password": "mypassword"
        }, follow_redirects=True)

        otp = get_test_outbox()[-1]["otp"]

        # Submit correct OTP
        res_verify = self.client.post("/verify-otp", data={
            "email": "verify@test.edu",
            "otp": otp
        }, follow_redirects=False)

        self.assertEqual(res_verify.status_code, 302)
        self.assertIn("/login", res_verify.headers["Location"])

        # Check DB status: verified = 1, OTP hash wiped
        conn = get_direct_db(self.temp_db_path)
        user = conn.execute("SELECT email_verified, otp_hash, email_verified_at FROM users WHERE email = 'verify@test.edu'").fetchone()
        self.assertEqual(user["email_verified"], 1)
        self.assertEqual(user["otp_hash"], "")
        self.assertTrue(user["email_verified_at"])

    # 6. Test Incorrect OTP Verification & Decrementing Attempts
    def test_incorrect_otp_verification(self):
        clear_test_outbox()
        self.client.post("/signup", data={
            "name": "Wrong OTP Tester",
            "email": "wrong_otp@test.edu",
            "password": "mypassword",
            "confirm_password": "mypassword"
        }, follow_redirects=True)

        # Submit incorrect OTP
        res = self.client.post("/verify-otp", data={
            "email": "wrong_otp@test.edu",
            "otp": "000000"
        }, follow_redirects=True)

        self.assertEqual(res.status_code, 400)
        self.assertIn(b"Invalid verification code", res.data)
        self.assertIn(b"attempt(s) remaining", res.data)

        # Check attempt count incremented in DB
        conn = get_direct_db(self.temp_db_path)
        user = conn.execute("SELECT otp_attempts, email_verified FROM users WHERE email = 'wrong_otp@test.edu'").fetchone()
        self.assertEqual(user["otp_attempts"], 1)
        self.assertEqual(user["email_verified"], 0)

    # 7. Test Expired OTP
    def test_expired_otp(self):
        clear_test_outbox()
        self.client.post("/signup", data={
            "name": "Expire Student",
            "email": "expire@test.edu",
            "password": "mypassword",
            "confirm_password": "mypassword"
        }, follow_redirects=True)

        otp = get_test_outbox()[-1]["otp"]

        # Fast-forward otp_expires_at in database to 10 minutes ago
        past_time = (datetime.now() - timedelta(minutes=10)).isoformat(timespec="seconds")
        conn = get_direct_db(self.temp_db_path)
        conn.execute("UPDATE users SET otp_expires_at = ? WHERE email = 'expire@test.edu'", (past_time,))
        conn.commit()

        # Submit expired OTP
        res = self.client.post("/verify-otp", data={
            "email": "expire@test.edu",
            "otp": otp
        }, follow_redirects=True)

        self.assertEqual(res.status_code, 400)
        self.assertIn(b"expired", res.data)

    # 8. Test OTP Attempt Limits (Locking after 5 failed attempts)
    def test_otp_attempt_limits(self):
        clear_test_outbox()
        self.client.post("/signup", data={
            "name": "Brute Force Tester",
            "email": "brute@test.edu",
            "password": "mypassword",
            "confirm_password": "mypassword"
        }, follow_redirects=True)

        correct_otp = get_test_outbox()[-1]["otp"]

        # Fail 5 times
        for i in range(5):
            res = self.client.post("/verify-otp", data={
                "email": "brute@test.edu",
                "otp": f"99999{i}"
            }, follow_redirects=True)
            self.assertEqual(res.status_code, 400)

        # 6th attempt with correct OTP must now be rejected because attempts are exhausted
        res_locked = self.client.post("/verify-otp", data={
            "email": "brute@test.edu",
            "otp": correct_otp
        }, follow_redirects=True)

        self.assertEqual(res_locked.status_code, 400)
        self.assertIn(b"Maximum verification attempts exceeded", res_locked.data)

    # 9. Test Resend OTP Cooldown & Invalidation of Prior OTP
    def test_resend_otp_cooldown_and_invalidation(self):
        clear_test_outbox()
        self.client.post("/signup", data={
            "name": "Resend Tester",
            "email": "resend@test.edu",
            "password": "mypassword",
            "confirm_password": "mypassword"
        }, follow_redirects=True)

        first_otp = get_test_outbox()[-1]["otp"]

        # Attempt to resend immediately (before 60s cooldown)
        res_too_soon = self.client.post("/resend-otp", data={"email": "resend@test.edu"}, follow_redirects=True)
        self.assertEqual(res_too_soon.status_code, 429)
        self.assertIn(b"Please wait", res_too_soon.data)

        # Fast-forward cooldown in DB
        past_cooldown = (datetime.now() - timedelta(seconds=70)).isoformat(timespec="seconds")
        conn = get_direct_db(self.temp_db_path)
        conn.execute("UPDATE users SET otp_resend_after = ? WHERE email = 'resend@test.edu'", (past_cooldown,))
        conn.commit()

        # Resend OTP now succeeds
        res_resend = self.client.post("/resend-otp", data={"email": "resend@test.edu"}, follow_redirects=True)
        self.assertEqual(res_resend.status_code, 200)
        self.assertIn(b"fresh 6-digit verification code has been dispatched", res_resend.data)

        # Fresh OTP is generated
        second_otp = get_test_outbox()[-1]["otp"]

        # Former OTP is now invalid (invalidation of previously issued OTPs)
        res_old = self.client.post("/verify-otp", data={
            "email": "resend@test.edu",
            "otp": first_otp
        }, follow_redirects=True)
        self.assertEqual(res_old.status_code, 400)
        self.assertIn(b"Invalid verification code", res_old.data)

        # New OTP succeeds
        res_new = self.client.post("/verify-otp", data={
            "email": "resend@test.edu",
            "otp": second_otp
        }, follow_redirects=False)
        self.assertEqual(res_new.status_code, 302)

    # 10. Test Unverified Login Rejection
    def test_unverified_login_rejected(self):
        clear_test_outbox()
        self.client.post("/signup", data={
            "name": "Unverified Student",
            "email": "unverified@test.edu",
            "password": "password123",
            "confirm_password": "password123"
        }, follow_redirects=True)

        # Try to log in directly without verifying OTP
        res_login = self.client.post("/login", data={
            "email": "unverified@test.edu",
            "password": "password123"
        }, follow_redirects=False)

        # Redirects to /verify-otp with unverified flag
        self.assertEqual(res_login.status_code, 302)
        self.assertIn("/verify-otp", res_login.headers["Location"])

        # Dashboard remains inaccessible
        res_dash = self.client.get("/dashboard")
        self.assertEqual(res_dash.status_code, 302)

    # 11. Test Verified Login Success
    def test_verified_login_success(self):
        clear_test_outbox()
        self.client.post("/signup", data={
            "name": "Verified Student",
            "email": "verified@test.edu",
            "password": "password123",
            "confirm_password": "password123"
        }, follow_redirects=True)

        otp = get_test_outbox()[-1]["otp"]
        self.client.post("/verify-otp", data={"email": "verified@test.edu", "otp": otp}, follow_redirects=True)

        # Login now succeeds
        res_login = self.client.post("/login", data={
            "email": "verified@test.edu",
            "password": "password123"
        }, follow_redirects=True)

        self.assertEqual(res_login.status_code, 200)
        self.assertIn(b"Welcome back, Verified Student", res_login.data)

    # 12. Test Security: Plaintext OTP and Hash Never Leaked
    def test_otp_security_and_non_exposure(self):
        clear_test_outbox()
        res_signup = self.client.post("/signup", data={
            "name": "Security Student",
            "email": "sec@test.edu",
            "password": "password123",
            "confirm_password": "password123"
        }, follow_redirects=True)

        otp = get_test_outbox()[-1]["otp"]
        # OTP is not in HTML response of signup or verify page
        self.assertNotIn(otp.encode(), res_signup.data)

        conn = get_direct_db(self.temp_db_path)
        user = conn.execute("SELECT otp_hash FROM users WHERE email = 'sec@test.edu'").fetchone()
        stored_hash = user["otp_hash"]
        self.assertNotIn(stored_hash.encode(), res_signup.data)

    # 13. Test Multiple Users & Data Isolation
    def test_multi_user_isolation(self):
        clear_test_outbox()
        # Register User A
        self.client.post("/signup", data={
            "name": "User Alpha",
            "email": "alpha@test.edu",
            "password": "password123",
            "confirm_password": "password123"
        }, follow_redirects=True)
        otp_a = get_test_outbox()[-1]["otp"]

        # Register User B
        self.client.post("/signup", data={
            "name": "User Beta",
            "email": "beta@test.edu",
            "password": "password123",
            "confirm_password": "password123"
        }, follow_redirects=True)
        otp_b = get_test_outbox()[-1]["otp"]

        # Attempt to use User A's OTP for User B
        res_cross = self.client.post("/verify-otp", data={
            "email": "beta@test.edu",
            "otp": otp_a
        }, follow_redirects=True)

        self.assertEqual(res_cross.status_code, 400)
        self.assertIn(b"Invalid verification code", res_cross.data)


if __name__ == "__main__":
    unittest.main()
