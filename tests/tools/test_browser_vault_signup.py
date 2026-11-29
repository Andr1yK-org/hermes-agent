"""``browser_vault fill form=signup`` end to end on a page backend: the fill script targets the
create-account form's controls, the secret never leaves, and the result says it was a sign-up fill."""

import json
import re
from unittest.mock import patch

import pytest

from agent.browser_page_backend import BrowserPageBackend
from agent.vault_store import VaultStore

SECRET = "s3cret-pw"
HN = [
    {"autocomplete": "", "formIndex": 0, "formHint": "login", "index": 0, "label": "", "name": "acct", "type": "text"},
    {"autocomplete": "", "formIndex": 0, "formHint": "login", "index": 1, "label": "", "name": "pw", "type": "password"},
    {"autocomplete": "", "formIndex": 1, "formHint": "create account", "index": 2, "label": "", "name": "acct",
     "type": "text"},
    {"autocomplete": "", "formIndex": 1, "formHint": "create account", "index": 3, "label": "", "name": "pw",
     "type": "password"},
]


class FakePage(BrowserPageBackend):
    name = "fakepage"

    def __init__(self, url, controls):
        self.url, self.controls, self.calls = url, controls, []

    def has_page(self, task_id):
        return True

    def evaluate(self, task_id, expression, *, secret):
        self.calls.append((expression, secret))
        if "location.href" in expression:
            return self.url
        if "reverted" in expression:
            return json.dumps({"landed": expression.count('"index"'), "reverted": 0, "missing": []})
        if "const fills = " in expression:
            return json.dumps({"filled": expression.count('"index"')})
        return json.dumps(self.controls)


@pytest.fixture()
def hn(tmp_path, monkeypatch):
    from agent import browser_page_registry
    from tools import browser_vault_tool

    def cdp_used(*args, **kwargs):
        raise AssertionError("CDP supervisor used while a page backend holds the task's page")

    monkeypatch.setattr(browser_vault_tool, "_ensure_supervisor", cdp_used)
    fake = FakePage("https://news.ycombinator.com/login", HN)
    browser_page_registry.register_provider(fake)
    store = VaultStore(base_dir=tmp_path / "vault")
    meta = store.add_item(kind="login", label="Hacker News", origin="https://news.ycombinator.com",
                          secret={"identifier_type": "username", "identifier": "andriy_hermes", "password": SECRET})
    with patch("agent.vault_store.get_vault_store", return_value=store):
        yield fake, meta, store
    browser_page_registry._reset_for_tests()


def _fill_targets(fake):
    fill = next(expr for expr, _ in fake.calls if "const fills = " in expr)
    payload = json.loads(re.search(r"const fills = (\[.*?\]);", fill).group(1))
    return sorted((f["index"], f["token"]) for f in payload), fill


def test_signup_fills_the_create_account_form(hn):
    from tools import browser_vault_tool

    fake, meta, _ = hn
    raw = browser_vault_tool._handle_vault({"action": "fill", "handle": meta.id, "form": "signup"})
    out = json.loads(raw)
    assert out["success"] is True and SECRET not in raw
    assert out["form"] == "signup" and out["password_fields"] == 1 and out["identifier_filled"] is True
    assert out["filled_fields"] == 2 and "create-account" in out["next"]
    targets, fill = _fill_targets(fake)
    assert targets == [(2, "username"), (3, "current-password")]
    assert all(secret for expr, secret in fake.calls if SECRET in expr)


def test_default_fill_still_takes_the_login_form(hn):
    from tools import browser_vault_tool

    fake, meta, _ = hn
    out = json.loads(browser_vault_tool._handle_vault({"action": "fill", "handle": meta.id}))
    assert out["success"] is True and "form" not in out
    assert _fill_targets(fake)[0] == [(0, "username"), (1, "current-password")]


def test_an_ambiguous_page_is_refused_and_nothing_is_written(hn):
    from tools import browser_vault_tool

    fake, meta, _ = hn
    fake.controls = [dict(c, formHint="sign in") for c in HN]
    out = json.loads(browser_vault_tool._handle_vault({"action": "fill", "handle": meta.id, "form": "signup"}))
    assert out["success"] is False and out["error_type"] == "signup_form_not_found"
    assert not any(SECRET in expr or "const fills = " in expr for expr, _ in fake.calls)


def test_an_unknown_form_is_refused(hn):
    from tools import browser_vault_tool

    fake, meta, _ = hn
    out = json.loads(browser_vault_tool._handle_vault({"action": "fill", "handle": meta.id, "form": "checkout"}))
    assert out["error_type"] == "invalid_form" and fake.calls == []


def test_signup_takes_login_items_only(hn, tmp_path):
    from tools import browser_vault_tool

    _, _, store = hn
    home = store.add_item(kind="address", label="Home", origin="https://news.ycombinator.com",
                          secret={"address_line1": "1 Main St", "city": "Kyiv", "postal_code": "01001",
                                  "country": "UA"})
    out = json.loads(browser_vault_tool._handle_vault({"action": "fill", "handle": home.id, "form": "signup"}))
    assert out["error_type"] == "invalid_form"


def test_schema_offers_the_form_parameter():
    from tools.browser_vault_tool import BROWSER_VAULT_SCHEMA

    assert BROWSER_VAULT_SCHEMA["parameters"]["properties"]["form"]["enum"] == ["login", "signup"]
