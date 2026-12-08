import base64
import io
import json
import logging
from time import time
from urllib.error import HTTPError

import pytest

from app.database import CandidateRepository
from app.graph_mailbox import (
    GraphMailboxClient,
    extract_candidates_from_messages,
    ingest_mailbox_candidates,
)


def test_graph_mailbox_client_fetches_enriched_messages():
    responses = {
        "/users/jobs@intensify.com/messages?$top=10&$filter=isRead%20eq%20false": {
            "value": [
                {
                    "id": "msg-1",
                }
            ]
        },
        "/users/jobs@intensify.com/messages/msg-1": {
            "id": "msg-1",
            "subject": "Application for Senior Python Engineer",
            "body": {"content": "Please consider me for this role."},
            "from": {
                "emailAddress": {
                    "address": "applicant@example.com",
                    "name": "Alice Applicant",
                }
            },
        },
        "/users/jobs@intensify.com/messages/msg-1/attachments": {
            "value": [
                {
                    "name": "resume.txt",
                    "contentType": "text/plain",
                    "contentBytes": "U29tZSBSdW1lIHRleHQ=",
                }
            ]
        },
    }

    client = GraphMailboxClient(
        access_token="test-token",
        http_get_fn=lambda path, headers: responses[path],
    )

    messages = client.fetch_enriched_messages("jobs@intensify.com", top=10)

    assert len(messages) == 1
    assert messages[0]["attachments"][0]["name"] == "resume.txt"


def test_extract_candidates_from_messages_builds_profiles():
    messages = [
        {
            "id": "msg-1",
            "subject": "Application for Senior Python Engineer",
            "body": {"content": "Please consider me for this role."},
            "from": {
                "emailAddress": {
                    "address": "applicant@example.com",
                    "name": "Alice Applicant",
                }
            },
            "attachments": [
                {
                    "name": "resume.txt",
                    "contentType": "text/plain",
                    "contentBytes": "U29tZSBSZXN1bWUgdGV4dA==",
                }
            ],
        }
    ]

    candidates = extract_candidates_from_messages(messages)

    assert len(candidates) == 1
    assert candidates[0].email == "applicant@example.com"
    assert candidates[0].resume_text == "Some Resume text"


def test_ingest_mailbox_candidates_persists_resumes(tmp_path):
    message = {
        "id": "msg-1",
        "from": {"emailAddress": {"address": "applicant@example.com", "name": "Alice Applicant"}},
        "attachments": [
            {
                "name": "resume.txt",
                "contentType": "text/plain",
                "contentBytes": "UHl0aG9uIEZhc3RBUEk=",
            }
        ],
    }
    client = GraphMailboxClient(
        access_token="test-token",
        http_get_fn=lambda path, headers: (
            {"value": [message]}
            if "?$top=" in path
            else {"value": [{"name": "resume.txt", "contentType": "text/plain", "contentBytes": "UHl0aG9uIEZhc3RBUEk="}]}
            if path.endswith("/attachments")
            else message
        ),
    )
    repository = CandidateRepository(db_path=str(tmp_path / "candidates.db"))

    result = ingest_mailbox_candidates(client, repository, "jobs@example.com")

    assert result == {"messages_received": 1, "candidates_stored": 1, "messages_skipped": 0}
    assert repository.list_candidates()[0].id == "candidate-msg-1"
    assert repository.list_candidate_resumes("candidate-msg-1") == [
        {
            "id": "candidate-msg-1-0",
            "filename": "resume.txt",
            "content_type": "text/plain",
        }
    ]
    assert repository.get_candidate_resume("candidate-msg-1", "candidate-msg-1-0") == (
        "resume.txt",
        "text/plain",
        b"Python FastAPI",
    )


def test_ingest_logs_safe_graph_failure_diagnostics(caplog):
    class FailingClient:
        def fetch_enriched_messages(self, mailbox_address, top):
            raise RuntimeError("private mailbox details")

    with caplog.at_level(logging.ERROR, logger="app.graph_mailbox"):
        with pytest.raises(RuntimeError, match="private mailbox details"):
            ingest_mailbox_candidates(
                FailingClient(),
                CandidateRepository(db_path=":memory:"),
                "private@example.com",
                top=1,
            )

    assert "stage=graph_fetch" in caplog.text
    assert "error_type=RuntimeError" in caplog.text
    assert "private mailbox details" not in caplog.text
    assert "private@example.com" not in caplog.text


def test_graph_401_logs_safe_operation_and_token_claim_diagnostics(caplog):
    claims = {
        "aud": "https://graph.microsoft.com",
        "roles": ["Mail.Read"],
        "exp": int(time()) + 3600,
    }
    encoded_claims = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    access_token = f"header.{encoded_claims}.signature"

    def reject_request(path, headers):
        raise HTTPError(
            "https://graph.microsoft.com/private-mailbox-path",
            401,
            "Unauthorized",
            {},
            io.BytesIO(
                json.dumps(
                    {
                        "error": {
                            "code": "InvalidAuthenticationToken",
                            "message": "sensitive response text",
                        }
                    }
                ).encode(),
            ),
        )

    client = GraphMailboxClient(access_token, http_get_fn=reject_request)
    with caplog.at_level(logging.ERROR, logger="app.graph_mailbox"):
        with pytest.raises(HTTPError):
            client.fetch_enriched_messages("private@example.com", top=1)

    assert "operation=unread_messages" in caplog.text
    assert "http_status=401" in caplog.text
    assert "error_code=InvalidAuthenticationToken" in caplog.text
    assert "token_audience_is_graph=True" in caplog.text
    assert "token_has_mail_read_role=True" in caplog.text
    assert "private-mailbox-path" not in caplog.text
    assert "private@example.com" not in caplog.text
    assert access_token not in caplog.text
    assert "sensitive response text" not in caplog.text
