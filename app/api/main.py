from __future__ import annotations

import os
import re
import ipaddress
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from app.ingestion.job_store import create_eval_job, create_job, get_eval_metadata, get_job, init_db
from app.ingestion.ocr import SUPPORTED_SUFFIXES

load_dotenv()

CLAIMS_DIR = Path(os.getenv("CLAIMS_DIR", "data/raw/starr_claims_v1/claims"))
DB_PATH = Path(os.getenv("JOBS_DB_PATH", "data/jobs.sqlite3"))
MAX_FILE_BYTES = max(1, int(os.getenv("MAX_UPLOAD_FILE_MB", "50"))) * 1024 * 1024
EVAL_HOOK_ENABLED = os.getenv("EVAL_HOOK_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
CHUNK_BYTES = 1024 * 1024

app = FastAPI(
    title="Starr Health Claims Copilot API",
    version="0.4.0",
    description="Asynchronous document ingestion API. Claim outcomes still require policy adjudication and officer review.",
)
init_db(DB_PATH)


def _validate_claim_id(claim_id: str) -> None:
    if not re.fullmatch(r"CLM[A-Za-z0-9_-]{1,40}", claim_id):
        raise HTTPException(status_code=400, detail="Invalid claim_id format")


def _safe_filename(filename: str | None) -> str:
    # Treat both slash styles as separators so Windows filenames are also safe
    # when the API is deployed on Linux.
    raw_name = (filename or "upload").replace("\\", "/").split("/")[-1]
    suffix = Path(raw_name).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type. Allowed: {', '.join(sorted(SUPPORTED_SUFFIXES))}",
        )
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(raw_name).stem).strip("._") or "document"
    return f"{stem}{suffix}"


def _nonconflicting_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    counter = 2
    while True:
        candidate = directory / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


async def _download_eval_file(client: httpx.AsyncClient, file_url: str, claim_dir: Path) -> Path:
    parsed = urlsplit(file_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise HTTPException(status_code=400, detail="Evaluation file URLs must use HTTPS")
    # Reject obvious local-address targets. Competition files are expected to be
    # served from public HTTPS object storage (e.g. CloudFront).
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith((".local", ".internal")):
        raise HTTPException(status_code=400, detail="Local/private file URLs are not allowed")
    try:
        if not ipaddress.ip_address(host).is_global:
            raise HTTPException(status_code=400, detail="Local/private file URLs are not allowed")
    except ValueError:
        pass
    raw_name = unquote(Path(parsed.path).name) or "claim_document"
    filename = _safe_filename(raw_name)
    destination = _nonconflicting_path(claim_dir, filename)
    response = await client.get(file_url)
    response.raise_for_status()
    final_host = response.url.host.lower() if response.url.host else ""
    if final_host in {"localhost", "127.0.0.1", "::1"} or final_host.endswith((".local", ".internal")):
        raise HTTPException(status_code=400, detail="Redirect to a local/private file URL is not allowed")
    try:
        if final_host and not ipaddress.ip_address(final_host).is_global:
            raise HTTPException(status_code=400, detail="Redirect to a local/private file URL is not allowed")
    except ValueError:
        pass
    content = response.content
    if not content:
        raise HTTPException(status_code=400, detail=f"Downloaded file {filename} is empty")
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"Downloaded file {filename} exceeds upload size limit")
    destination.write_bytes(content)
    return destination


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "starr-claims-ingestion"}


@app.post("/api/eval/claims", status_code=202)
async def enqueue_eval_claim(payload: dict) -> JSONResponse:
    """Competition test hook: download claim files, enqueue and evaluate claim.

    Input contract: claim_id, policy_number, files (HTTPS URLs), network (bool).
    Response contract intentionally contains only status_url.
    Enable explicitly with EVAL_HOOK_ENABLED=true in the deployment environment.
    """
    if not EVAL_HOOK_ENABLED:
        raise HTTPException(status_code=404, detail="Evaluation hook is disabled")

    claim_id = str(payload.get("claim_id", "")).strip()
    policy_number = str(payload.get("policy_number", "")).strip()
    files = payload.get("files")
    network = payload.get("network")
    _validate_claim_id(claim_id)
    if not policy_number:
        raise HTTPException(status_code=400, detail="policy_number is required")
    if not isinstance(files, list) or not files or not all(isinstance(item, str) and item.strip() for item in files):
        raise HTTPException(status_code=400, detail="files must be a non-empty array of HTTPS URLs")
    if not isinstance(network, bool):
        raise HTTPException(status_code=400, detail="network must be true or false")

    claim_dir = CLAIMS_DIR / claim_id
    claim_dir.mkdir(parents=True, exist_ok=True)
    created_paths: list[Path] = []
    try:
        timeout = httpx.Timeout(45.0, connect=15.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            for file_url in files:
                path = await _download_eval_file(client, file_url.strip(), claim_dir)
                created_paths.append(path)
        job_id = create_eval_job(claim_id, claim_dir, policy_number, network, DB_PATH)
    except HTTPException:
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise
    except (httpx.HTTPError, OSError, ValueError) as exc:
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail=f"Could not download evaluation files: {exc}") from exc

    return JSONResponse(status_code=202, content={"status_url": f"/api/eval/claims/{job_id}"})


@app.get("/api/eval/claims/{job_id}")
def eval_claim_status(job_id: str) -> dict:
    """Return the exact asynchronous status/result shape used by the test hook."""
    job = get_job(job_id, DB_PATH)
    if job is None or get_eval_metadata(job_id, DB_PATH) is None:
        raise HTTPException(status_code=404, detail="Evaluation job not found")
    return {
        "status": job["status"],
        "result": job["result"] if job["status"] == "ready" else None,
    }


@app.post("/api/claims/{claim_id}/documents", status_code=202)
async def upload_claim_documents(
    claim_id: str,
    files: list[UploadFile] = File(...),
) -> JSONResponse:
    """Upload multiple claim documents and enqueue asynchronous OCR ingestion."""
    _validate_claim_id(claim_id)
    if not files:
        raise HTTPException(status_code=400, detail="At least one file is required")

    claim_dir = CLAIMS_DIR / claim_id
    claim_dir.mkdir(parents=True, exist_ok=True)
    created_paths: list[Path] = []
    uploaded_names: list[str] = []

    try:
        for upload in files:
            safe_name = _safe_filename(upload.filename)
            destination = _nonconflicting_path(claim_dir, safe_name)
            total = 0
            created_paths.append(destination)
            try:
                with destination.open("wb") as target:
                    while chunk := await upload.read(CHUNK_BYTES):
                        total += len(chunk)
                        if total > MAX_FILE_BYTES:
                            raise HTTPException(
                                status_code=413,
                                detail=f"{safe_name} exceeds {MAX_FILE_BYTES // (1024 * 1024)} MB limit",
                            )
                        target.write(chunk)
            finally:
                await upload.close()
            if total == 0:
                raise HTTPException(status_code=400, detail=f"{safe_name} is empty")
            uploaded_names.append(destination.name)

        job_id = create_job(claim_id, claim_dir, DB_PATH)
    except Exception:
        for path in created_paths:
            path.unlink(missing_ok=True)
        raise

    return JSONResponse(
        status_code=202,
        content={
            "job_id": job_id,
            "status": "queued",
            "uploaded_files": uploaded_names,
            "status_url": f"/api/jobs/{job_id}",
        },
    )


@app.post("/api/claims/{claim_id}/ingest", status_code=202)
def enqueue_existing_claim(claim_id: str) -> JSONResponse:
    """Queue a claim folder already present under CLAIMS_DIR."""
    _validate_claim_id(claim_id)
    claim_dir = CLAIMS_DIR / claim_id
    if not claim_dir.is_dir():
        raise HTTPException(status_code=404, detail="Claim folder was not found")
    if not any(path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES for path in claim_dir.iterdir()):
        raise HTTPException(status_code=400, detail="No supported documents found in claim folder")
    job_id = create_job(claim_id, claim_dir, DB_PATH)
    return JSONResponse(
        status_code=202,
        content={"job_id": job_id, "status": "queued", "status_url": f"/api/jobs/{job_id}"},
    )


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str) -> dict:
    job = get_job(job_id, DB_PATH)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": job["job_id"],
        "claim_id": job["claim_id"],
        "status": job["status"],
        "progress": {
            "current": job["progress_current"],
            "total": job["progress_total"],
        },
        "message": job["message"],
        "result": job["result"] if job["status"] == "ready" else None,
        "error": job["error"] if job["status"] == "failed" else None,
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
    }
