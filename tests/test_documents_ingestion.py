import os
import uuid
from io import BytesIO

import httpx
import pytest
from app.core.config import get_settings
from app.core.database import get_session_factory
from app.integrations.storage.factory import get_storage_provider
from app.modules.ingestion.parsers import parse_docx, parse_pptx, parse_xlsx
from app.modules.users.models import User
from docx import Document as DocxDocument
from openpyxl import Workbook
from pptx import Presentation
from sqlalchemy import delete


def _build_sample_docx() -> bytes:
    doc = DocxDocument()
    doc.add_heading("Binary Trees", level=1)
    doc.add_paragraph("A binary search tree maintains sorted order for fast lookup.")
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _build_sample_pptx() -> bytes:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Dynamic Programming"
    slide.placeholders[1].text = "Memoization stores overlapping subproblem results."
    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _build_sample_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Complexity"
    ws.append(["Algorithm", "Time", "Space"])
    ws.append(["Merge Sort", "O(n log n)", "O(n)"])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_office_parsers_extract_structured_sections() -> None:
    docx_res = parse_docx(_build_sample_docx())
    assert "binary search tree" in docx_res.full_text.lower()
    assert docx_res.sections[0].section_title == "Binary Trees"

    pptx_res = parse_pptx(_build_sample_pptx())
    assert "memoization" in pptx_res.full_text.lower()
    assert pptx_res.page_count == 1

    xlsx_res = parse_xlsx(_build_sample_xlsx())
    assert "Merge Sort" in xlsx_res.full_text
    assert xlsx_res.sections[0].section_title == "Sheet: Complexity"


@pytest.mark.asyncio
async def test_document_upload_pipeline_isolation_retry_and_cleanup(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INGESTION_EXECUTION_MODE", "background")
    get_settings.cache_clear()
    get_storage_provider.cache_clear()

    owner_email = f"docowner.{uuid.uuid4().hex[:8]}@neurolearn.dev"
    outsider_email = f"docout.{uuid.uuid4().hex[:8]}@neurolearn.dev"

    try:
        r1 = await client.post(
            "/api/v1/auth/register",
            json={"email": owner_email, "password": "Password123!", "full_name": "Doc Owner"},
        )
        r2 = await client.post(
            "/api/v1/auth/register",
            json={
                "email": outsider_email,
                "password": "Password123!",
                "full_name": "Doc Outsider",
            },
        )
        assert r1.status_code == 201 and r2.status_code == 201
        owner_headers = {"Authorization": f"Bearer {r1.json()['tokens']['access_token']}"}
        outsider_headers = {"Authorization": f"Bearer {r2.json()['tokens']['access_token']}"}

        ws = await client.post(
            "/api/v1/workspaces",
            headers=owner_headers,
            json={"name": "Algorithms Lab", "category": "computer_science", "color": "blue"},
        )
        assert ws.status_code == 201
        ws_id = ws.json()["id"]

        # 1. Batch upload DOCX + PPTX + XLSX
        files = [
            (
                "files",
                (
                    "trees.docx",
                    _build_sample_docx(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
            (
                "files",
                (
                    "dp.pptx",
                    _build_sample_pptx(),
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                ),
            ),
            (
                "files",
                (
                    "complexity.xlsx",
                    _build_sample_xlsx(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            ),
        ]
        upload_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            headers=owner_headers,
            files=files,
        )
        assert upload_res.status_code == 201, upload_res.text
        uploaded_docs = upload_res.json()["documents"]
        assert len(uploaded_docs) == 3

        # 2. Verify async background task processed DOCX to completed with real extracted text
        docx_id = uploaded_docs[0]["id"]
        detail = await client.get(
            f"/api/v1/workspaces/{ws_id}/documents/{docx_id}",
            headers=owner_headers,
        )
        assert detail.status_code == 200
        detail_body = detail.json()
        assert detail_body["status"] == "completed"
        assert detail_body["progress_percent"] == 100
        assert detail_body["word_count"] > 5
        assert "binary search tree" in (detail_body["extracted_text_preview"] or "").lower()
        assert detail_body["latest_version"]["version_number"] == 1

        # 3. Duplicate upload in same workspace is skipped cleanly
        dup_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            headers=owner_headers,
            files=[files[0]],
        )
        assert dup_res.status_code == 201
        assert dup_res.json()["documents"] == []
        assert dup_res.json()["skipped_duplicates"] == ["trees.docx"]

        # 4. Spoofed PDF signature rejected with 400
        fake_pdf = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/upload",
            headers=owner_headers,
            files=[("files", ("fake.pdf", b"not-a-real-pdf", "application/pdf"))],
        )
        assert fake_pdf.status_code == 400
        assert fake_pdf.json()["error"]["code"] == "INVALID_FILE_SIGNATURE"

        # 5. Manual text ingestion succeeds end-to-end
        manual = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/text",
            headers=owner_headers,
            json={
                "title": "Stack Notes",
                "content": "A stack follows Last-In First-Out (LIFO) ordering for push and pop.",
            },
        )
        assert manual.status_code == 201
        manual_id = manual.json()["id"]
        manual_detail = await client.get(
            f"/api/v1/workspaces/{ws_id}/documents/{manual_id}",
            headers=owner_headers,
        )
        assert manual_detail.json()["status"] == "completed"

        # 6. YouTube URL fails honestly when no STT provider is configured, and retry is allowed
        yt = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/url",
            headers=owner_headers,
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "title": "Graph Lecture",
            },
        )
        assert yt.status_code == 201
        yt_id = yt.json()["id"]
        yt_detail = await client.get(
            f"/api/v1/workspaces/{ws_id}/documents/{yt_id}",
            headers=owner_headers,
        )
        assert yt_detail.json()["status"] == "failed"
        assert "transcript" in (yt_detail.json()["error_message"] or "").lower()

        retry = await client.post(
            f"/api/v1/workspaces/{ws_id}/documents/{yt_id}/retry",
            headers=owner_headers,
        )
        assert retry.status_code == 200

        # 7. Outsider CANNOT list or inspect Owner's documents
        assert (
            await client.get(
                f"/api/v1/workspaces/{ws_id}/documents",
                headers=outsider_headers,
            )
        ).status_code == 404
        assert (
            await client.get(
                f"/api/v1/workspaces/{ws_id}/documents/{docx_id}",
                headers=outsider_headers,
            )
        ).status_code == 404

        # 8. Delete removes document & stored file cleanly
        for doc_id in [d["id"] for d in uploaded_docs] + [manual_id, yt_id]:
            del_res = await client.delete(
                f"/api/v1/workspaces/{ws_id}/documents/{doc_id}",
                headers=owner_headers,
            )
            assert del_res.status_code == 204
    finally:
        os.environ.pop("INGESTION_EXECUTION_MODE", None)
        get_settings.cache_clear()
        get_storage_provider.cache_clear()
        session_factory = get_session_factory()
        async with session_factory() as db:
            await db.execute(delete(User).where(User.email.in_([owner_email, outsider_email])))
            await db.commit()
