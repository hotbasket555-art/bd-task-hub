
import os
import json
import time
import hmac
import hashlib
import base64


def get_secret_key():
    key = os.getenv("SECRET_KEY")

    if not key or len(key) < 32:
        raise ValueError(
            "SECRET_KEY must be at least 32 characters"
        )

    return key.encode()


def create_access_token(user_id: int):
    payload = {
        "user_id": user_id,
        "exp": int(time.time()) + 86400
    }

    payload_bytes = json.dumps(
        payload,
        separators=(",", ":")
    ).encode()

    encoded_payload = base64.urlsafe_b64encode(
        payload_bytes
    ).decode().rstrip("=")

    signature = hmac.new(
        get_secret_key(),
        encoded_payload.encode(),
        hashlib.sha256
    ).hexdigest()

    return f"{encoded_payload}.{signature}"


def verify_access_token(token: str):
    try:
        encoded_payload, received_signature = token.split(".")

        expected_signature = hmac.new(
            get_secret_key(),
            encoded_payload.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            received_signature,
            expected_signature
        ):
            return None

        padding = "=" * (-len(encoded_payload) % 4)

        payload_bytes = base64.urlsafe_b64decode(
            encoded_payload + padding
        )

        payload = json.loads(payload_bytes)

        if int(payload.get("exp", 0)) <= int(time.time()):
            return None

        user_id = payload.get("user_id")

        if not isinstance(user_id, int) or user_id <= 0:
            return None

        return user_id

    except (
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError
    ):
        return None
