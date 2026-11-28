"""
AI Health Companion - Signed Callback Tokens
Section 9 of Design Spec v2.

Generates and validates tamper-proof, short-lived callback tokens:
payload format: <reminder_id>:<action>:<timestamp>:<hmac>
Protects against button replay and unauthorized state alterations.
"""

import hmac
import hashlib
import time
import os
from typing import Tuple, Optional

# Secret key loaded from environment or fallback for dev
SECRET_KEY = os.getenv("CALLBACK_SECRET_KEY", "medly-dev-secret-key-change-in-prod-v2").encode()
TOKEN_MAX_AGE_SECONDS = 86400  # 24 hours max token validity

def sign_callback_payload(reminder_id: str, action: str) -> str:
    """
    Generate signed callback payload: <reminder_id>:<action>:<timestamp>:<hmac>
    """
    ts = int(time.time())
    raw = f"{reminder_id}:{action}:{ts}".encode()
    sig = hmac.new(SECRET_KEY, raw, hashlib.sha256).hexdigest()[:16]
    return f"{reminder_id}:{action}:{ts}:{sig}"

def verify_callback_payload(payload: str) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Verify callback payload signature and expiry.
    Returns: (is_valid, reminder_id, action)
    """
    parts = payload.strip().split(":")
    if len(parts) != 4:
        return False, None, None

    reminder_id, action, ts_str, sig = parts
    try:
        ts = int(ts_str)
    except ValueError:
        return False, None, None

    # Check expiration
    now = int(time.time())
    if abs(now - ts) > TOKEN_MAX_AGE_SECONDS:
        return False, None, None  # Expired

    raw = f"{reminder_id}:{action}:{ts}".encode()
    expected_sig = hmac.new(SECRET_KEY, raw, hashlib.sha256).hexdigest()[:16]

    if hmac.compare_digest(sig, expected_sig):
        return True, reminder_id, action

    return False, None, None
