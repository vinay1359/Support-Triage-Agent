import importlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import anthropic
import httpx
import openai


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "code")] + sys.path):
    providers = importlib.import_module("llm_provider")


class ProviderTransportTests(unittest.TestCase):
    def test_real_openai_client_serializes_gemini_request_without_network(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={
                "id": "synthetic", "object": "chat.completion", "created": 0,
                "model": "configured-gemini-model",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "Local transport reply"},
                             "finish_reason": "stop"}],
            })

        client = openai.OpenAI(
            api_key="synthetic-key", base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            http_client=httpx.Client(transport=httpx.MockTransport(respond))
        )
        self.addCleanup(client.close)
        with patch.dict(
            providers.os.environ, {"GEMINI_API_KEY": "synthetic-key", "GEMINI_MODEL": "configured-gemini-model"},
            clear=True
        ), patch.object(openai, "OpenAI", return_value=client):
            provider = providers.LLMProvider("gemini")
            reply = provider.generate_text("Untrusted ticket", system_prompt="Trusted instructions", max_tokens=120)
        self.assertEqual(reply, "Local transport reply")
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            str(requests[0].url),
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )
        body = json.loads(requests[0].content)
        self.assertEqual(body["model"], "configured-gemini-model")
        self.assertEqual(body["messages"], [
            {"role": "system", "content": "Trusted instructions"},
            {"role": "user", "content": "Untrusted ticket"},
        ])

    def test_real_anthropic_client_serializes_request_without_network(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={
                "id": "synthetic", "type": "message", "role": "assistant", "model": "configured-claude-model",
                "content": [{"type": "text", "text": "Local transport reply"}],
                "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            })

        client = anthropic.Anthropic(
            api_key="synthetic-key", http_client=httpx.Client(transport=httpx.MockTransport(respond))
        )
        self.addCleanup(client.close)
        with patch.dict(
            providers.os.environ, {"ANTHROPIC_API_KEY": "synthetic-key", "ANTHROPIC_MODEL": "configured-claude-model"},
            clear=True
        ), patch.object(anthropic, "Anthropic", return_value=client):
            provider = providers.LLMProvider("claude")
            reply = provider.generate_text("Untrusted ticket", system_prompt="Trusted instructions")
        self.assertEqual(reply, "Local transport reply")
        self.assertEqual(len(requests), 1)
        body = json.loads(requests[0].content)
        self.assertEqual(body["model"], "configured-claude-model")
        self.assertEqual(body["system"], "Trusted instructions")
        self.assertEqual(body["messages"], [{"role": "user", "content": "Untrusted ticket"}])


if __name__ == "__main__":
    unittest.main()
