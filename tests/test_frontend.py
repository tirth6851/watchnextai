"""Runs the pages' own scripts in Node with a tiny DOM stub. Skipped when Node is missing."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")

DOM_STUB = """
const els = {};
const el = () => ({ style: {}, dataset: {}, classList: { add() {}, remove() {}, toggle() {}, contains() {} },
  children: [], appendChild(c) { this.children.push(c); }, append() {}, addEventListener() {},
  setAttribute() {}, getAttribute() { return null; }, querySelectorAll() { return []; },
  querySelector() { return null; }, innerHTML: "", textContent: "" });
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.document = { getElementById: (id) => (els[id] ??= el()), createElement: el,
  documentElement: el(), querySelectorAll: () => [], querySelector: () => null, addEventListener() {} };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.requestAnimationFrame = (f) => f();
globalThis.checkAuth = async () => null;
globalThis.responses = {};
globalThis.fetch = async (url) => {
  const hit = Object.entries(responses).find(([k]) => url.includes(k));
  const [status, body] = hit ? hit[1] : [404, {}];
  return { ok: status < 400, status, json: async () => body };
};
"""


def inline_script(template):
    html = (ROOT / "templates" / template).read_text(encoding="utf-8")
    script = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    return re.sub(r"\{\{.*?\}\}", "1", script)


def static_js(name):
    return (ROOT / "static" / "js" / name).read_text(encoding="utf-8")


@unittest.skipUnless(NODE, "Node.js is not installed")
class FrontendTests(unittest.TestCase):
    def run_js(self, *parts):
        result = subprocess.run([NODE, "-"], input="\n".join(parts), capture_output=True,
                                text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_comments_and_reviews_are_escaped(self):
        attack = "<img src=x onerror=alert(1)>"
        responses = {
            "/api/comments": [200, {"results": [{"username": attack, "content": attack}]}],
            "/reviews": [200, {"results": [{"author": attack, "content": attack, "rating": attack}]}],
        }
        for template in ("movie_detail.html", "tv_detail.html"):
            with self.subTest(template=template):
                out = self.run_js(
                    DOM_STUB, static_js("util.js"), f"Object.assign(responses, {json.dumps(responses)});",
                    inline_script(template),
                    "setTimeout(() => console.log(JSON.stringify("
                    "[els.commentsList.innerHTML, els.reviewsList.innerHTML])), 50);",
                )
                for html in out:
                    self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
                    self.assertNotIn("<img", html)

    def test_unreachable_supabase_is_reported(self):
        out = self.run_js(
            "globalThis.window = globalThis; window.location = { origin: 'http://x' };"
            "console.error = () => {}; globalThis.fetch = async () => { throw new TypeError('Failed to fetch'); };"
            "window.supabase = { createClient: (u, k, { global: { fetch } }) => ({"
            "  auth: { getSession: () => new Promise(() => {}),"
            "    signInWithPassword: () => fetch(u).then(null, (error) => ({ error })) } }) };",
            "{", static_js("auth.js"), """
            (async () => {
                const signedIn = await signIn("a@b.c", "x");
                const google = await signInWithGoogle();
                accountsDown = false;
                const started = Date.now();
                const session = await checkAuth();
                console.log(JSON.stringify([signedIn, google, session, accountsDown, Date.now() - started < 6000]));
                process.exit(0);
            })(); }""")
        failure = {"success": False,
                   "error": "Accounts and lists are unavailable right now. Please try again later."}
        self.assertEqual(out, [failure, failure, None, True, True])

    def test_escape_and_url_helpers(self):
        out = self.run_js(static_js("util.js"), """console.log(JSON.stringify([
            escapeHtml(`"'&<>`), escapeHtml(null), safeUrl("javascript:alert(1)"), safeUrl("https://a.b/")]))""")
        self.assertEqual(out, ["&quot;&#39;&amp;&lt;&gt;", "", "#", "https://a.b/"])

    def test_inline_and_static_scripts_parse(self):
        for path in [*(ROOT / "static" / "js").glob("*.js"), *(ROOT / "templates").glob("*.html")]:
            if path.suffix == ".html" and "<script>" not in path.read_text(encoding="utf-8"):
                continue
            with self.subTest(path=path.name):
                source = static_js(path.name) if path.suffix == ".js" else inline_script(path.name)
                result = subprocess.run([NODE, "--check", "-"], input=source, capture_output=True,
                                        text=True, encoding="utf-8", timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
