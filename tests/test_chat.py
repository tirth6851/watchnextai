import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import groq
import httpx

from backend import app as app_module
from backend.app import app, limiter


def completion(content, finish_reason="stop"):
    choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish_reason)
    return SimpleNamespace(choices=[choice])


class ChatTests(unittest.TestCase):
    def setUp(self):
        limiter.reset()
        self.client = app.test_client()
        self.groq = MagicMock()
        patcher = patch.object(app_module, "groq_client", self.groq)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ask(self):
        return self.client.post("/api/chat", json={"movie_title": "Dune", "message": "Who is Paul?"})

    def test_reply_uses_configured_model(self):
        self.groq.chat.completions.create.return_value = completion("Paul Atreides.")
        with patch.object(app_module, "GROQ_MODEL", "some/other-model"):
            response = self.ask()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"response": "Paul Atreides."})
        kwargs = self.groq.chat.completions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "some/other-model")
        self.assertNotIn("extra_body", kwargs)

    def test_retired_model_is_logged_and_reported_honestly(self):
        upstream = httpx.Response(404, request=httpx.Request("POST", "https://api.groq.com"))
        self.groq.chat.completions.create.side_effect = groq.NotFoundError(
            "model_not_found: secret upstream detail", response=upstream, body=None
        )
        with self.assertLogs(app.logger, level="ERROR") as logs:
            response = self.ask()

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json(), {"error": app_module.CHAT_UNAVAILABLE})
        self.assertIn("status=404", logs.output[0])
        self.assertIn("model_not_found", logs.output[0])

    def test_empty_reply_is_an_error(self):
        self.groq.chat.completions.create.return_value = completion("", "length")
        with self.assertLogs(app.logger, level="ERROR") as logs:
            response = self.ask()

        self.assertEqual(response.status_code, 502)
        self.assertIn("finish_reason=length", logs.output[0])

    def test_request_sent_by_the_real_sdk(self):
        """The pinned SDK must accept our options and put them in the request body."""
        import json

        sent = {}

        def handler(request):
            sent.update(json.loads(request.content))
            return httpx.Response(200, json={
                "id": "x", "object": "chat.completion", "created": 1, "model": "m",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "Hello"}}],
            })

        real = groq.Groq(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        with patch.object(app_module, "groq_client", real), \
                patch.object(app_module, "GROQ_MODEL", "openai/gpt-oss-120b"):
            response = self.ask()

        self.assertEqual(response.get_json(), {"response": "Hello"})
        self.assertEqual(sent["model"], "openai/gpt-oss-120b")
        self.assertEqual(sent["reasoning_effort"], "low")
        self.assertIs(sent["include_reasoning"], False)
        self.assertGreaterEqual(sent["max_completion_tokens"], 1000)

    def test_missing_key_reports_unavailable(self):
        with patch.object(app_module, "groq_client", None):
            response = self.ask()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json(), {"error": app_module.CHAT_UNAVAILABLE})


if __name__ == "__main__":
    unittest.main()
