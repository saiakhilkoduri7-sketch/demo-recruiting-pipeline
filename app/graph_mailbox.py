from __future__ import annotations

import json
import logging
from functools import lru_cache
from threading import Lock
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from typing import Any, Callable, Dict, List

import msal

from app.email_ingestion import process_email_message
from app.database import CandidateRepository
from app.services import CandidateProfile

logger = logging.getLogger(__name__)


def _log_ingest_failure(stage: str, error: Exception) -> None:
    http_status = getattr(error, "code", None)
    if not isinstance(http_status, int):
        http_status = None
    logger.error(
        "Shared mailbox ingest failed at stage=%s error_type=%s http_status=%s",
        stage,
        type(error).__name__,
        http_status,
    )


class GraphTokenError(RuntimeError):
    def __init__(self, error_code: str):
        self.error_code = error_code
        super().__init__(f"Microsoft Graph token acquisition failed ({error_code}).")


class GraphTokenProvider:
    def __init__(self, tenant_id: str, client_id: str, client_secret: str):
        self._application = msal.ConfidentialClientApplication(
            client_id=client_id,
            authority=f"https://login.microsoftonline.com/{tenant_id}",
            client_credential=client_secret,
        )
        self._lock = Lock()

    def get_access_token(self) -> str:
        with self._lock:
            result = self._application.acquire_token_for_client(
                scopes=["https://graph.microsoft.com/.default"]
            )
        access_token = result.get("access_token")
        if access_token:
            return access_token
        raise GraphTokenError(str(result.get("error", "unknown_error")))


@lru_cache(maxsize=1)
def get_graph_token_provider(
    tenant_id: str,
    client_id: str,
    client_secret: str,
) -> GraphTokenProvider:
    return GraphTokenProvider(tenant_id, client_id, client_secret)


class GraphMailboxClient:
    def __init__(self, access_token: str, http_get_fn: Callable[[str, Dict[str, str]], Dict[str, Any]] | None = None):
        self.access_token = access_token
        self.http_get_fn = http_get_fn or self._default_http_get

    def _default_http_get(self, path: str, headers: Dict[str, str]) -> Dict[str, Any]:
        url = f"https://graph.microsoft.com/v1.0{path}"
        if urlsplit(url).scheme != "https":
            raise ValueError("Microsoft Graph requests must use HTTPS.")

        request = Request(
            url,
            headers=headers,
            method="GET",
        )
        with urlopen(request, timeout=30) as response:  # nosec B310 - URL is fixed to Microsoft Graph HTTPS.
            return json.loads(response.read().decode("utf-8"))

    def fetch_enriched_messages(self, mailbox_address: str, top: int = 10) -> List[Dict[str, Any]]:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

        messages_path = f"/users/{mailbox_address}/messages?$top={top}&$filter=isRead%20eq%20false"
        messages_response = self.http_get_fn(messages_path, headers)
        messages = messages_response.get("value", [])

        enriched_messages: List[Dict[str, Any]] = []
        for message in messages:
            message_id = message.get("id")
            if not message_id:
                continue

            message_path = f"/users/{mailbox_address}/messages/{message_id}"
            enriched_message = self.http_get_fn(message_path, headers)

            attachments_path = f"/users/{mailbox_address}/messages/{message_id}/attachments"
            attachments_response = self.http_get_fn(attachments_path, headers)
            enriched_message["attachments"] = attachments_response.get("value", [])
            enriched_messages.append(enriched_message)

        return enriched_messages


def extract_candidates_from_messages(messages: List[Dict[str, Any]]) -> List[CandidateProfile]:
    return [process_email_message(message) for message in messages]


def ingest_mailbox_candidates(
    client: GraphMailboxClient,
    repository: CandidateRepository,
    mailbox_address: str,
    top: int = 10,
) -> Dict[str, int]:
    try:
        messages = client.fetch_enriched_messages(mailbox_address, top=top)
    except Exception as exc:
        _log_ingest_failure("graph_fetch", exc)
        raise

    try:
        candidates = extract_candidates_from_messages(messages)
    except Exception as exc:
        _log_ingest_failure("resume_processing", exc)
        raise

    stored = 0
    skipped = 0

    try:
        for candidate in candidates:
            if not candidate.resume_text.strip():
                skipped += 1
                continue
            repository.save_candidate(candidate)
            stored += 1
    except Exception as exc:
        _log_ingest_failure("database_save", exc)
        raise

    return {
        "messages_received": len(messages),
        "candidates_stored": stored,
        "messages_skipped": skipped,
    }
