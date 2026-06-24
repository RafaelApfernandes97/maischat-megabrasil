from __future__ import annotations

import unittest
from typing import Any

from sync_candidates import sync_candidates


class FakeQuickinClient:
    def __init__(self, application_response: dict[str, Any] | None = None) -> None:
        self.application_response = application_response or {}
        self.application_payload: dict[str, Any] | None = None
        self.uploaded = False
        self.downloaded_source: dict[str, Any] | None = None

    def find_job_by_code(self, code: str) -> dict[str, Any]:
        return {
            "_id": "job-123",
            "code": code,
            "stages": [{"_id": "stage-application", "name": "Candidatura"}],
        }

    def upload_public_media(self, filename: str, content: bytes) -> dict[str, Any]:
        self.uploaded = True
        self.assert_pdf(content)
        return {"_id": "media-123"}

    def download_resume_file(self, source: dict[str, Any]) -> tuple[str, bytes]:
        self.downloaded_source = source
        return "curriculo-original.pdf", b"%PDF-1.4 original"

    def create_application(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.application_payload = payload
        return self.application_response

    @staticmethod
    def assert_pdf(content: bytes) -> None:
        if not content.startswith(b"%PDF-"):
            raise AssertionError("resume upload must be a PDF")


class SyncCandidatesTests(unittest.TestCase):
    def test_public_application_uses_documented_fields_and_resolved_job(self) -> None:
        client = FakeQuickinClient(
            {
                "_id": "candidate-123",
                "placements": [
                    {
                        "_id": "placement-123",
                        "job_id": "job-123",
                        "stage_id": {"_id": "stage-application", "name": "Candidatura"},
                    }
                ],
            }
        )
        candidate = {
            "name": "Candidato Teste",
            "email": "candidate@example.com",
            "phones": ["5511999999999"],
            "country": "BR",
            "summary": "Importado do protocolo 123.",
            "job_code": "#AGX1226",
            "custom_fields": {"protocol_number": "123"},
            "require_first_stage": True,
            "fail_on_stage_mismatch": False,
        }

        result = sync_candidates(client, [candidate])

        self.assertTrue(client.uploaded)
        self.assertEqual(result[0]["status"], "created")
        self.assertNotIn("warning", result[0])
        self.assertIsNotNone(client.application_payload)
        payload = client.application_payload or {}
        self.assertEqual(payload["job_id"], "job-123")
        self.assertEqual(payload["resume_media_id"], "media-123")
        self.assertNotIn("job_code", payload)
        self.assertNotIn("custom_fields", payload)
        self.assertNotIn("require_first_stage", payload)
        self.assertNotIn("stage_id", payload)
        self.assertIs(payload["gdpr_consent"], True)

    def test_empty_success_response_does_not_trigger_a_second_api_lookup(self) -> None:
        client = FakeQuickinClient({})
        candidate = {
            "name": "Candidato com e-mail técnico",
            "email": "whatsapp-5511999999999@sem-email.invalid",
            "phones": ["5511999999999"],
            "country": "BR",
            "job_code": "#AGX1226",
            "fail_on_stage_mismatch": False,
        }

        result = sync_candidates(client, [candidate])

        self.assertEqual(result[0]["status"], "created")
        self.assertEqual(result[0]["warning"]["code"], "stage_verification_unavailable")

    def test_protocol_pdf_is_preferred_over_generated_resume(self) -> None:
        client = FakeQuickinClient(
            {
                "_id": "candidate-123",
                "placements": [
                    {"stage_id": {"_id": "stage-application", "name": "Candidatura"}}
                ],
            }
        )
        source = {
            "url": "https://s3.mais.chat/path/curriculo-original.pdf?signature=secret",
            "filename": "curriculo-original.pdf",
        }
        candidate = {
            "name": "Candidato com currículo",
            "email": "candidate@example.com",
            "phones": ["5511999999999"],
            "country": "BR",
            "job_code": "#AGX1226",
            "_resume_source": source,
            "fail_on_stage_mismatch": False,
        }

        result = sync_candidates(client, [candidate])

        self.assertEqual(client.downloaded_source, source)
        self.assertEqual(result[0]["resume_source"], "protocol_file")
        self.assertEqual((client.application_payload or {})["resume_media_id"], "media-123")


if __name__ == "__main__":
    unittest.main()
