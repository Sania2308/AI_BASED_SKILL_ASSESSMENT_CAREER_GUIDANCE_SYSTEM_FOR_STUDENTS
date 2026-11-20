"""
SkillGuide Cryptographic OTP (One-Time Password) Service:
- Cryptographically secure 6-digit random code generation (via `secrets`)
- Salted SHA-256 hashing (never store plaintext OTP in database or logs)
- Timing-attack resistant verification (via `hmac.compare_digest`)
- Expiration enforcement (5 minutes / 300 seconds)
- Resend cooldown enforcement (60 seconds)
- Brute-force protection (maximum 5 incorrect verification attempts)
"""

import hmac
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional, Tuple, Dict, Any

# Constants
OTP_VALIDITY_SECONDS = 300     # 5 minutes
RESEND_COOLDOWN_SECONDS = 60   # 60 seconds
MAX_OTP_ATTEMPTS = 5           # Max 5 incorrect attempts before locking


def generate_secure_otp() -> str:
    """
    Generates a cryptographically secure 6-digit numeric OTP code.
    Range: '000000' to '999999'.
    """
    code_int = secrets.randbelow(1_000_000)
    return f"{code_int:06d}"


def hash_otp(email: str, otp: str, secret_key: str = "") -> str:
    """
    Computes a deterministic, salted SHA-256 hash of the OTP tied to the student's email
    and application secret key. Plaintext OTPs are NEVER persisted in the database.
    """
    normalized_email = email.strip().lower()
    clean_otp = str(otp).strip()
    salt = secret_key or "skillguide-otp-default-salt-2026"
    payload = f"{normalized_email}:{clean_otp}:{salt}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verify_otp_hash(stored_hash: str, email: str, entered_otp: str, secret_key: str = "") -> bool:
    """
    Validates entered OTP against stored hash using constant-time comparison to defeat timing attacks.
    """
    if not stored_hash or not entered_otp:
        return False
    computed_hash = hash_otp(email, entered_otp, secret_key)
    return hmac.compare_digest(stored_hash, computed_hash)


def issue_user_otp(db_conn, user_id: int, email: str, secret_key: str = "", force: bool = False) -> Tuple[Optional[str], Optional[str]]:
    """
    Issues a fresh 6-digit OTP for a user:
    - Enforces 60-second resend cooldown (unless force=True).
    - Invalidates any previous OTP.
    - Sets 5-minute expiry timestamp.
    - Resets attempt counter to 0.
    - Persists hash to database.
    
    Returns: (plaintext_otp, error_message).
    Plaintext OTP is ONLY returned to be immediately handed to the email dispatcher.
    """
    cur = db_conn.cursor()
    now = datetime.now()

    # Check existing user record
    cur.execute("SELECT otp_resend_after, otp_expires_at, email_verified FROM users WHERE id = ?", (user_id,))
    user = cur.fetchone()
    if not user:
        return None, "User account not found."

    if user["email_verified"]:
        return None, "Account is already verified. Please sign in."

    # Check resend cooldown
    if not force and user["otp_resend_after"]:
        try:
            resend_after = datetime.fromisoformat(user["otp_resend_after"])
            if now < resend_after:
                seconds_remaining = max(1, int((resend_after - now).total_seconds()))
                return None, f"Please wait {seconds_remaining} seconds before requesting a new verification code."
        except (ValueError, TypeError):
            pass

    # Generate fresh OTP
    plaintext_otp = generate_secure_otp()
    computed_hash = hash_otp(email, plaintext_otp, secret_key)

    expires_at = (now + timedelta(seconds=OTP_VALIDITY_SECONDS)).isoformat(timespec="seconds")
    resend_after = (now + timedelta(seconds=RESEND_COOLDOWN_SECONDS)).isoformat(timespec="seconds")

    cur.execute("""
        UPDATE users
        SET otp_hash = ?,
            otp_expires_at = ?,
            otp_attempts = 0,
            otp_resend_after = ?
        WHERE id = ?
    """, (computed_hash, expires_at, resend_after, user_id))
    db_conn.commit()

    return plaintext_otp, None


def verify_user_otp(db_conn, email: str, entered_otp: str, secret_key: str = "") -> Tuple[bool, str]:
    """
    Verifies the student's entered OTP against the database:
    - Checks whether account is already verified.
    - Enforces maximum 5 attempts lock.
    - Enforces 5-minute expiry.
    - Performs constant-time hash comparison.
    - On success: marks `email_verified = 1`, clears OTP record, and sets `email_verified_at`.
    - On failure: increments `otp_attempts` and returns remaining attempts.
    
    Returns: (is_success, status_message)
    """
    normalized_email = email.strip().lower()
    clean_otp = str(entered_otp).strip()

    if not clean_otp or len(clean_otp) != 6 or not clean_otp.isdigit():
        return False, "Please enter a valid 6-digit verification code."

    cur = db_conn.cursor()
    cur.execute("""
        SELECT id, name, otp_hash, otp_expires_at, otp_attempts, email_verified
        FROM users
        WHERE email = ?
    """, (normalized_email,))
    user = cur.fetchone()

    if not user:
        return False, "No registration found for this email address."

    if user["email_verified"]:
        return True, "Your email is already verified. Please sign in."

    now = datetime.now()

    # 1. Check attempt limit
    attempts = user["otp_attempts"] or 0
    if attempts >= MAX_OTP_ATTEMPTS:
        return False, "Maximum verification attempts exceeded (5/5). Please request a new verification code."

    # 2. Check expiration
    expires_at_str = user["otp_expires_at"] or ""
    if not expires_at_str:
        return False, "No active verification code found. Please request a new OTP."

    try:
        expires_at = datetime.fromisoformat(expires_at_str)
        if now > expires_at:
            return False, "Your verification code has expired. Please request a new OTP."
    except (ValueError, TypeError):
        return False, "Invalid OTP timestamp. Please request a new code."

    # 3. Constant-time hash comparison
    stored_hash = user["otp_hash"] or ""
    if not verify_otp_hash(stored_hash, normalized_email, clean_otp, secret_key):
        new_attempts = attempts + 1
        cur.execute("UPDATE users SET otp_attempts = ? WHERE id = ?", (new_attempts, user["id"]))
        db_conn.commit()

        remaining = MAX_OTP_ATTEMPTS - new_attempts
        if remaining <= 0:
            return False, "Invalid verification code. Maximum attempts exceeded. Please request a new code."
        return False, f"Invalid verification code. You have {remaining} attempt(s) remaining."

    # 4. OTP is correct! Mark verified and wipe OTP credentials
    now_str = now.isoformat(timespec="seconds")
    cur.execute("""
        UPDATE users
        SET email_verified = 1,
            email_verified_at = ?,
            otp_hash = '',
            otp_expires_at = '',
            otp_attempts = 0,
            otp_resend_after = ''
        WHERE id = ?
    """, (now_str, user["id"]))
    db_conn.commit()

    return True, "Email verified successfully! You may now sign in."


def get_otp_cooldown_remaining(db_conn, email: str) -> int:
    """
    Returns seconds remaining on the resend cooldown for the given email (0 if cooldown has passed).
    """
    cur = db_conn.cursor()
    cur.execute("SELECT otp_resend_after FROM users WHERE email = ?", (email.strip().lower(),))
    row = cur.fetchone()
    if not row or not row["otp_resend_after"]:
        return 0

    try:
        resend_after = datetime.fromisoformat(row["otp_resend_after"])
        now = datetime.now()
        if now < resend_after:
            return max(0, int((resend_after - now).total_seconds()))
    except (ValueError, TypeError):
        pass
    return 0
