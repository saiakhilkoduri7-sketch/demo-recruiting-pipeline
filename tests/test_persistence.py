import sqlite3
from datetime import datetime, timezone

from app.database import CandidateRepository
from app.services import CandidateProfile, JobRequirement, RankedMatch


def test_repository_persists_candidates(tmp_path):
    db_path = tmp_path / "candidates.db"
    repository = CandidateRepository(db_path=str(db_path))

    candidate = CandidateProfile(
        id="c1",
        name="Alice",
        email="alice@example.com",
        phone="555-1234",
        resume_text="Python FastAPI PostgreSQL",
        skills=["Python", "FastAPI", "PostgreSQL"],
    )

    repository.save_candidate(candidate)
    loaded = repository.list_candidates()

    assert len(loaded) == 1
    assert loaded[0].email == "alice@example.com"
    assert loaded[0].skills == ["Python", "FastAPI", "PostgreSQL"]
    assert loaded[0].created_at is not None
    datetime.fromisoformat(loaded[0].created_at)


def test_candidate_creation_timestamp_migrates_existing_database_and_is_preserved(
    tmp_path,
    monkeypatch,
):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db_path = tmp_path / "existing-candidates.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE candidates (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT,
                phone TEXT,
                resume_text TEXT,
                skills TEXT,
                experience_years INTEGER
            )
            """
        )
        connection.execute(
            "INSERT INTO candidates (id, name) VALUES (?, ?)",
            ("existing", "Existing Candidate"),
        )

    repository = CandidateRepository(db_path=str(db_path))
    existing = repository.list_candidates()[0]
    assert existing.created_at is None

    repository.save_candidate(CandidateProfile(id="existing", name="Existing Candidate"))
    refreshed_existing = next(
        candidate
        for candidate in repository.list_candidates()
        if candidate.id == "existing"
    )
    assert refreshed_existing.created_at is not None
    datetime.fromisoformat(refreshed_existing.created_at)

    repository.save_candidate(CandidateProfile(id="new", name="New Candidate"))
    new_candidate = next(
        candidate for candidate in repository.list_candidates() if candidate.id == "new"
    )
    created_at = new_candidate.created_at
    assert created_at is not None
    assert datetime.fromisoformat(created_at).tzinfo == timezone.utc

    repository.save_candidate(CandidateProfile(id="new", name="Updated Candidate"))
    updated_candidate = next(
        candidate for candidate in repository.list_candidates() if candidate.id == "new"
    )
    assert updated_candidate.created_at == created_at

    repository.save_candidate(CandidateProfile(id="existing", name="Existing Candidate"))
    refreshed_again = next(
        candidate
        for candidate in repository.list_candidates()
        if candidate.id == "existing"
    )
    assert refreshed_again.created_at == refreshed_existing.created_at


def test_repository_persists_and_deletes_original_candidate_resumes(tmp_path):
    repository = CandidateRepository(db_path=str(tmp_path / "candidate-files.db"))
    candidate = CandidateProfile(id="candidate-1", name="Alice", resume_text="Python")
    file_contents = b"original resume bytes"

    repository.save_candidate(
        candidate,
        resumes=[("resume-1.pdf", "application/pdf", file_contents)],
    )

    assert repository.list_candidate_resumes("candidate-1") == [
        {
            "id": "candidate-1-0",
            "filename": "resume-1.pdf",
            "content_type": "application/pdf",
        }
    ]
    assert repository.get_candidate_resume("candidate-1", "candidate-1-0") == (
        "resume-1.pdf",
        "application/pdf",
        file_contents,
    )
    assert repository.get_candidate_resume("different-candidate", "candidate-1-0") is None

    repository.delete_candidate("candidate-1")

    assert repository.list_candidate_resumes("candidate-1") == []


def test_repository_persists_job_matches(tmp_path):
    db_path = tmp_path / "matches.db"
    repository = CandidateRepository(db_path=str(db_path))

    job = JobRequirement(
        id="job-1",
        title="Senior Python Engineer",
        description="Python, FastAPI, PostgreSQL, cloud deployment",
    )

    repository.save_job(job)

    ranked = [
        RankedMatch(candidate_id="c1", score=95.0, matched_skills=["python", "fastapi"]),
        RankedMatch(candidate_id="c2", score=60.0, matched_skills=["python"]),
    ]

    repository.save_ranked_matches(job.id, ranked)

    stored = repository.list_ranked_matches(job.id)

    assert len(stored) == 2
    assert stored[0].score == 95.0
    assert stored[0].matched_skills == ["python", "fastapi"]
