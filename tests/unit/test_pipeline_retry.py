from pathlib import Path

from app.ingestion import pipeline


def test_pipeline_retries_failed_file_and_reports_progress(tmp_path, monkeypatch):
    claim_dir = tmp_path / "claims" / "CLM010"
    claim_dir.mkdir(parents=True)
    (claim_dir / "bill.jpg").write_bytes(b"synthetic test content")

    calls = {"count": 0}

    def fake_extract(path: Path, config):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("temporary OCR error")
        return [{
            "source_file": path.name,
            "source_path": str(path),
            "page_number": 1,
            "file_sha256": "test-hash",
            "extraction_method": "mock_ocr",
            "ocr_confidence": 99.0,
            "text": "FINAL BILL\nPatient Name: Test User\nTOTAL 100.00",
        }]

    monkeypatch.setattr(pipeline, "extract_file_pages", fake_extract)
    monkeypatch.setenv("INGEST_FILE_MAX_ATTEMPTS", "2")
    monkeypatch.setenv("INGEST_RETRY_BASE_SECONDS", "0")
    progress = []

    result = pipeline.ingest_claim(
        claim_dir,
        tmp_path / "processed",
        progress_callback=lambda current, total, message: progress.append((current, total, message)),
    )

    assert calls["count"] == 2
    assert result["files_processed"] == 1
    assert result["files_failed"] == 0
    assert result["files"][0]["attempts"] == 2
    assert progress
    assert (tmp_path / "processed" / "CLM010.json").exists()
