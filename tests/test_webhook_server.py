from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.request import Request, urlopen

from quickin_integration.conversation import conversation_to_candidate
from quickin_integration.logging_utils import safe_json
from quickin_integration.webhook_store import WebhookStore
from webhook_server import QuickinWebhookServer


class FakeQuickinClient:
    def __init__(self, config: Any) -> None:
        self.config = config

    def find_job_by_code(self, code: str) -> dict[str, Any]:
        return {
            "_id": "job-123",
            "code": code,
            "stages": [{"_id": "stage-application", "name": "Candidatura"}],
        }


class WebhookServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        store_path = Path(self.temp_dir.name) / "processed.json"
        self.store = WebhookStore(str(store_path))
        self.server = QuickinWebhookServer(("127.0.0.1", 0), dry_run=True, store=self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp_dir.cleanup()

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        host, port = self.server.server_address
        request = Request(
            f"http://{host}:{port}/webhook/conversations",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=3) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_validation_event_is_ignored_without_creating_store_entry(self) -> None:
        response = self.post({"event": "edicao", "entry": {"message": "validation"}})

        self.assertEqual(response["status"], "ignored")
        self.assertFalse(self.store.path.exists())

    def test_queue_protocol_is_ignored_without_creating_application(self) -> None:
        payload = {
            "event": "queueProtocol",
            "entry": {
                "protocol_number": "protocol-queue-123",
                "contact": {"name": "Candidato Teste", "whatsappId": "5511999999999"},
                "tags": [{"tag": "#AGX1226"}],
                "state_protocol": "queue",
            },
        }

        with patch("webhook_server.QuickinClient") as quickin_client:
            response = self.post(payload)

        self.assertEqual(response["status"], "ignored")
        self.assertEqual(response["event"], "queueProtocol")
        quickin_client.assert_not_called()
        self.assertFalse(self.store.path.exists())

    def test_closed_protocol_is_validated_and_namespaced_as_dry_run(self) -> None:
        payload = {
            "event": "closedProtocol",
            "entry": {
                "_id": "entry-123",
                "protocol_number": "protocol-123",
                "contact": {"name": "Candidato Teste", "whatsappId": "5511999999999"},
                "tags": [{"tag": "#AGX1226"}],
                "messages": [],
            },
        }

        with patch("webhook_server.QuickinClient", FakeQuickinClient), patch(
            "webhook_server.load_config", return_value=object()
        ):
            response = self.post(payload)

        self.assertEqual(response["status"], "received")
        self.assertEqual(response["quickin"]["status"], "validated")
        self.assertEqual(response["quickin"]["job_id"], "job-123")
        self.assertEqual(response["dedupe_key"], "dry-run:protocol:protocol-123")

        duplicate = self.post(payload)
        self.assertEqual(duplicate["status"], "duplicate")

    def test_store_claim_is_atomic_for_duplicate_keys(self) -> None:
        first = self.store.claim("live:protocol:1", {"status": "processing", "request_id": "1"})
        second = self.store.claim("live:protocol:1", {"status": "processing", "request_id": "2"})

        self.assertIsNone(first)
        self.assertEqual(second, {"status": "processing", "request_id": "1"})

    def test_missing_email_gets_stable_non_routable_whatsapp_identifier(self) -> None:
        payload = {
            "event": "closedProtocol",
            "entry": {
                "contact": {"name": "Candidato Teste", "whatsappId": "+55 11 99999-9999"},
                "tags": [{"tag": "#AGX1226"}],
            },
        }

        candidate = conversation_to_candidate(payload)

        self.assertEqual(candidate["email"], "whatsapp-5511999999999@sem-email.invalid")
        self.assertIs(candidate["custom_fields"]["email_generated_from_phone"], True)

    def test_incoming_pdf_is_extracted_and_signed_url_is_redacted(self) -> None:
        signed_url = "https://s3.mais.chat/path/curriculo.pdf?X-Amz-Signature=secret"
        payload = {
            "event": "closedProtocol",
            "entry": {
                "contact": {"name": "Candidato Teste", "whatsappId": "5511999999999"},
                "tags": [{"tag": "#AGX1226"}],
                "messages": [
                    {
                        "direction": "incoming",
                        "message_type": "file",
                        "message": "encrypted-content",
                        "fileData": signed_url,
                    }
                ],
            },
        }

        candidate = conversation_to_candidate(payload)

        self.assertEqual(candidate["_resume_source"]["filename"], "curriculo.pdf")
        self.assertNotIn("encrypted-content", candidate.get("summary", ""))
        self.assertNotIn("secret", safe_json(payload))
        self.assertNotIn("secret", safe_json(candidate))


if __name__ == "__main__":
    unittest.main()
