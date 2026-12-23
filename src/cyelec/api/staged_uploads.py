"""Stateless large-file upload staging (>32 MiB bypass via V4 GCS Signed PUT + local chunked).

Architectural brochures (e.g., 37-page scanned PDFs at 38-80 MiB) and large DWG/IFC BIM exports
exceed Google Cloud Run's platform 32 MiB HTTP/1.1 request body ceiling. This module provides a
strictly tenant-isolated, stateless staging layer up to 100 MiB:

1. **Cloud Run / GCP mode (`CYELEC_GCS_BUCKET` set):**
   - `POST /v1/uploads/init` writes `uploads/<tenant_id>/<upload_id>/meta.json` and mints a
     15-minute V4 Signed `PUT` URL to EU GCS (`uploads/<tenant_id>/<upload_id>/payload<ext>`)
     using keyless IAM Credentials `signBlob` (zero static key JSON).
   - Browser `PUT`s the file directly to `https://storage.googleapis.com/...` (bypassing Cloud Run's
     32 MiB HTTP cap completely), then references `upload_id` across preflight, auto-detect,
     page-image, layer inspection, and solve endpoints without re-uploading bytes.
   - GCS bucket lifecycle automatically deletes `uploads/` objects after 1 day (GDPR Art. 5).

2. **Local / Docker / Test mode (no `CYELEC_GCS_BUCKET`):**
   - `POST /v1/uploads/init` returns `mode="local_chunked"` with `chunk_url` and 8 MiB chunk size.
   - Client sends sequential chunks via `PUT /v1/uploads/<upload_id>/chunk`, and all CAD/PDF
     endpoints transparently resolve `upload_id` from the local staging directory.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

import anyio
from fastapi import HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from cyelec.api.workers import (
    MAX_UPLOAD_BYTES,
    SUPPORTED_CAD_SUFFIXES,
    read_upload_bounded,
    validate_safe_id,
)

MAX_STAGED_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MiB hard cap for staged PDF/CAD/BIM uploads
LOCAL_CHUNK_BYTES = 8 * 1024 * 1024  # 8 MiB per local chunk (safely under 32 MiB)
MAX_SINGLE_CHUNK_BYTES = 16 * 1024 * 1024  # 16 MiB server cap per chunk request
SIGNED_URL_TTL_MINUTES = 15

_UPLOAD_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_SAFE_FNAME_CHAR_RE = re.compile(r"[^A-Za-z0-9._-]")
_SAFE_CONTENT_TYPE_RE = re.compile(
    r"^[a-zA-Z0-9][a-zA-Z0-9!#$&^_.+-]{0,63}/[a-zA-Z0-9!#$&^_.+-]{1,63}$"
)


class StagedUploadInitRequest(BaseModel):
    """Client request to initialize a staged large-file upload (up to 100 MiB)."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(ge=1, le=MAX_STAGED_UPLOAD_BYTES)
    content_type: str = Field(default="application/octet-stream", max_length=128)


class StagedUploadInitResponse(BaseModel):
    """Upload staging ticket instructing client to PUT to GCS signed URL or local chunks."""

    model_config = ConfigDict(extra="forbid")

    upload_id: str
    tenant_id: str
    filename: str
    mode: Literal["gcs_signed_put", "local_chunked"]
    upload_url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str] = Field(default_factory=dict)
    chunk_size_bytes: int | None = None
    max_bytes: int = MAX_STAGED_UPLOAD_BYTES
    expires_in_seconds: int = SIGNED_URL_TTL_MINUTES * 60


class StagedUploadChunkResponse(BaseModel):
    """Confirmation returned after appending one chunk to a local staged upload."""

    model_config = ConfigDict(extra="forbid")

    upload_id: str
    chunk_index: int
    bytes_received: int
    expected_bytes: int
    complete: bool


class StagedUploadDeleteResponse(BaseModel):
    """Confirmation returned after deleting a staged upload."""

    model_config = ConfigDict(extra="forbid")

    upload_id: str
    deleted: bool


def validate_upload_id(upload_id: str) -> str:
    """Strictly validate hex upload_id to prevent path or object traversal."""
    clean = upload_id.strip().lower()
    if not _UPLOAD_ID_RE.match(clean):
        raise HTTPException(status_code=400, detail="Invalid upload_id format.")
    return clean


def sanitize_upload_filename(raw_name: str) -> tuple[str, str]:
    """Sanitize uploaded filename and validate extension against SUPPORTED_CAD_SUFFIXES."""
    base = Path(raw_name.replace("\\", "/")).name.strip()
    dot_idx = base.rfind(".")
    raw_suffix = base[dot_idx:] if dot_idx >= 0 else ""
    suffix = raw_suffix.lower()
    if suffix not in SUPPORTED_CAD_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail="Only .dxf, .dwg, .ifc, or .pdf files are supported for staged uploads.",
        )
    raw_stem = base[:dot_idx]
    clean_stem = _SAFE_FNAME_CHAR_RE.sub("_", raw_stem).lstrip("._")
    while ".." in clean_stem:
        clean_stem = clean_stem.replace("..", "_")
    if not clean_stem.strip("._-"):
        clean_stem = "upload"
    max_stem = max(1, 180 - len(raw_suffix))
    clean = f"{clean_stem[:max_stem]}{raw_suffix}"
    return clean, suffix


def sanitize_content_type(raw_ct: str) -> str:
    """Normalize upload MIME content-type to a safe header token."""
    clean = raw_ct.split(";", 1)[0].strip().lower()
    if clean and _SAFE_CONTENT_TYPE_RE.match(clean):
        return clean
    return "application/octet-stream"


@runtime_checkable
class StagedUploadStoreProtocol(Protocol):
    """Tenant-scoped large-file staging backend (GCS V4 signed PUT or local chunked disk)."""

    @property
    def mode(self) -> Literal["gcs_signed_put", "local_chunked"]: ...

    def init_upload(
        self,
        tenant_id: str,
        filename: str,
        size_bytes: int,
        content_type: str,
    ) -> StagedUploadInitResponse: ...

    def append_chunk(
        self,
        tenant_id: str,
        upload_id: str,
        chunk_index: int,
        chunk_bytes: bytes,
    ) -> StagedUploadChunkResponse: ...

    def read_upload(
        self,
        tenant_id: str,
        upload_id: str,
        *,
        max_bytes: int = MAX_STAGED_UPLOAD_BYTES,
    ) -> tuple[bytes, str]: ...

    def delete_upload(self, tenant_id: str, upload_id: str) -> bool: ...


class LocalStagedUploadStore:
    """Filesystem-backed chunked upload staging store for local dev, Docker & automated tests."""

    def __init__(self, base_dir: Path | None = None) -> None:
        if base_dir is not None:
            self._root = base_dir
        else:
            env_dir = os.environ.get("CYELEC_UPLOAD_STAGE_DIR", "").strip()
            self._root = (
                Path(env_dir) if env_dir else Path(tempfile.gettempdir()) / "cyelec_staged_uploads"
            )
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def mode(self) -> Literal["gcs_signed_put", "local_chunked"]:
        return "local_chunked"

    def _entry_dir(self, tenant_id: str, upload_id: str) -> Path:
        safe_tid = validate_safe_id(tenant_id, "X-Tenant-ID")
        safe_uid = validate_upload_id(upload_id)
        return self._root / safe_tid / safe_uid

    def _prune_expired_and_enforce_tenant_quota(self, safe_tid: str, next_bytes: int) -> None:
        tenant_dir = self._root / safe_tid
        if not tenant_dir.is_dir():
            return
        cutoff = datetime.now(UTC) - timedelta(hours=24)
        active_bytes = 0
        active_entries: list[tuple[float, Path, int]] = []
        for entry in tenant_dir.iterdir():
            if not entry.is_dir():
                continue
            meta_p = entry / "meta.json"
            expired = False
            entry_ts = entry.stat().st_mtime
            if meta_p.is_file():
                try:
                    meta = json.loads(meta_p.read_text(encoding="utf-8"))
                    created = datetime.fromisoformat(str(meta.get("created_at", "")))
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=UTC)
                    if created < cutoff:
                        expired = True
                    else:
                        entry_ts = created.timestamp()
                except (OSError, ValueError):
                    expired = (datetime.now(UTC).timestamp() - entry_ts) > 86_400
            elif (datetime.now(UTC).timestamp() - entry_ts) > 86_400:
                expired = True
            if expired:
                shutil.rmtree(entry, ignore_errors=True)
                continue
            sz = sum(f.stat().st_size for f in entry.iterdir() if f.is_file())
            active_bytes += sz
            active_entries.append((entry_ts, entry, sz))

        max_tenant_bytes = 512 * 1024 * 1024  # 512 MiB per tenant local staging cap
        max_tenant_entries = 25
        active_entries.sort(key=lambda item: item[0])
        while active_entries and (
            len(active_entries) >= max_tenant_entries
            or (active_bytes + next_bytes) > max_tenant_bytes
        ):
            _ts, oldest_dir, oldest_sz = active_entries.pop(0)
            shutil.rmtree(oldest_dir, ignore_errors=True)
            active_bytes = max(0, active_bytes - oldest_sz)

    def init_upload(
        self,
        tenant_id: str,
        filename: str,
        size_bytes: int,
        content_type: str,
    ) -> StagedUploadInitResponse:
        safe_tid = validate_safe_id(tenant_id, "X-Tenant-ID")
        safe_name, suffix = sanitize_upload_filename(filename)
        ct = sanitize_content_type(content_type)
        self._prune_expired_and_enforce_tenant_quota(safe_tid, int(size_bytes))
        upload_id = uuid.uuid4().hex
        entry_dir = self._root / safe_tid / upload_id
        entry_dir.mkdir(parents=True, exist_ok=True)

        meta = {
            "upload_id": upload_id,
            "tenant_id": safe_tid,
            "filename": safe_name,
            "suffix": suffix,
            "content_type": ct,
            "expected_bytes": int(size_bytes),
            "next_chunk_index": 0,
            "bytes_received": 0,
            "created_at": datetime.now(UTC).isoformat(),
        }
        (entry_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (entry_dir / f"payload{suffix}").write_bytes(b"")
        return StagedUploadInitResponse(
            upload_id=upload_id,
            tenant_id=safe_tid,
            filename=safe_name,
            mode="local_chunked",
            upload_url=f"/v1/uploads/{upload_id}/chunk",
            headers={"Content-Type": "application/octet-stream"},
            chunk_size_bytes=LOCAL_CHUNK_BYTES,
            max_bytes=MAX_STAGED_UPLOAD_BYTES,
        )

    def append_chunk(
        self,
        tenant_id: str,
        upload_id: str,
        chunk_index: int,
        chunk_bytes: bytes,
    ) -> StagedUploadChunkResponse:
        entry_dir = self._entry_dir(tenant_id, upload_id)
        meta_path = entry_dir / "meta.json"
        if not meta_path.is_file():
            raise HTTPException(status_code=404, detail="Staged upload not found.")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        expected_idx = int(meta.get("next_chunk_index", 0))
        if chunk_index != expected_idx:
            raise HTTPException(
                status_code=409,
                detail=f"Out-of-order chunk {chunk_index}; expected chunk {expected_idx}.",
            )
        new_total = int(meta.get("bytes_received", 0)) + len(chunk_bytes)
        if new_total > MAX_STAGED_UPLOAD_BYTES:
            max_mb = MAX_STAGED_UPLOAD_BYTES // (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum allowed size ({max_mb} MB).",
            )
        suffix = str(meta["suffix"])
        payload_path = entry_dir / f"payload{suffix}"
        with payload_path.open("ab") as fh:
            fh.write(chunk_bytes)
        meta["next_chunk_index"] = expected_idx + 1
        meta["bytes_received"] = new_total
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        expected_bytes = int(meta.get("expected_bytes", new_total))
        return StagedUploadChunkResponse(
            upload_id=upload_id,
            chunk_index=chunk_index,
            bytes_received=new_total,
            expected_bytes=expected_bytes,
            complete=new_total >= expected_bytes,
        )

    def read_upload(
        self,
        tenant_id: str,
        upload_id: str,
        *,
        max_bytes: int = MAX_STAGED_UPLOAD_BYTES,
    ) -> tuple[bytes, str]:
        entry_dir = self._entry_dir(tenant_id, upload_id)
        meta_path = entry_dir / "meta.json"
        if not meta_path.is_file():
            raise HTTPException(status_code=404, detail="Staged upload not found or expired.")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        suffix = str(meta["suffix"])
        payload_path = entry_dir / f"payload{suffix}"
        if not payload_path.is_file():
            raise HTTPException(status_code=404, detail="Staged upload payload not yet uploaded.")
        size = payload_path.stat().st_size
        if size <= 0:
            raise HTTPException(status_code=400, detail="Staged upload is empty.")
        if size > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
            )
        return payload_path.read_bytes(), str(meta["filename"])

    def delete_upload(self, tenant_id: str, upload_id: str) -> bool:
        entry_dir = self._entry_dir(tenant_id, upload_id)
        if not entry_dir.exists():
            return False
        shutil.rmtree(entry_dir, ignore_errors=True)
        return True


class GcsStagedUploadStore:
    """Stateless EU GCS direct-upload staging store using keyless V4 Signed PUT URLs."""

    def __init__(
        self,
        bucket_name: str,
        *,
        project_id: str | None = None,
        storage_client: Any | None = None,
        credentials_provider: Any | None = None,
    ) -> None:
        if storage_client is not None:
            self._client: Any = storage_client
        else:
            try:
                import google.cloud.storage as gcs_storage
            except ImportError as exc:
                raise ImportError(
                    "GCS staged upload requires optional 'gcp' extra: "
                    "pip install 'cyelec-pipeline[gcp]'"
                ) from exc
            self._client = (
                gcs_storage.Client(project=project_id) if project_id else gcs_storage.Client()
            )
        self._bucket: Any = self._client.bucket(bucket_name)
        self._credentials_provider: Any = credentials_provider

    @property
    def mode(self) -> Literal["gcs_signed_put", "local_chunked"]:
        return "gcs_signed_put"

    @staticmethod
    def _prefix(tenant_id: str, upload_id: str) -> str:
        safe_tid = validate_safe_id(tenant_id, "X-Tenant-ID")
        safe_uid = validate_upload_id(upload_id)
        return f"uploads/{safe_tid}/{safe_uid}"

    def _mint_v4_signed_put_url(
        self,
        blob: Any,
        *,
        content_type: str,
        max_bytes: int,
    ) -> tuple[str, dict[str, str]]:
        """Mint a 15-minute V4 Signed PUT URL enforcing x-goog-content-length-range."""
        creds: Any
        if self._credentials_provider is not None:
            creds, refresh_req = self._credentials_provider()
        else:
            import google.auth
            from google.auth.transport import requests as gauth_requests

            creds, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            refresh_req = gauth_requests.Request()

        if not getattr(creds, "valid", False) or not getattr(creds, "token", None):
            creds.refresh(refresh_req)

        capped_max = max(1, min(int(max_bytes), MAX_STAGED_UPLOAD_BYTES))
        signed_headers = {"x-goog-content-length-range": f"1,{capped_max}"}
        ttl = timedelta(minutes=SIGNED_URL_TTL_MINUTES)
        if getattr(creds, "signer", None) is not None:
            url = str(
                blob.generate_signed_url(
                    version="v4",
                    expiration=ttl,
                    method="PUT",
                    content_type=content_type,
                    headers=signed_headers,
                    credentials=creds,
                )
            )
            return url, {"Content-Type": content_type, **signed_headers}
        sa_email = getattr(creds, "service_account_email", None)
        if not sa_email or sa_email == "default":
            creds.refresh(refresh_req)
            sa_email = getattr(creds, "service_account_email", None)
        url = str(
            blob.generate_signed_url(
                version="v4",
                expiration=ttl,
                method="PUT",
                content_type=content_type,
                headers=signed_headers,
                service_account_email=sa_email,
                access_token=creds.token,
            )
        )
        return url, {"Content-Type": content_type, **signed_headers}

    def init_upload(
        self,
        tenant_id: str,
        filename: str,
        size_bytes: int,
        content_type: str,
    ) -> StagedUploadInitResponse:
        safe_tid = validate_safe_id(tenant_id, "X-Tenant-ID")
        safe_name, suffix = sanitize_upload_filename(filename)
        ct = sanitize_content_type(content_type)
        upload_id = uuid.uuid4().hex
        prefix = f"uploads/{safe_tid}/{upload_id}"
        capped_bytes = max(1, min(int(size_bytes), MAX_STAGED_UPLOAD_BYTES))

        meta = {
            "upload_id": upload_id,
            "tenant_id": safe_tid,
            "filename": safe_name,
            "suffix": suffix,
            "content_type": ct,
            "expected_bytes": capped_bytes,
            "created_at": datetime.now(UTC).isoformat(),
        }
        self._bucket.blob(f"{prefix}/meta.json").upload_from_string(
            json.dumps(meta).encode("utf-8"),
            content_type="application/json",
        )
        payload_blob = self._bucket.blob(f"{prefix}/payload{suffix}")
        signed_url, req_headers = self._mint_v4_signed_put_url(
            payload_blob, content_type=ct, max_bytes=capped_bytes
        )
        return StagedUploadInitResponse(
            upload_id=upload_id,
            tenant_id=safe_tid,
            filename=safe_name,
            mode="gcs_signed_put",
            upload_url=signed_url,
            headers=req_headers,
            chunk_size_bytes=None,
            max_bytes=capped_bytes,
        )

    def append_chunk(
        self,
        tenant_id: str,
        upload_id: str,
        chunk_index: int,
        chunk_bytes: bytes,
    ) -> StagedUploadChunkResponse:
        raise HTTPException(
            status_code=400,
            detail="Chunk endpoint is only used in local mode; upload directly to GCS signed URL.",
        )

    def read_upload(
        self,
        tenant_id: str,
        upload_id: str,
        *,
        max_bytes: int = MAX_STAGED_UPLOAD_BYTES,
    ) -> tuple[bytes, str]:
        prefix = self._prefix(tenant_id, upload_id)
        meta_blob = self._bucket.blob(f"{prefix}/meta.json")
        if not meta_blob.exists():
            raise HTTPException(status_code=404, detail="Staged upload not found or expired.")
        meta = json.loads(meta_blob.download_as_bytes().decode("utf-8"))
        suffix = str(meta["suffix"])
        payload_blob = self._bucket.blob(f"{prefix}/payload{suffix}")
        if not payload_blob.exists():
            raise HTTPException(
                status_code=404, detail="Staged file has not been uploaded to cloud storage yet."
            )
        payload_blob.reload()
        size = int(getattr(payload_blob, "size", 0) or 0)
        if size <= 0:
            raise HTTPException(status_code=400, detail="Staged upload is empty.")
        if size > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
            )
        data: bytes = payload_blob.download_as_bytes()
        return data, str(meta["filename"])

    def delete_upload(self, tenant_id: str, upload_id: str) -> bool:
        prefix = self._prefix(tenant_id, upload_id)
        deleted = False
        for blob in self._client.list_blobs(self._bucket, prefix=f"{prefix}/"):
            blob.delete()
            deleted = True
        return deleted


def build_staged_upload_store_from_env() -> StagedUploadStoreProtocol:
    """Use GCS V4 signed PUT when CYELEC_GCS_BUCKET is set, else local chunked staging."""
    bucket = os.environ.get("CYELEC_GCS_BUCKET", "").strip()
    if bucket:
        project_id = os.environ.get("CYELEC_GCP_PROJECT", "").strip() or None
        return GcsStagedUploadStore(bucket, project_id=project_id)
    return LocalStagedUploadStore()


async def resolve_uploaded_cad_payload(
    *,
    file: UploadFile | None,
    upload_id: str | None,
    tenant_id: str,
    store: StagedUploadStoreProtocol,
    allowed_suffixes: tuple[str, ...],
    invalid_suffix_status: int = 400,
    invalid_suffix_detail: str = "Unsupported file type.",
    default_filename: str = "upload.dxf",
    max_direct_bytes: int = MAX_UPLOAD_BYTES,
) -> tuple[bytes, str, str]:
    """Resolve `(raw_bytes, filename, suffix)` from a direct UploadFile or staged upload_id."""
    if upload_id is not None and upload_id.strip():
        data, filename = await anyio.to_thread.run_sync(
            store.read_upload, tenant_id, upload_id.strip()
        )
        suffix = Path(filename).suffix.lower()
        if suffix not in allowed_suffixes:
            raise HTTPException(status_code=invalid_suffix_status, detail=invalid_suffix_detail)
        return data, filename, suffix

    if file is None:
        raise HTTPException(
            status_code=422, detail="Either a multipart 'file' or a staged 'upload_id' is required."
        )
    filename = file.filename or default_filename
    suffix = Path(filename).suffix.lower()
    if suffix not in allowed_suffixes:
        raise HTTPException(status_code=invalid_suffix_status, detail=invalid_suffix_detail)
    data = await read_upload_bounded(file, max_bytes=max_direct_bytes)
    return data, filename, suffix
