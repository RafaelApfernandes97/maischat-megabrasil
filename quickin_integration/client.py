from __future__ import annotations

import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from pathlib import PurePosixPath
from urllib.parse import unquote, urlencode, urlparse
from urllib.request import Request, urlopen

from .config import QuickinConfig


class QuickinApiError(RuntimeError):
    pass


logger = logging.getLogger(__name__)


class QuickinClient:
    def __init__(self, config: QuickinConfig) -> None:
        self.config = config

    def create_candidate(self, candidate: dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/accounts/{self.config.account_id}/candidates",
            candidate,
        )

    def create_application(self, candidate: dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/public/{self.config.account_id}/apply",
            candidate,
            authenticated=False,
        )

    def upload_public_media(
        self,
        filename: str,
        content: bytes,
        mime_type: str = "application/pdf",
    ) -> dict[str, Any]:
        boundary = f"----QuickinBoundary{uuid.uuid4().hex}"
        body = b"".join(
            [
                f"--{boundary}\r\n".encode("ascii"),
                (
                    f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                    f"Content-Type: {mime_type}\r\n\r\n"
                ).encode("utf-8"),
                content,
                b"\r\n",
                f"--{boundary}--\r\n".encode("ascii"),
            ]
        )

        return self._request(
            "POST",
            f"/public/{self.config.account_id}/media/multipart",
            raw_body=body,
            content_type=f"multipart/form-data; boundary={boundary}",
            authenticated=False,
        )

    def download_resume_file(self, source: dict[str, Any]) -> tuple[str, bytes]:
        url = str(source.get("url") or "").strip()
        parsed = urlparse(url)
        allowed_hosts = {
            host.strip().lower()
            for host in os.getenv("RESUME_ALLOWED_HOSTS", "s3.mais.chat").split(",")
            if host.strip()
        }
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in allowed_hosts:
            raise QuickinApiError("Resume URL must use HTTPS and an allowed host")

        filename = str(source.get("filename") or PurePosixPath(unquote(parsed.path)).name).strip()
        filename = PurePosixPath(filename).name[:180]
        if not filename.lower().endswith(".pdf"):
            raise QuickinApiError("Resume file must have a .pdf extension")

        try:
            max_bytes = int(os.getenv("RESUME_MAX_BYTES", "10485760"))
        except ValueError as error:
            raise QuickinApiError("RESUME_MAX_BYTES must be an integer") from error
        if max_bytes <= 0:
            raise QuickinApiError("RESUME_MAX_BYTES must be greater than zero")
        request = Request(url, method="GET", headers={"Accept": "application/pdf"})
        try:
            with urlopen(request, timeout=20) as response:
                final_host = (urlparse(response.geturl()).hostname or "").lower()
                if final_host not in allowed_hosts:
                    raise QuickinApiError("Resume download redirected to a disallowed host")

                content_length = response.headers.get("Content-Length")
                if content_length:
                    try:
                        if int(content_length) > max_bytes:
                            raise QuickinApiError("Resume PDF exceeds the configured size limit")
                    except ValueError:
                        logger.warning("Resume server returned an invalid Content-Length value")
                content = response.read(max_bytes + 1)
        except HTTPError as error:
            raise QuickinApiError(f"Could not download resume PDF: HTTP {error.code}") from error
        except URLError as error:
            raise QuickinApiError(f"Could not download resume PDF: {error}") from error
        except (TimeoutError, OSError) as error:
            raise QuickinApiError(f"Could not download resume PDF: {error}") from error

        if len(content) > max_bytes:
            raise QuickinApiError("Resume PDF exceeds the configured size limit")
        if not content.startswith(b"%PDF-"):
            raise QuickinApiError("Downloaded resume is not a valid PDF")

        return filename, content

    def update_candidate(self, candidate_id: str, candidate: dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "PUT",
            f"/accounts/{self.config.account_id}/candidates/{candidate_id}",
            candidate,
        )

    def get_resources(self) -> dict[str, Any]:
        return self._request("GET", "/resources")

    def get_jobs(self, page: int = 1, status: str | None = None) -> dict[str, Any]:
        query = {"page": page}
        if status:
            query["status"] = status

        return self._request(
            "GET",
            f"/accounts/{self.config.account_id}/jobs?{urlencode(query)}",
        )

    def get_candidates(
        self,
        page: int = 1,
        updated_after: str | None = None,
    ) -> dict[str, Any]:
        query: dict[str, Any] = {"page": page}
        if updated_after:
            query["updated_after"] = updated_after

        return self._request(
            "GET",
            f"/accounts/{self.config.account_id}/candidates?{urlencode(query)}",
        )

    def find_recent_candidate_by_email(
        self,
        email: str,
        lookback_minutes: int = 120,
        max_pages: int = 5,
    ) -> dict[str, Any] | None:
        updated_after = (
            datetime.now(timezone.utc) - timedelta(minutes=lookback_minutes)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        wanted = email.strip().lower()

        for page in range(1, max_pages + 1):
            response = self.get_candidates(page=page, updated_after=updated_after)
            docs = response.get("docs") or []
            for candidate in docs:
                if not isinstance(candidate, dict):
                    continue
                if str(candidate.get("email", "")).strip().lower() == wanted:
                    logger.info(
                        "Recent Quickin candidate found email=%s candidate_id=%s",
                        wanted,
                        candidate.get("_id"),
                    )
                    return candidate

            total_pages = int(response.get("pages") or page)
            if page >= total_pages:
                break

        logger.warning("Recent Quickin candidate not found email=%s", wanted)
        return None

    def find_job_by_code(self, code: str, status: str | None = "open") -> dict[str, Any] | None:
        wanted = code.strip().upper().lstrip("#")
        page = 1
        logger.debug("Looking up Quickin job by code=%s status=%s", wanted, status)

        while True:
            response = self.get_jobs(page=page, status=status)
            jobs = response.get("docs", [])
            if not isinstance(jobs, list):
                return None

            for job in jobs:
                if not isinstance(job, dict):
                    continue
                job_code = str(job.get("code", "")).strip().upper().lstrip("#")
                if job_code == wanted:
                    logger.info(
                        "Quickin job found code=%s job_id=%s title=%s",
                        wanted,
                        job.get("_id"),
                        job.get("title"),
                    )
                    return job

            total_pages = int(response.get("pages") or page)
            if page >= total_pages:
                break
            page += 1

        if status is not None:
            return self.find_job_by_code(code, status=None)

        logger.warning("Quickin job not found code=%s", wanted)
        return None

    @staticmethod
    def get_first_stage(job: dict[str, Any]) -> dict[str, Any] | None:
        stages = job.get("stages") or []
        if not isinstance(stages, list) or not stages:
            return None
        first_stage = stages[0]
        return first_stage if isinstance(first_stage, dict) else None

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        authenticated: bool = True,
        raw_body: bytes | None = None,
        content_type: str = "application/json",
    ) -> dict[str, Any]:
        retry_delays = [10, 30, 60]
        for attempt in range(len(retry_delays) + 1):
            try:
                return self._send_request(
                    method,
                    path,
                    payload,
                    authenticated=authenticated,
                    raw_body=raw_body,
                    content_type=content_type,
                )
            except HTTPError as error:
                if error.code != 429 or attempt >= len(retry_delays):
                    error_body = error.read().decode("utf-8", errors="replace")
                    logger.error(
                        "Quickin API error method=%s path=%s status=%s body=%s",
                        method,
                        path,
                        error.code,
                        error_body,
                    )
                    raise QuickinApiError(
                        f"Quickin API returned {error.code} for {method} {path}: {error_body}"
                    ) from error

                logger.warning(
                    "Quickin API rate limited method=%s path=%s attempt=%s sleeping=%ss",
                    method,
                    path,
                    attempt + 1,
                    retry_delays[attempt],
                )
                time.sleep(retry_delays[attempt])

        raise QuickinApiError(f"Quickin API rate limit did not clear for {method} {path}")

    def _send_request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        authenticated: bool = True,
        raw_body: bytes | None = None,
        content_type: str = "application/json",
    ) -> dict[str, Any]:
        url = f"{self.config.api_base}{path}"
        body = raw_body
        if body is None and payload is not None:
            body = json.dumps(payload).encode("utf-8")

        headers = {
            "Accept": "application/json",
            "Content-Type": content_type,
        }
        if authenticated:
            headers["Authorization"] = f"Bearer {self.config.token}"

        request = Request(url, data=body, method=method, headers=headers)

        try:
            logger.debug("Quickin request method=%s path=%s has_payload=%s", method, path, payload is not None)
            with urlopen(request, timeout=30) as response:
                response_body = response.read().decode("utf-8")
                logger.debug("Quickin response method=%s path=%s status=%s", method, path, response.status)
                if not response_body:
                    return {}
                return json.loads(response_body)
        except HTTPError as error:
            raise error
        except URLError as error:
            raise QuickinApiError(f"Could not connect to Quickin API: {error}") from error
        except json.JSONDecodeError as error:
            raise QuickinApiError(f"Quickin API returned invalid JSON for {method} {path}") from error
