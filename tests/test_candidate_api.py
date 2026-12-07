from types import SimpleNamespace

from app import api
from app.services import CandidateProfile


def test_candidate_list_includes_creation_timestamp(monkeypatch):
    candidate = CandidateProfile(
        id="candidate-1",
        name="New Candidate",
        created_at="2026-12-07T12:00:00+00:00",
    )
    repository = SimpleNamespace(list_candidates=lambda: [candidate])
    monkeypatch.setattr(api, "get_repository", lambda: repository)

    assert api.list_candidates() == [
        {
            "id": "candidate-1",
            "name": "New Candidate",
            "email": "N/A",
            "skills": [],
            "created_at": "2026-12-07T12:00:00+00:00",
        }
    ]
