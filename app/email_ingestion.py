from __future__ import annotations

import base64
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

from app.demo_pipeline import _extract_resume_text
from app.services import CandidateProfile

SUPPORTED_RESUME_SUFFIXES = {".pdf", ".docx", ".txt", ".md", ".csv"}
MAX_EMAIL_ATTACHMENT_BYTES = 10 * 1024 * 1024


@dataclass
class EmailAttachment:
    name: str
    content_type: str
    content_bytes: str


def extract_resume_text(attachment: Dict[str, Any]) -> str:
    content_bytes = attachment.get("contentBytes", "")
    content_type = attachment.get("contentType", "")
    name = attachment.get("name", "")

    if not content_bytes:
        return ""

    decoded_bytes = base64.b64decode(content_bytes.encode("utf-8"))

    if content_type.lower().startswith("text/") or name.lower().endswith((".txt", ".md", ".csv")):
        return decoded_bytes.decode("utf-8", errors="ignore").strip()

    suffix = Path(name).suffix.lower()
    if suffix in {".pdf", ".docx"}:
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
                temp_file.write(decoded_bytes)
                temp_path = Path(temp_file.name)
            return _extract_resume_text(temp_path)
        finally:
            if temp_path and temp_path.exists():
                temp_path.unlink(missing_ok=True)

    return decoded_bytes.decode("utf-8", errors="ignore").strip()


def extract_resume_attachments(
    attachments: list[Dict[str, Any]],
) -> list[tuple[str, str, bytes]]:
    resumes: list[tuple[str, str, bytes]] = []
    for attachment in attachments:
        name = attachment.get("name", "")
        if not isinstance(name, str) or Path(name).suffix.lower() not in SUPPORTED_RESUME_SUFFIXES:
            continue

        encoded_content = attachment.get("contentBytes", "")
        if not isinstance(encoded_content, str) or not encoded_content:
            continue
        try:
            content = base64.b64decode(encoded_content, validate=True)
        except (ValueError, TypeError):
            continue
        if not content or len(content) > MAX_EMAIL_ATTACHMENT_BYTES:
            continue

        content_type = attachment.get("contentType", "application/octet-stream")
        if not isinstance(content_type, str) or not content_type:
            content_type = "application/octet-stream"
        resumes.append((Path(name).name, content_type, content))
    return resumes


def process_email_message(message: Dict[str, Any]) -> CandidateProfile:
    sender = message.get("from", {}).get("emailAddress", {})
    sender_email = sender.get("address", "")
    sender_name = sender.get("name", "Alice Applicant")

    subject = message.get("subject", "")
    body = message.get("body", {}).get("content", "")

    attachments = message.get("attachments", [])
    extracted_resumes = [extract_resume_text(item) for item in attachments]
    resume_text = "\n".join(text for text in extracted_resumes if text)

    if not resume_text:
        resume_text = body.strip()

    candidate = CandidateProfile(
        id=f"candidate-{message.get('id', 'unknown')}",
        name=sender_name,
        email=sender_email,
        phone="",
        resume_text=resume_text,
        skills=[],
    )

    if subject:
        candidate.skills = [subject]

    return candidate
