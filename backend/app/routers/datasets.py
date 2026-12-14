import hmac
import os
from fastapi import APIRouter, HTTPException, Request, Query
from fastapi.responses import Response
from app.services.http_utils import attachment_disposition
from app.services.auth import get_request_user_id
from app.services.store import list_datasets, get_dataset, delete_dataset, cleanup_expired_datasets
from app.services.notebook import notebook_bytes

router = APIRouter()

@router.get("/datasets")
def get_datasets(
    request: Request,
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    user_id = get_request_user_id(request)
    if not user_id:
        # Guests have no account to scope a history to; listing every ownerless
        # record would expose all other guests' uploads.
        return []
    return list_datasets(user_id, limit=limit, offset=offset)

@router.get("/datasets/{dataset_id}")
def get_dataset_by_id(dataset_id: str, request: Request):
    data = get_dataset(dataset_id, get_request_user_id(request))
    if data is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    return data

@router.delete("/datasets/{dataset_id}")
def remove_dataset(dataset_id: str, request: Request):
    deleted = delete_dataset(dataset_id, get_request_user_id(request))
    if not deleted:
        raise HTTPException(status_code=404, detail="Dataset not found")
    return {"deleted": True, "id": dataset_id}


def _require_admin(request: Request) -> None:
    """Maintenance endpoints exist only when ADMIN_API_TOKEN is configured."""
    expected = os.getenv("ADMIN_API_TOKEN")
    supplied = request.headers.get("x-admin-token", "")
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=404, detail="Not found")


@router.post("/datasets/cleanup-expired")
def cleanup_expired(request: Request):
    _require_admin(request)
    return {"deleted": cleanup_expired_datasets()}


@router.post("/datasets/cleanup-demo-duplicates")
def cleanup_demo_duplicates(request: Request):
    """Remove all anonymous demo datasets (no owner_id) that were created before
    per-user scoping was enforced. Safe to call multiple times."""
    _require_admin(request)
    from app.services.store import list_datasets, delete_dataset
    anonymous = list_datasets(None, include_demo=True)
    deleted = 0
    for ds in anonymous:
        if ds.get("filename") == "customer_churn_demo.csv" and not ds.get("owner_id"):
            if delete_dataset(ds["id"], None):
                deleted += 1
    return {"deleted": deleted}


@router.get("/datasets/{dataset_id}/export")
def export_active_csv(dataset_id: str, request: Request):
    """Download the dataset as it currently stands (after any applied steps)."""
    from app.services.cleaning import _load_df
    data = get_dataset(dataset_id, get_request_user_id(request))
    if data is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    df = _load_df(dataset_id)
    if df is None:
        raise HTTPException(status_code=404, detail="Dataset data not found")
    fname = (data.get("filename", "data").rsplit(".", 1)[0] or "data") + ".csv"
    return Response(
        content=df.to_csv(index=False).encode("utf-8"),
        media_type="text/csv",
        headers={"Content-Disposition": attachment_disposition(fname)},
    )


@router.get("/datasets/{dataset_id}/notebook")
def export_notebook(dataset_id: str, request: Request):
    data = get_dataset(dataset_id, get_request_user_id(request))
    if data is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    fname = (data.get("filename", "data").rsplit(".", 1)[0] or "data") + "_workflow.ipynb"
    return Response(
        content=notebook_bytes(data),
        media_type="application/x-ipynb+json",
        headers={"Content-Disposition": attachment_disposition(fname)},
    )
