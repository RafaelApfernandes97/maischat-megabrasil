from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from quickin_integration.client import QuickinApiError, QuickinClient
from quickin_integration.config import load_config, load_dotenv
from quickin_integration.conversation import conversation_to_candidate
from quickin_integration.logging_utils import configure_logging, safe_json
from quickin_integration.validation import CandidateValidationError
from quickin_integration.webhook_store import WebhookStore
from sync_candidates import sync_candidates


logger = logging.getLogger(__name__)
SUPPORTED_EVENT = "closedProtocol"


class WebhookHandler(BaseHTTPRequestHandler):
    server_version = "QuickinWebhook/1.0"

    def do_GET(self) -> None:
        if self.path == "/health":
            self.write_json(200, {"status": "ok"})
            return
        self.write_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        started_at = time.perf_counter()
        request_id = str(int(time.time() * 1000))
        logger.info("Webhook request started request_id=%s path=%s", request_id, self.path)
        if self.path not in ("/webhook/conversations", "/webhook"):
            logger.warning("Webhook path not found request_id=%s path=%s", request_id, self.path)
            self.write_json(404, {"error": "not_found"})
            return

        try:
            self.validate_secret()
            payload = self.read_json()
            entry = payload.get("entry") if isinstance(payload.get("entry"), dict) else payload
            dedupe_key = self.get_dedupe_key(payload)
            logger.info(
                "Webhook payload received request_id=%s event=%s protocol=%s entry_id=%s tags=%s",
                request_id,
                payload.get("event"),
                entry.get("protocol_number") if isinstance(entry, dict) else None,
                entry.get("_id") if isinstance(entry, dict) else None,
                entry.get("tags") if isinstance(entry, dict) else None,
            )
            logger.debug("Webhook raw payload request_id=%s payload=%s", request_id, safe_json(payload))
            event = str(payload.get("event") or "").strip()
            if event != SUPPORTED_EVENT:
                logger.info(
                    "Webhook event ignored request_id=%s event=%s expected=%s",
                    request_id,
                    event or None,
                    SUPPORTED_EVENT,
                )
                self.write_json(
                    200,
                    {
                        "status": "ignored",
                        "request_id": request_id,
                        "event": event or None,
                        "reason": f"only {SUPPORTED_EVENT} creates a Quickin application",
                    },
                )
                return

            pending = {
                "status": "processing",
                "request_id": request_id,
                "dedupe_key": dedupe_key,
                "started_at": time.time(),
            }
            stored = self.server.store.claim(dedupe_key, pending)  # type: ignore[attr-defined]
            if stored:
                logger.info("Webhook duplicate ignored request_id=%s dedupe_key=%s", request_id, dedupe_key)
                self.write_json(
                    200,
                    {
                        "status": "duplicate",
                        "request_id": request_id,
                        "dedupe_key": dedupe_key,
                        "stored": stored,
                    },
                )
                return
            candidate = conversation_to_candidate(payload)
            if not candidate.get("job_code"):
                raise ValueError(f"{SUPPORTED_EVENT} must contain a vacancy tag, for example #AGX1226")
            logger.info(
                "Candidate extracted request_id=%s name=%s email=%s job_code=%s phone_count=%s",
                request_id,
                candidate.get("name"),
                candidate.get("email"),
                candidate.get("job_code"),
                len(candidate.get("phones", [])),
            )
            logger.debug("Candidate extracted payload request_id=%s candidate=%s", request_id, safe_json(candidate))
            client = QuickinClient(load_config())
            results = sync_candidates(client, [candidate], dry_run=self.server.dry_run)  # type: ignore[attr-defined]
            response_payload = {
                "status": "received" if self.server.dry_run else "created",  # type: ignore[attr-defined]
                "request_id": request_id,
                "dedupe_key": dedupe_key,
                "candidate": {key: value for key, value in candidate.items() if not key.startswith("_")},
                "quickin": results[0],
            }
            self.server.store.set(dedupe_key, response_payload)  # type: ignore[attr-defined]
            logger.info(
                "Webhook request finished request_id=%s status=success elapsed_ms=%s",
                request_id,
                int((time.perf_counter() - started_at) * 1000),
            )
            self.write_json(200, response_payload)
        except json.JSONDecodeError as error:
            logger.exception("Webhook invalid JSON request_id=%s", request_id)
            self.write_json(400, {"error": "invalid_json", "request_id": request_id, "message": str(error)})
        except PermissionError as error:
            logger.warning("Webhook unauthorized request_id=%s message=%s", request_id, error)
            self.write_json(401, {"error": "unauthorized", "request_id": request_id, "message": str(error)})
        except (CandidateValidationError, ValueError) as error:
            self.delete_pending_dedupe(payload=locals().get("payload"), request_id=request_id)
            logger.exception("Webhook validation error request_id=%s", request_id)
            self.write_json(422, {"error": "validation_error", "request_id": request_id, "message": str(error)})
        except (QuickinApiError, RuntimeError) as error:
            self.delete_pending_dedupe(payload=locals().get("payload"), request_id=request_id)
            logger.exception("Webhook Quickin error request_id=%s", request_id)
            self.write_json(502, {"error": "quickin_error", "request_id": request_id, "message": str(error)})
        except Exception as error:
            self.delete_pending_dedupe(payload=locals().get("payload"), request_id=request_id)
            logger.exception("Webhook unexpected error request_id=%s", request_id)
            self.write_json(500, {"error": "internal_error", "request_id": request_id, "message": str(error)})

    def read_json(self) -> dict[str, Any]:
        content_length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(content_length)
        data = json.loads(raw_body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("webhook payload must be a JSON object")
        return data

    def validate_secret(self) -> None:
        secret = self.server.webhook_secret  # type: ignore[attr-defined]
        if not secret:
            return

        received = self.headers.get("X-Webhook-Secret", "")
        if received != secret:
            raise PermissionError("invalid webhook secret")

    def get_dedupe_key(self, payload: dict[str, Any]) -> str:
        mode = "dry-run" if self.server.dry_run else "live"  # type: ignore[attr-defined]
        entry = payload.get("entry") if isinstance(payload.get("entry"), dict) else payload
        if not isinstance(entry, dict):
            return f"{mode}:payload:{hash(json.dumps(payload, sort_keys=True, default=str))}"

        protocol_number = entry.get("protocol_number")
        entry_id = entry.get("_id")
        if protocol_number:
            return f"{mode}:protocol:{protocol_number}"
        if entry_id:
            return f"{mode}:entry:{entry_id}"
        return f"{mode}:payload:{hash(json.dumps(payload, sort_keys=True, default=str))}"

    def delete_pending_dedupe(self, payload: Any, request_id: str) -> None:
        if not isinstance(payload, dict):
            return
        try:
            dedupe_key = self.get_dedupe_key(payload)
            stored = self.server.store.get(dedupe_key)  # type: ignore[attr-defined]
            if stored and stored.get("status") == "processing" and stored.get("request_id") == request_id:
                self.server.store.delete(dedupe_key)  # type: ignore[attr-defined]
                logger.info("Webhook pending dedupe cleared request_id=%s dedupe_key=%s", request_id, dedupe_key)
        except Exception:
            logger.exception("Could not clear pending dedupe request_id=%s", request_id)

    def write_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        logger.info("%s - %s", self.address_string(), format % args)


class QuickinWebhookServer(ThreadingHTTPServer):
    def __init__(
        self,
        server_address: tuple[str, int],
        dry_run: bool = False,
        webhook_secret: str | None = None,
        store: WebhookStore | None = None,
    ) -> None:
        super().__init__(server_address, WebhookHandler)
        self.dry_run = dry_run
        self.webhook_secret = webhook_secret
        self.store = store or WebhookStore()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Quickin conversation webhook.")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind")
    parser.add_argument("--port", type=int, default=8080, help="Port to bind")
    parser.add_argument("--dry-run", action="store_true", help="Extract and validate without sending to Quickin")
    args = parser.parse_args()

    load_dotenv()
    configure_logging(default_level="DEBUG")
    webhook_secret = os.getenv("WEBHOOK_SECRET", "").strip() or None
    store = WebhookStore()
    server = QuickinWebhookServer(
        (args.host, args.port),
        dry_run=args.dry_run,
        webhook_secret=webhook_secret,
        store=store,
    )
    logger.info("Webhook listening on http://%s:%s/webhook/conversations", args.host, args.port)
    logger.info("Dry run: %s", args.dry_run)
    logger.info("Secret required: %s", bool(webhook_secret))
    logger.info("Log level: %s", os.getenv("LOG_LEVEL", "DEBUG"))
    logger.info("Log file: %s", os.getenv("WEBHOOK_LOG_FILE", "logs/webhook.log"))
    logger.info("Webhook store file: %s", store.path)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Stopping webhook.")
    finally:
        server.server_close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
