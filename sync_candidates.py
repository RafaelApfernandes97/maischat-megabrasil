from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from quickin_integration.client import QuickinApiError, QuickinClient
from quickin_integration.config import load_config
from quickin_integration.job_codes import (
    get_job_code,
    load_job_code_map,
    normalize_job_code,
    remove_job_code_fields,
    resolve_job_code,
)
from quickin_integration.pdf_resume import build_candidate_pdf
from quickin_integration.validation import CandidateValidationError, validate_candidate


UPDATE_ID_FIELDS = ("quickin_id", "id")
LOCAL_ONLY_FIELDS = ("require_first_stage", "fail_on_stage_mismatch")
PUBLIC_APPLICATION_FIELDS = {
    "name",
    "email",
    "phones",
    "country",
    "region",
    "city",
    "neighborhood",
    "address",
    "zipcode",
    "headline",
    "summary",
    "salary",
    "position_category",
    "experience_level",
    "disability",
    "disability_comment",
    "pages",
    "job_id",
    "gdpr_consent",
    "resume_media_id",
    "photo_media_id",
    "experiences",
    "educations",
    "languages",
}
logger = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync candidates to Quickin.")
    parser.add_argument("file", nargs="?", help="Path to a JSON file with one candidate or a list")
    parser.add_argument("--dry-run", action="store_true", help="Validate and show actions without sending")
    parser.add_argument(
        "--job-map",
        help="Path to a JSON file mapping vacancy codes, like #SOS1601, to Quickin job_id values",
    )
    parser.add_argument("--resources", action="store_true", help="Print Quickin resources and exit")
    args = parser.parse_args()

    try:
        if args.resources:
            config = load_config()
            client = QuickinClient(config)
            resources = client.get_resources()
            print(json.dumps(resources, indent=2, ensure_ascii=False))
            return 0

        if not args.file:
            parser.error("the following arguments are required unless --resources is used: file")

        candidates = load_candidates(Path(args.file))
        job_code_map = load_job_code_map(get_job_map_path(args.job_map))
        client = None if args.dry_run else QuickinClient(load_config())
        results = sync_candidates(client, candidates, job_code_map, dry_run=args.dry_run)

        print(json.dumps(results, indent=2, ensure_ascii=False))
        return 0
    except (RuntimeError, CandidateValidationError, QuickinApiError, OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


def load_candidates(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list) and all(isinstance(item, dict) for item in data):
        return data
    raise ValueError("JSON must be an object or a list of objects")


def sync_candidates(
    client: QuickinClient | None,
    candidates: list[dict[str, Any]],
    job_code_map: dict[str, str] | None = None,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    results = []
    job_code_map = job_code_map or {}

    for index, candidate in enumerate(candidates):
        logger.info("Preparing candidate index=%s name=%s", index, candidate.get("name"))
        validate_candidate(candidate, index)
        candidate_id = get_update_id(candidate)
        if not candidate_id and not str(candidate.get("email") or "").strip():
            raise CandidateValidationError(
                f"Candidate #{index + 1}: email is required for Quickin public applications"
            )
        job_code = get_job_code(candidate)
        job = find_job_for_candidate(candidate, job_code_map, client)
        payload = build_payload(candidate, job_code_map, client, job)
        action = "update" if candidate_id else "create"
        logger.info(
            "Candidate prepared index=%s action=%s job_code=%s job_id=%s",
            index,
            action,
            job_code,
            payload.get("job_id"),
        )

        if dry_run:
            results.append(
                {
                    "index": index,
                    "action": action,
                    "candidate_id": candidate_id,
                    "job_code": job_code,
                    "job_id": payload.get("job_id"),
                    "name": candidate.get("name"),
                    "status": "validated",
                }
            )
            continue

        if client is None:
            raise RuntimeError("Quickin client is required when dry_run is false")

        if candidate_id:
            logger.info("Updating Quickin candidate candidate_id=%s", candidate_id)
            response = client.update_candidate(candidate_id, payload)
        else:
            resume_source = prepare_public_application_payload(client, payload)
            application_payload = build_public_application_payload(payload)
            logger.info("Creating Quickin application name=%s job_id=%s", candidate.get("name"), payload.get("job_id"))
            response = client.create_application(application_payload)
        logger.info("Quickin candidate response candidate_id=%s", response.get("_id"))

        results.append(
            {
                "index": index,
                "action": action,
                "candidate_id": candidate_id,
                "job_code": job_code,
                "job_id": payload.get("job_id"),
                "name": candidate.get("name"),
                "status": "created" if not candidate_id else "updated",
                "response": response,
            }
        )
        if not candidate_id:
            results[-1]["resume_source"] = resume_source
        warning = ensure_first_stage_when_requested(candidate, job, response)
        if warning:
            results[-1]["warning"] = warning

    return results


def get_update_id(candidate: dict[str, Any]) -> str | None:
    for field in UPDATE_ID_FIELDS:
        value = candidate.get(field)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def get_job_map_path(cli_path: str | None) -> Path | None:
    if cli_path:
        return Path(cli_path)

    env_path = os.getenv("QUICKIN_JOB_CODES_FILE", "").strip()
    if env_path:
        return Path(env_path)

    default_path = Path("job_codes.json")
    return default_path if default_path.exists() else None


def build_payload(
    candidate: dict[str, Any],
    job_code_map: dict[str, str] | None = None,
    client: QuickinClient | None = None,
    job: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = dict(candidate)
    for field in UPDATE_ID_FIELDS:
        payload.pop(field, None)
    for field in LOCAL_ONLY_FIELDS:
        payload.pop(field, None)

    job_code, mapped_job_id = resolve_job_code(candidate, job_code_map or {})
    if job_code and not mapped_job_id and client is not None:
        job = job or client.find_job_by_code(job_code)
        if not job:
            raise ValueError(f"job_code {normalize_job_code(job_code)} was not found in Quickin jobs")
        mapped_job_id = str(job.get("_id", "")).strip()
        if not mapped_job_id:
            raise ValueError(f"job_code {normalize_job_code(job_code)} exists but has no _id")

    remove_job_code_fields(payload)
    if mapped_job_id:
        payload["job_id"] = mapped_job_id
    return payload


def prepare_public_application_payload(client: QuickinClient, payload: dict[str, Any]) -> str:
    payload.setdefault("gdpr_consent", True)
    if payload.get("resume_media_id"):
        return "provided_media_id"

    source = payload.pop("_resume_source", None)
    if isinstance(source, dict):
        try:
            filename, pdf = client.download_resume_file(source)
            resume_source = "protocol_file"
            logger.info("Using candidate PDF from protocol filename=%s", filename)
        except QuickinApiError as error:
            logger.warning("Could not use protocol PDF; generating fallback resume reason=%s", error)
            filename, pdf = build_generated_resume(payload)
            resume_source = "generated_fallback"
    else:
        filename, pdf = build_generated_resume(payload)
        resume_source = "generated"

    media = client.upload_public_media(filename, pdf)
    media_id = media.get("_id")
    if not media_id:
        raise RuntimeError(f"Quickin media upload did not return _id: {media}")
    payload["resume_media_id"] = media_id
    return resume_source


def build_generated_resume(payload: dict[str, Any]) -> tuple[str, bytes]:
    pdf = build_candidate_pdf(payload)
    filename = f"curriculo-{str(payload.get('name', 'candidato')).strip().replace(' ', '-')[:60]}.pdf"
    return filename, pdf


def build_public_application_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep only fields documented by Quickin's public application endpoint."""
    return {
        key: value
        for key, value in payload.items()
        if key in PUBLIC_APPLICATION_FIELDS or key.startswith("job_question_")
    }


def find_job_for_candidate(
    candidate: dict[str, Any],
    job_code_map: dict[str, str] | None,
    client: QuickinClient | None,
) -> dict[str, Any] | None:
    job_code = get_job_code(candidate)
    if not job_code or client is None:
        return None

    job_code_map = job_code_map or {}
    if normalize_job_code(job_code) in job_code_map:
        logger.info("Using local job map for job_code=%s", job_code)
        return None

    logger.info("Resolving job from Quickin job_code=%s", job_code)
    return client.find_job_by_code(job_code)


def ensure_first_stage_when_requested(
    candidate: dict[str, Any],
    job: dict[str, Any] | None,
    response: dict[str, Any],
) -> dict[str, Any] | None:
    if not candidate.get("require_first_stage", True):
        return None

    if job is None:
        return None

    first_stage = QuickinClient.get_first_stage(job)
    if not first_stage:
        return None

    first_stage_id = first_stage.get("_id")
    first_stage_name = first_stage.get("name") or first_stage_id
    placements = response.get("placements") or []
    if not placements:
        return {
            "code": "stage_verification_unavailable",
            "message": (
                "Quickin accepted the public application, but its response did not include placement details."
            ),
            "expected_stage_id": first_stage_id,
            "expected_stage_name": first_stage_name,
        }

    for placement in placements:
        if not isinstance(placement, dict):
            continue

        stage = placement.get("stage_id")
        current_stage_id = stage.get("_id") if isinstance(stage, dict) else stage
        current_stage_name = stage.get("name") if isinstance(stage, dict) else None
        logger.info(
            "Checking placement stage placement_id=%s job_id=%s expected_stage=%s/%s current_stage=%s/%s",
            placement.get("_id"),
            placement.get("job_id"),
            first_stage_id,
            first_stage_name,
            current_stage_id,
            current_stage_name,
        )
        if current_stage_id == first_stage_id:
            return None

    logger.error(
        "Quickin created card outside first stage candidate_id=%s expected_stage=%s/%s placements=%s",
        response.get("_id"),
        first_stage_id,
        first_stage_name,
        placements,
    )
    warning = {
        "code": "stage_mismatch",
        "message": "Quickin created the candidate, but the card was not placed in the first job stage.",
        "expected_stage_id": first_stage_id,
        "expected_stage_name": first_stage_name,
        "placements": placements,
    }
    if candidate.get("fail_on_stage_mismatch", True):
        raise RuntimeError(
            "Quickin created the candidate, but the card was not placed in the first job stage "
            f"({first_stage_name}). Check the candidate manually in Quickin."
        )

    return warning


if __name__ == "__main__":
    raise SystemExit(main())
