from threading import Lock

import pytest
from fastapi import HTTPException

from app import api
from app.graph_mailbox import (
    GraphTokenError,
    GraphTokenProvider,
    get_graph_token_provider,
)


def test_graph_token_provider_uses_msal_client_credentials(monkeypatch):
    calls = {}

    class FakeApplication:
        def acquire_token_for_client(self, scopes):
            calls["scopes"] = scopes
            return {"access_token": "fresh-graph-token"}

    def create_application(**kwargs):
        calls["application"] = kwargs
        return FakeApplication()

    monkeypatch.setattr(
        "app.graph_mailbox.msal.ConfidentialClientApplication",
        create_application,
    )

    provider = GraphTokenProvider("tenant-id", "client-id", "secret-value")

    assert provider.get_access_token() == "fresh-graph-token"
    assert calls == {
        "application": {
            "client_id": "client-id",
            "authority": "https://login.microsoftonline.com/tenant-id",
            "client_credential": "secret-value",
        },
        "scopes": ["https://graph.microsoft.com/.default"],
    }


def test_graph_token_provider_is_cached_by_credentials(monkeypatch):
    applications = []

    def create_application(**kwargs):
        application = object()
        applications.append(application)
        return application

    monkeypatch.setattr(
        "app.graph_mailbox.msal.ConfidentialClientApplication",
        create_application,
    )
    get_graph_token_provider.cache_clear()
    try:
        first = get_graph_token_provider("tenant-id", "client-id", "secret-value")
        second = get_graph_token_provider("tenant-id", "client-id", "secret-value")
    finally:
        get_graph_token_provider.cache_clear()

    assert first is second
    assert len(applications) == 1


def test_graph_token_provider_surfaces_safe_msal_error():
    class FakeApplication:
        def acquire_token_for_client(self, scopes):
            return {
                "error": "invalid_client",
                "error_description": "contains credential details",
            }

    provider = GraphTokenProvider.__new__(GraphTokenProvider)
    provider._application = FakeApplication()
    provider._lock = Lock()

    with pytest.raises(GraphTokenError, match="invalid_client") as exc_info:
        provider.get_access_token()

    assert "credential details" not in str(exc_info.value)


def test_mailbox_ingest_uses_msal_credentials_when_configured(monkeypatch):
    monkeypatch.setattr(api.settings, "graph_tenant_id", "tenant-id")
    monkeypatch.setattr(api.settings, "graph_client_id", "client-id")
    monkeypatch.setattr(api.settings, "graph_client_secret", "secret-value")
    monkeypatch.setattr(api.settings, "graph_access_token", "expired-token")

    class FakeProvider:
        def get_access_token(self):
            return "fresh-token"

    monkeypatch.setattr(
        api,
        "get_graph_token_provider",
        lambda tenant_id, client_id, client_secret: FakeProvider(),
    )
    monkeypatch.setattr(api, "get_repository", lambda: object())

    def ingest(client, repository, mailbox_address, top):
        assert client.access_token == "fresh-token"
        assert mailbox_address == "jobs@example.com"
        assert top == 1
        return {"messages_received": 0, "candidates_stored": 0, "messages_skipped": 0}

    monkeypatch.setattr(api, "ingest_mailbox_candidates", ingest)

    result = api.ingest_mailbox(
        api.MailboxIngestRequest(mailbox_address="jobs@example.com", top=1)
    )

    assert result["messages_received"] == 0


def test_mailbox_ingest_rejects_partial_msal_credentials(monkeypatch):
    monkeypatch.setattr(api.settings, "graph_tenant_id", "tenant-id")
    monkeypatch.setattr(api.settings, "graph_client_id", "")
    monkeypatch.setattr(api.settings, "graph_client_secret", "")

    with pytest.raises(HTTPException) as exc_info:
        api.ingest_mailbox(
            api.MailboxIngestRequest(mailbox_address="jobs@example.com", top=1)
        )

    assert exc_info.value.status_code == 503


def test_mailbox_ingest_falls_back_to_legacy_access_token(monkeypatch):
    monkeypatch.setattr(api.settings, "graph_tenant_id", "")
    monkeypatch.setattr(api.settings, "graph_client_id", "")
    monkeypatch.setattr(api.settings, "graph_client_secret", "")
    monkeypatch.setattr(api.settings, "graph_access_token", "legacy-token")
    monkeypatch.setattr(api, "get_repository", lambda: object())

    def ingest(client, repository, mailbox_address, top):
        assert client.access_token == "legacy-token"
        return {"messages_received": 0, "candidates_stored": 0, "messages_skipped": 0}

    monkeypatch.setattr(api, "ingest_mailbox_candidates", ingest)

    result = api.ingest_mailbox(
        api.MailboxIngestRequest(mailbox_address="jobs@example.com", top=1)
    )

    assert result["messages_received"] == 0
