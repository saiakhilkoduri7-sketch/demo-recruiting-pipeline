from app.email_ingestion import (
    extract_resume_attachments,
    extract_resume_text,
    process_email_message,
)


def test_extract_resume_text_from_plaintext_attachment():
    attachment = {
        "name": "resume.txt",
        "contentType": "text/plain",
        "contentBytes": "U29tZSBSZXN1bWUgdGV4dA==",
    }

    text = extract_resume_text(attachment)

    assert text == "Some Resume text"


def test_extract_resume_attachments_keeps_supported_original_files():
    resumes = extract_resume_attachments(
        [
            {
                "name": "folder/resume.PDF",
                "contentType": "application/pdf",
                "contentBytes": "UHl0aG9uIFJlc3VtZQ==",
            },
            {
                "name": "notes.exe",
                "contentType": "application/octet-stream",
                "contentBytes": "UHl0aG9uIFJlc3VtZQ==",
            },
            {
                "name": "bad.txt",
                "contentType": "text/plain",
                "contentBytes": "not-base64!",
            },
        ]
    )

    assert resumes == [
        ("resume.PDF", "application/pdf", b"Python Resume"),
    ]


def test_process_email_message_builds_candidate_profile():
    message = {
        "id": "msg-1",
        "subject": "Application for Senior Python Engineer",
        "body": {"content": "Please consider me for this role."},
        "from": {"emailAddress": {"address": "applicant@example.com", "name": "Alice Applicant"}},
        "attachments": [
            {
                "name": "resume.txt",
                "contentType": "text/plain",
                "contentBytes": "U2tpbGxzOiBQeXRob24sIEZhc3RBUEksIFBvc3RncmVTUUw=",
            }
        ],
    }

    candidate = process_email_message(message)

    assert candidate.email == "applicant@example.com"
    assert candidate.name == "Alice Applicant"
    assert candidate.resume_text == "Skills: Python, FastAPI, PostgreSQL"
