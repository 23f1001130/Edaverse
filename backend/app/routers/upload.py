import os
from fastapi import APIRouter, UploadFile, File, HTTPException, Form, Request
from typing import Optional
from app.services.parser import parse_upload
import pandas as pd
import threading
from zipfile import BadZipFile
from app.services.store import save_dataset
from app.services.auth import get_request_user_id
from app.services.limiter import limiter
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

router = APIRouter()
# shortcut: per-process lock, only safe with a single worker; switch to Redis/file lock if scaling
_upload_lock = threading.Lock()


class UploadAuthenticationMiddleware:
    """Verify request headers before FastAPI consumes a slow multipart upload."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http' and scope.get('method') == 'POST' and scope.get('path', '').rstrip('/') == '/api/upload':
            request = Request(scope)
            # JWKS lookup can use the network; keep it off the event loop.
            owner_id = await run_in_threadpool(get_request_user_id, request)
            if request.headers.get('authorization') and not owner_id:
                response = JSONResponse(status_code=401, content={'detail': 'Your sign-in could not be verified. Please refresh the page and sign in again.'})
                await response(scope, receive, send)
                return
            scope.setdefault('state', {})['upload_owner_id'] = owner_id
        await self.app(scope, receive, send)


def _max_upload_bytes() -> int:
    try:
        return max(int(os.getenv("MAX_UPLOAD_MB", "100")), 1) * 1024 * 1024
    except (TypeError, ValueError):
        return 100 * 1024 * 1024

def _looks_binary(sample: bytes) -> bool:
    """True for files that are not text tables (images, archives, executables)."""
    if not sample or sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False  # empty, or UTF-16 text (whose ASCII chars carry NUL bytes)
    if b"\x00" in sample:
        return True
    control = sum(1 for b in sample if b < 32 and b not in (9, 10, 12, 13))
    return control / len(sample) > 0.05


@router.post("/upload")
@limiter.limit("10/minute")
def upload_file(
    request: Request,
    file: UploadFile = File(...),
    header_row: Optional[str] = Form(None),
):
    # Identity was verified before multipart transfer, not after its token may
    # have expired during transfer or decoding. Never reverify that same token.
    owner_id = request.state.upload_owner_id
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    if size == 0:
        raise HTTPException(status_code=400, detail="File is empty")

    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ("xlsx", "xls") and _looks_binary(file.file.read(65536)):
        raise HTTPException(status_code=400, detail="This doesn't look like a text CSV file. Upload a CSV, TSV or Excel file.")
    file.file.seek(0)

    max_bytes = _max_upload_bytes()
    if size > max_bytes:
        raise HTTPException(status_code=413, detail=f"File too large (max {max_bytes // (1024 * 1024)}MB)")

    # Coerce header_row to int if provided
    hr = None
    if header_row is not None and str(header_row).strip() != "":
        try:
            hr = int(header_row)
        except (ValueError, TypeError):
            hr = None

    # One memory-intensive ingestion at a time, without blocking health/config
    # requests on the event loop or queuing unbounded worker jobs.
    if not _upload_lock.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="Another dataset is processing. Please retry shortly.")
    result = None
    temp_path = None
    try:
        result = parse_upload(file.filename, file.file, size, hr)
        temp_path = result.get("_data_path")
        if result.get("success") and not (result.get("shape") or {}).get("rows"):
            raise HTTPException(status_code=400, detail="This file has column headers but no data rows.")
        if result.get("success"):
            result = save_dataset(result, owner_id=owner_id)
        return result
    except (pd.errors.ParserError, ValueError, UnicodeDecodeError, BadZipFile) as exc:
        raise HTTPException(status_code=400, detail=f"Could not read this dataset: {exc}") from exc
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)
        _upload_lock.release()
