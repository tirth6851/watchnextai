import base64
import json
import unittest
from unittest.mock import patch

from backend.app import app, AuthError, current_user
from tests import test_frontend as frontend


def token(aal):
    body = base64.urlsafe_b64encode(json.dumps({"aal": aal}).encode()).decode().rstrip("=")
    return f"x.{body}.y"


class ServerMfaTests(unittest.TestCase):
    USER = {"id": "11111111-1111-1111-1111-111111111111", "factors": [{"status": "verified"}]}

    def check(self, aal, user=USER):
        with patch("backend.app.requests.get") as get, \
                app.test_request_context(headers={"Authorization": f"Bearer {token(aal)}"}):
            get.return_value.status_code = 200
            get.return_value.json.return_value = user
            return current_user()

    def test_password_only_token_is_rejected_when_2fa_is_on(self):
        with self.assertRaises(AuthError):
            self.check("aal1")
        self.check("aal2")

    def test_accounts_without_2fa_are_unaffected(self):
        self.check("aal1", {"id": self.USER["id"]})


@unittest.skipUnless(frontend.NODE, "Node.js is not installed")
class BrowserMfaTests(unittest.TestCase):
    def test_check_auth_waits_for_the_code(self):
        sessions = [{"access_token": token(aal), "user": {"factors": factors}}
                    for aal, factors in (("aal1", [{"status": "verified"}]),
                                         ("aal2", [{"status": "verified"}]),
                                         ("aal1", [{"status": "unverified"}]))]
        out = frontend.FrontendTests.run_js(
            self,
            "globalThis.window = globalThis; let current;"
            "window.supabase = { createClient: () => ({ auth: {"
            "  getSession: async () => ({ data: { session: current } }) } }) };",
            "{", frontend.static_js("auth.js"), f"""
            (async () => {{
                const results = [];
                for (const s of {json.dumps(sessions)}) {{
                    current = s;
                    results.push([!!(await checkAuth()), mfaPending]);
                }}
                console.log(JSON.stringify(results));
            }})(); }}""")
        self.assertEqual(out, [[False, True], [True, False], [True, False]])

    def test_email_codes_are_asked_for_only_when_turned_on(self):
        def session(method):
            body = base64.urlsafe_b64encode(json.dumps({"amr": [{"method": method}]}).encode()).decode().rstrip("=")
            return {"access_token": f"x.{body}.y", "user": {"id": "u1"}}

        app_on = [{"status": "verified"}]
        both = session("password")
        both["user"]["factors"] = app_on
        # [session, rows in email_2fa, or None when the table cannot be read]
        cases = [(session("password"), [{}]), (session("oauth"), [{}]), (session("otp"), [{}]),
                 (session("password"), []), (session("password"), None), (both, [{}]), (both, [])]
        out = frontend.FrontendTests.run_js(
            self,
            "globalThis.window = globalThis; let current, rows;"
            "window.supabase = { createClient: () => ({"
            "  auth: { getSession: async () => ({ data: { session: current } }) },"
            "  from: () => ({ select: () => ({ eq: async () => rows ? { data: rows } : { error: {} } }) }) }) };",
            "{", frontend.static_js("auth.js"), f"""
            (async () => {{
                const results = [];
                for (const [s, r] of {json.dumps(cases)}) {{
                    current = s; rows = r;
                    await checkAuth();
                    results.push(mfaMethod);
                }}
                console.log(JSON.stringify(results));
            }})(); }}""")
        self.assertEqual(out, ["email", "email", "", "", "", "email", "app"])


if __name__ == "__main__":
    unittest.main()
