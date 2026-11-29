"""``browser_vault fill form=signup``: which form and which controls a sign-up fill targets.

The choice is made from the inspection's control descriptors alone (no value involved), so it is
tested as a pure function: the page layouts below are the shapes that decide it.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from agent.vault_login_classifier import build_inspection_js, select_signup_fills


def _c(index, type_, *, form=0, name="", label="", autocomplete="", hint=""):
    return {"autocomplete": autocomplete, "formIndex": form, "formHint": hint, "index": index,
            "label": label, "name": name, "type": type_}


# news.ycombinator.com/login: two forms, identical controls (acct / pw), told apart only by the submit.
HN = [
    _c(0, "text", form=0, name="acct", hint="login"),
    _c(1, "password", form=0, name="pw", hint="login"),
    _c(2, "text", form=1, name="acct", hint="create account"),
    _c(3, "password", form=1, name="pw", hint="create account"),
]


class TestFormChoice:
    def test_hacker_news_takes_the_create_account_form(self):
        passwords, ident, refusal = select_signup_fills(HN, "andriy_hermes", "username")
        assert refusal == ""
        assert passwords == [3]
        assert ident == [{"index": 2, "token": "username", "value": "andriy_hermes"}]

    def test_the_form_without_a_login_submit_wins_when_nothing_says_sign_up(self):
        controls = [_c(0, "password", form=0, hint="Sign in"), _c(1, "password", form=1, hint="Continue")]
        assert select_signup_fills(controls)[0] == [1]

    def test_a_new_password_box_outranks_button_text(self):
        controls = [
            _c(0, "password", form=0, hint="Create account"),  # mislabelled login form
            _c(1, "password", form=1, autocomplete="new-password", hint="Continue"),
        ]
        assert select_signup_fills(controls)[0] == [1]

    def test_a_single_password_form_is_the_form(self):
        controls = [_c(0, "email", name="email"), _c(1, "password", name="password")]
        passwords, ident, refusal = select_signup_fills(controls, "me@example.com", "email")
        assert (passwords, refusal) == ([1], "")
        assert ident == [{"index": 0, "token": "email", "value": "me@example.com"}]

    def test_every_password_box_of_the_form_is_filled_password_and_confirm(self):
        controls = [
            _c(0, "text", form=0, name="username"),
            _c(1, "password", form=0, name="password", autocomplete="new-password"),
            _c(2, "password", form=0, name="confirm", label="Confirm password"),
            _c(3, "password", form=1, name="pw", hint="Log in"),
        ]
        passwords, ident, refusal = select_signup_fills(controls, "bob", "username")
        assert (passwords, refusal) == ([1, 2], "")
        assert ident[0]["index"] == 0

    def test_ambiguous_forms_are_refused_not_guessed(self):
        controls = [_c(0, "password", form=0, hint="Log in"), _c(1, "password", form=1, hint="Sign in")]
        passwords, ident, refusal = select_signup_fills(controls, "bob", "username")
        assert passwords == [] and ident == [] and "Nothing was filled" in refusal

    def test_no_password_box_is_refused(self):
        passwords, _, refusal = select_signup_fills([_c(0, "email", name="email")], "a@b.c", "email")
        assert passwords == [] and refusal

    def test_a_code_box_is_not_a_password_box(self):
        controls = [_c(0, "password", form=0, name="otp", autocomplete="one-time-code"),
                    _c(1, "password", form=1, hint="Register")]
        assert select_signup_fills(controls)[0] == [1]


class TestIdentifier:
    def test_a_username_never_goes_into_an_email_box(self):
        controls = [_c(0, "email", name="email"), _c(1, "text", name="username"), _c(2, "password")]
        assert select_signup_fills(controls, "bob", "username")[1] == [
            {"index": 1, "token": "username", "value": "bob"}]

    def test_an_email_identifier_prefers_the_email_box(self):
        controls = [_c(0, "text", name="username"), _c(1, "email", name="email"), _c(2, "password")]
        assert select_signup_fills(controls, "bob@example.com", "email")[1][0]["index"] == 1

    def test_only_the_chosen_forms_boxes_are_candidates(self):
        controls = [_c(0, "text", form=0, name="username", hint="Log in"), _c(1, "password", form=0, hint="Log in"),
                    _c(2, "password", form=1, hint="Sign up")]
        passwords, ident, refusal = select_signup_fills(controls, "bob", "username")
        assert passwords == [2] and ident == [] and refusal == ""

    def test_two_unlabelled_boxes_fill_no_identifier(self):
        controls = [_c(0, "text"), _c(1, "text"), _c(2, "password")]
        assert select_signup_fills(controls, "bob", "username")[1] == []

    def test_without_an_identifier_only_passwords_are_returned(self):
        assert select_signup_fills(HN, "", "username") == ([3], [], "")


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_inspection_reports_each_forms_own_submit_text():
    """The hint is the control's own form's id/name/submit text, never another form's."""
    page = r"""
    globalThis.getComputedStyle = () => ({ display: "block", visibility: "visible" });
    const attrs = (a) => ({ attrs: a, getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
                            setAttribute(k, v) { this.attrs[k] = String(v); }, getClientRects: () => [1] });
    const mkForm = (submit) => {
      const f = Object.assign(attrs({}), { tagName: "FORM" });
      f.querySelectorAll = () => [{ tagName: "INPUT", value: submit }];
      return f;
    };
    const login = mkForm("login"), create = mkForm("create account");
    const mk = (tag, props) => Object.assign(attrs({}), { tagName: tag, type: "", name: "", id: "" }, props);
    const nodes = [login, mk("INPUT", { type: "text", name: "acct", form: login }),
                   mk("INPUT", { type: "password", name: "pw", form: login }),
                   create, mk("INPUT", { type: "text", name: "acct", form: create }),
                   mk("INPUT", { type: "password", name: "pw", form: create })];
    globalThis.document = { querySelectorAll: () => nodes, getElementById: () => null };
    """
    code = page + "\nprocess.stdout.write(String(" + build_inspection_js("n1") + "));"
    out = json.loads(subprocess.run([NODE, "-e", code], capture_output=True, text=True, check=True,
                                    timeout=30).stdout)
    assert [(c["formIndex"], c["formHint"]) for c in out] == [
        (0, "login"), (0, "login"), (1, "create account"), (1, "create account")]
    passwords, ident, _ = select_signup_fills(out, "andriy_hermes", "username")
    assert passwords == [3] and ident[0]["index"] == 2
