"""Sentry integration webhooks: body HMAC in Sentry-Hook-Signature, bounded by Sentry-Hook-Timestamp."""
import hashlib
import hmac
import time
from unittest.mock import MagicMock

import pytest

from gateway.config import PlatformConfig
from gateway.platforms.webhook import WebhookAdapter, _delivery_id

BODY = b'{"action":"created"}'


def _validate(headers, scheme="sentry", secret="s3cret"):
    adapter = WebhookAdapter(PlatformConfig(enabled=True, extra={"host": "127.0.0.1", "port": 0, "routes": {}}))
    request = MagicMock(headers=headers, match_info={"route_name": "sentry"})
    return adapter._validate_signature(request, BODY, secret, scheme)


def _headers(secret="s3cret", age=0):
    return {"Sentry-Hook-Signature": hmac.new(secret.encode(), BODY, hashlib.sha256).hexdigest(),
            "Sentry-Hook-Timestamp": str(int(time.time()) - age)}


def test_valid_signature_names_the_family():
    assert _validate(_headers()) == "sentry"


@pytest.mark.parametrize("headers, scheme", [
    (_headers(secret="other"), "sentry"),
    (_headers(age=3600), "sentry"),
    ({k: v for k, v in _headers().items() if k != "Sentry-Hook-Timestamp"}, "sentry"),
    (_headers(), "generic"),
])
def test_rejected(headers, scheme):
    assert not _validate(headers, scheme)


def test_delivery_identity_is_the_signed_body():
    a, b = ({**_headers(), "X-Request-ID": i} for i in "ab")
    assert _delivery_id("sentry", a, BODY) == _delivery_id("sentry", b, BODY) != _delivery_id("sentry", a, b"x")
