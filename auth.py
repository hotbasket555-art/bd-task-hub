
import os
import hmac
import hashlib
import json
import time
from urllib.parse import parse_qsl


def verify_telegram_init_data(init_data: str):
    bot_token = os.getenv("BOT_TOKEN")

    if not bot_token:
        raise ValueError("BOT_TOKEN is not configured")

    if not init_data:
        return None

    try:
        parsed_data = dict(
            parse_qsl(init_data, keep_blank_values=True)
        )

        received_hash = parsed_data.pop("hash", None)

        if not received_hash:
            return None

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(parsed_data.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            bot_token.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            calculated_hash,
            received_hash
        ):
            return None

        auth_date = int(parsed_data.get("auth_date", 0))

        if auth_date <= 0:
            return None

        if time.time() - auth_date > 3600:
            return None

        user_data = parsed_data.get("user")

        if not user_data:
            return None

        user = json.loads(user_data)

        if not user.get("id"):
            return None

        user["_start_param"] = parsed_data.get("start_param")

        return user

    except (ValueError, TypeError, json.JSONDecodeError):
        return None
