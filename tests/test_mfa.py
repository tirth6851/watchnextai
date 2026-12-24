import base64
import json
import unittest

from tests import test_frontend as frontend


def session(method):
    claims = json.dumps({"amr": [{"method": method}]}).encode()
    body = base64.urlsafe_b64encode(claims).decode().rstrip("=")
    return {"access_token": f"x.{body}.y", "user": {"id": "u1"}}


@unittest.skipUnless(frontend.NODE, "Node.js is not installed")
class EmailCodeTests(unittest.TestCase):
    def test_email_codes_are_asked_for_only_when_turned_on(self):
        # [session, rows in email_2fa, or None when the table cannot be read]
        cases = [(session("password"), [{}]), (session("oauth"), [{}]), (session("otp"), [{}]),
                 (session("password"), []), (session("password"), None)]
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
                    results.push([!!(await checkAuth()), mfaPending]);
                }}
                console.log(JSON.stringify(results));
            }})(); }}""")
        self.assertEqual(out, [[False, True], [False, True], [True, False], [True, False], [True, False]])


if __name__ == "__main__":
    unittest.main()
