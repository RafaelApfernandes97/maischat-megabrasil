from __future__ import annotations

from typing import Any


ALLOWED_GENDERS = {"male", "female", "other", "prefer_not_to_say"}
ALLOWED_DISABILITIES = {"hearing", "vision", "intellectual", "physical"}


class CandidateValidationError(ValueError):
    pass


def validate_candidate(candidate: dict[str, Any], index: int | None = None) -> None:
    prefix = f"Candidate #{index + 1}: " if index is not None else ""

    name = candidate.get("name")
    if not isinstance(name, str) or not 2 <= len(name.strip()) <= 100:
        raise CandidateValidationError(prefix + "name is required and must have 2-100 chars")

    _validate_optional_string(candidate, "email", 2, 255, prefix)
    _validate_optional_enum(candidate, "gender", ALLOWED_GENDERS, prefix)
    _validate_optional_string(candidate, "address", 0, 200, prefix)
    _validate_optional_string(candidate, "headline", 0, 120, prefix)
    _validate_optional_string(candidate, "summary", 0, 3200, prefix)
    _validate_optional_string(candidate, "disability_comment", 0, 500, prefix)

    salary = candidate.get("salary")
    if salary is not None:
        if not isinstance(salary, (int, float)) or not 0 <= salary <= 99999999:
            raise CandidateValidationError(prefix + "salary must be a number between 0 and 99999999")

    phones = candidate.get("phones")
    if phones is not None:
        _validate_string_list(phones, "phones", 2, 30, prefix)

    pages = candidate.get("pages")
    if pages is not None:
        _validate_string_list(pages, "pages", 2, 500, prefix)

    tags = candidate.get("tags")
    if tags is not None:
        _validate_string_list(tags, "tags", 1, 255, prefix)

    disabilities = candidate.get("disability")
    if disabilities is not None:
        if not isinstance(disabilities, list):
            raise CandidateValidationError(prefix + "disability must be a list")
        invalid = [item for item in disabilities if item not in ALLOWED_DISABILITIES]
        if invalid:
            raise CandidateValidationError(prefix + f"invalid disability values: {invalid}")

    for exp_index, experience in enumerate(candidate.get("experiences") or []):
        _validate_required_object(experience, "experiences", exp_index, prefix)
        _validate_nested_required_string(experience, "company", "experiences", exp_index, 2, 100, prefix)
        _validate_nested_required_string(experience, "position", "experiences", exp_index, 2, 100, prefix)
        _validate_nested_optional_string(experience, "attributes", "experiences", exp_index, 0, 3200, prefix)

    for edu_index, education in enumerate(candidate.get("educations") or []):
        _validate_required_object(education, "educations", edu_index, prefix)
        _validate_nested_required_string(education, "course", "educations", edu_index, 2, 100, prefix)
        _validate_nested_optional_string(education, "institution", "educations", edu_index, 0, 100, prefix)

    for lang_index, language in enumerate(candidate.get("languages") or []):
        _validate_required_object(language, "languages", lang_index, prefix)
        if not isinstance(language.get("language"), str) or not language["language"].strip():
            raise CandidateValidationError(prefix + f"languages[{lang_index}].language is required")
        level = language.get("level")
        if not isinstance(level, int) or not 1 <= level <= 4:
            raise CandidateValidationError(prefix + f"languages[{lang_index}].level must be 1-4")


def _validate_optional_string(
    candidate: dict[str, Any],
    field: str,
    min_length: int,
    max_length: int,
    prefix: str,
) -> None:
    value = candidate.get(field)
    if value is None:
        return
    if not isinstance(value, str) or not min_length <= len(value.strip()) <= max_length:
        raise CandidateValidationError(
            prefix + f"{field} must be a string with {min_length}-{max_length} chars"
        )


def _validate_optional_enum(
    candidate: dict[str, Any],
    field: str,
    allowed: set[str],
    prefix: str,
) -> None:
    value = candidate.get(field)
    if value is not None and value not in allowed:
        allowed_values = ", ".join(sorted(allowed))
        raise CandidateValidationError(prefix + f"{field} must be one of: {allowed_values}")


def _validate_string_list(
    value: Any,
    field: str,
    min_length: int,
    max_length: int,
    prefix: str,
) -> None:
    if not isinstance(value, list):
        raise CandidateValidationError(prefix + f"{field} must be a list")

    for item_index, item in enumerate(value):
        if not isinstance(item, str) or not min_length <= len(item.strip()) <= max_length:
            raise CandidateValidationError(
                prefix + f"{field}[{item_index}] must have {min_length}-{max_length} chars"
            )


def _validate_required_object(value: Any, field: str, index: int, prefix: str) -> None:
    if not isinstance(value, dict):
        raise CandidateValidationError(prefix + f"{field}[{index}] must be an object")


def _validate_nested_required_string(
    value: dict[str, Any],
    field: str,
    parent: str,
    index: int,
    min_length: int,
    max_length: int,
    prefix: str,
) -> None:
    raw_value = value.get(field)
    if not isinstance(raw_value, str) or not min_length <= len(raw_value.strip()) <= max_length:
        raise CandidateValidationError(
            prefix + f"{parent}[{index}].{field} must have {min_length}-{max_length} chars"
        )


def _validate_nested_optional_string(
    value: dict[str, Any],
    field: str,
    parent: str,
    index: int,
    min_length: int,
    max_length: int,
    prefix: str,
) -> None:
    raw_value = value.get(field)
    if raw_value is None:
        return
    if not isinstance(raw_value, str) or not min_length <= len(raw_value.strip()) <= max_length:
        raise CandidateValidationError(
            prefix + f"{parent}[{index}].{field} must have {min_length}-{max_length} chars"
        )
