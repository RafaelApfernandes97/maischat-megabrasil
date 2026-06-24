from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlparse

from .job_codes import normalize_job_code


EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
PHONE_RE = re.compile(r"(?:\+?55\s*)?(?:\(?\d{2}\)?\s*)?(?:9\s*)?\d{4}[-\s]?\d{4}")
CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
FALLBACK_EMAIL_DOMAIN = "sem-email.invalid"


def conversation_to_candidate(payload: dict[str, Any]) -> dict[str, Any]:
    entry = payload.get("entry") if isinstance(payload.get("entry"), dict) else payload
    contact = entry.get("contact") if isinstance(entry.get("contact"), dict) else {}
    address = contact.get("address") if isinstance(contact.get("address"), dict) else {}
    messages = entry.get("messages") if isinstance(entry.get("messages"), list) else []
    transcript = build_transcript(messages)

    name = first_text(
        find_labeled_value(transcript, ("nome", "nome completo")),
        contact.get("name"),
    ) or ""
    email = first_text(
        find_labeled_value(transcript, ("email", "e-mail")),
        find_email(transcript),
        contact.get("email"),
    )
    phone = first_text(
        find_labeled_value(transcript, ("telefone", "celular", "whatsapp")),
        contact.get("whatsappId"),
        find_phone(transcript),
    )
    job_code = extract_job_code(entry)
    resume_source = extract_resume_source(messages)

    candidate: dict[str, Any] = {
        "name": name,
        "phones": [digits_only(phone)] if phone else [],
        "country": "BR",
        "region": first_text(find_labeled_value(transcript, ("estado", "uf")), address.get("estado")),
        "city": first_text(find_labeled_value(transcript, ("cidade",)), address.get("cidade")),
        "neighborhood": first_text(find_labeled_value(transcript, ("bairro",)), address.get("bairro")),
        "address": first_text(find_labeled_value(transcript, ("endereco", "endereço")), address.get("logradouro")),
        "zipcode": digits_only(first_text(find_labeled_value(transcript, ("cep",)), address.get("cep")) or ""),
        "headline": first_text(find_labeled_value(transcript, ("cargo", "profissao", "profissão")), None),
        "summary": build_summary(entry, transcript),
        "custom_fields": {
            "conversation_id": entry.get("_id"),
            "protocol_number": entry.get("protocol_number"),
            "chat_id": entry.get("chatId"),
            "source_event": payload.get("event"),
        },
        "require_first_stage": True,
        "fail_on_stage_mismatch": False,
    }

    if email:
        candidate["email"] = email.strip()
    elif phone:
        candidate["email"] = build_fallback_email(phone)
        candidate["custom_fields"]["email_generated_from_phone"] = True
    if job_code:
        candidate["job_code"] = job_code
    if resume_source:
        candidate["_resume_source"] = resume_source

    cpf = find_labeled_value(transcript, ("cpf",)) or find_cpf(transcript)
    if cpf:
        candidate["custom_fields"]["cpf"] = digits_only(cpf)

    clean_empty(candidate)
    return candidate


def extract_job_code(entry: dict[str, Any]) -> str | None:
    tags = entry.get("tags")
    if not isinstance(tags, list):
        return None

    fallback = None
    for item in tags:
        if not isinstance(item, dict):
            continue
        tag = str(item.get("tag", "")).strip()
        if not tag:
            continue
        if fallback is None:
            fallback = tag
        if tag.startswith("#") or re.search(r"[A-Z]{2,}\d+", tag, re.IGNORECASE):
            return normalize_job_code(tag)

    return normalize_job_code(fallback) if fallback else None


def build_transcript(messages: list[Any]) -> str:
    parts = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("message_type") != "text":
            continue
        text = str(message.get("message", "")).strip()
        if text:
            direction = message.get("direction") or "unknown"
            parts.append(f"{direction}: {text}")
    return "\n".join(parts)


def extract_resume_source(messages: list[Any]) -> dict[str, str] | None:
    """Return the newest incoming PDF reference from a Mais Chat conversation."""
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        if message.get("direction") != "incoming" or message.get("message_type") != "file":
            continue

        file_url = str(message.get("fileData") or "").strip()
        if not file_url:
            continue

        parsed = urlparse(file_url)
        filename = PurePosixPath(unquote(parsed.path)).name
        if not filename.lower().endswith(".pdf"):
            continue

        return {"url": file_url, "filename": filename[:180]}

    return None


def build_summary(entry: dict[str, Any], transcript: str) -> str:
    protocol = entry.get("protocol_number") or entry.get("_id") or "sem protocolo"
    summary = f"Conversa importada automaticamente. Protocolo: {protocol}."
    if transcript:
        summary = f"{summary}\n\nTranscricao:\n{transcript}"
    return summary[:3200]


def find_labeled_value(text: str, labels: tuple[str, ...]) -> str | None:
    for label in labels:
        pattern = re.compile(
            rf"(?:^|\n)\s*(?:incoming:\s*)?{re.escape(label)}\s*[:=-]\s*(.+)",
            re.IGNORECASE,
        )
        match = pattern.search(text)
        if match:
            value = match.group(1).strip()
            if value:
                return value
    return None


def find_email(text: str) -> str | None:
    match = EMAIL_RE.search(text)
    return match.group(0) if match else None


def find_phone(text: str) -> str | None:
    match = PHONE_RE.search(text)
    return match.group(0) if match else None


def find_cpf(text: str) -> str | None:
    match = CPF_RE.search(text)
    return match.group(0) if match else None


def first_text(*values: Any) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def digits_only(value: str) -> str:
    return "".join(char for char in value if char.isdigit())


def build_fallback_email(phone: str) -> str:
    digits = digits_only(phone)
    if not digits:
        raise ValueError("candidate must have an email or phone number")
    return f"whatsapp-{digits}@{FALLBACK_EMAIL_DOMAIN}"


def clean_empty(value: Any) -> None:
    if isinstance(value, dict):
        for key in list(value.keys()):
            item = value[key]
            clean_empty(item)
            if item is None or item == "" or item == [] or item == {}:
                value.pop(key, None)
    elif isinstance(value, list):
        for item in value:
            clean_empty(item)
