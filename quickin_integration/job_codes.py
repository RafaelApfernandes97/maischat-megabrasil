from __future__ import annotations

import json
from pathlib import Path
from typing import Any


JOB_CODE_FIELDS = ("job_code", "vaga_codigo", "codigo_vaga")


def normalize_job_code(value: str) -> str:
    code = value.strip().upper()
    if not code:
        return code
    return code if code.startswith("#") else f"#{code}"


def load_job_code_map(path: Path | None) -> dict[str, str]:
    if path is None or not path.exists():
        return {}

    data = json.loads(path.read_text(encoding="utf-8"))
    raw_mapping = _parse_mapping(data)
    return {normalize_job_code(code): str(job_id).strip() for code, job_id in raw_mapping.items()}


def resolve_job_code(candidate: dict[str, Any], job_code_map: dict[str, str]) -> tuple[str | None, str | None]:
    job_code = get_job_code(candidate)
    if not job_code:
        return None, None

    normalized = normalize_job_code(job_code)
    job_id = job_code_map.get(normalized)
    return normalized, job_id


def get_job_code(candidate: dict[str, Any]) -> str | None:
    for field in JOB_CODE_FIELDS:
        value = candidate.get(field)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def remove_job_code_fields(candidate: dict[str, Any]) -> None:
    for field in JOB_CODE_FIELDS:
        candidate.pop(field, None)


def _parse_mapping(data: Any) -> dict[str, str]:
    if isinstance(data, dict):
        return {str(code): str(job_id) for code, job_id in data.items()}

    if isinstance(data, list):
        mapping = {}
        for index, item in enumerate(data):
            if not isinstance(item, dict):
                raise ValueError(f"job code map item #{index + 1} must be an object")

            code = item.get("code") or item.get("job_code") or item.get("codigo_vaga")
            job_id = item.get("job_id") or item.get("id")
            if not code or not job_id:
                raise ValueError(f"job code map item #{index + 1} must have code and job_id")

            mapping[str(code)] = str(job_id)
        return mapping

    raise ValueError("job code map must be an object or a list of objects")
