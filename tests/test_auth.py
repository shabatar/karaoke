import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest

from app.telegram_auth import InitDataError, validate_init_data

TOKEN = "123:abc"


def sign(fields: dict) -> str:
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    return urlencode({**fields, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})


def test_valid_init_data():
    data = sign({"auth_date": str(int(time.time())), "user": json.dumps({"id": 42, "language_code": "ru"})})
    assert validate_init_data(data, TOKEN)["user"]["id"] == 42


def test_tampered_init_data_rejected():
    data = sign({"auth_date": str(int(time.time())), "user": json.dumps({"id": 42})})
    with pytest.raises(InitDataError):
        validate_init_data(data.replace("42", "43"), TOKEN)


def test_expired_init_data_rejected():
    data = sign({"auth_date": str(int(time.time()) - 10 * 86400), "user": json.dumps({"id": 1})})
    with pytest.raises(InitDataError):
        validate_init_data(data, TOKEN)
