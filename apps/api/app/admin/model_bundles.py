"""Admin-only, content-addressed uploads. Only the classifier interprets model arrays."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import anyio
import httpx2
from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.admin.auth import AdminUser, AppSettings, DbSession
from app.admin.common import Page, PageQuery, conflict, count_rows, invalid
from app.core.errors import AppError, ErrorCode
from app.learning.audit import record
from app.learning.datasets import Line
from app.learning.history_baselines import SHA256
from app.llm import ClassifierError
from app.models import ModelBundle, TrainingExport
from app.pipeline.inference import _local

router = APIRouter(prefix="/api/model-bundles")
MAX_UPLOAD = 256 * 1024**2


class BundleInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    business_line: Line
    sha256: str
    schema_version: int
    settings_hash: str
    size_bytes: int
    training_export_id: int
    data_version: str
    training_verified: bool
    trained_at: datetime
    created_at: datetime
    created_by_id: int


class Signature(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    task: Line
    schema_version: int = Field(alias="schema", gt=0)
    settings: SHA256
    training_sha256: SHA256 | None


@dataclass(frozen=True)
class Upload:
    path: Path
    size: int
    digest: str


async def stage(request: Request, user: AdminUser, settings: AppSettings) -> AsyncIterator[Upload]:
    """Stream the raw NPZ, never a client-supplied path, into a private staging file."""
    if not settings.classification_url:
        raise conflict("classifier_unavailable")
    directory = settings.model_bundle_dir
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid4().hex}.upload"
    digest = sha256()
    size = 0
    try:
        async with await anyio.open_file(path, "xb") as stream:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise AppError(ErrorCode.VALIDATION_FAILED, 413, [{"code": "bundle_too_large"}])
                digest.update(chunk)
                await stream.write(chunk)
        if not size:
            raise invalid("file", "invalid_bundle")
        yield Upload(path, size, digest.hexdigest())
    finally:
        path.unlink(missing_ok=True)


def inspect_upload(upload: Upload, line: Line, endpoint: str) -> Signature:
    try:
        result = _local(
            "validate", upload.digest, task=line, upload=upload.path.stem, endpoint=endpoint
        )
        signature = Signature.model_validate(result)
    except httpx2.HTTPStatusError as exc:
        if exc.response.status_code == 422:
            raise invalid("file", "invalid_bundle") from None
        raise conflict("classifier_unavailable") from None
    except httpx2.HTTPError:
        raise conflict("classifier_unavailable") from None
    except (ClassifierError, ValidationError, ValueError):
        raise invalid("file", "invalid_bundle") from None
    if signature.task != line:
        raise invalid("file", "invalid_bundle")
    return signature


@router.get("")
def bundles(
    session: DbSession,
    user: AdminUser,
    business_line: Line,
    paging: PageQuery,
    training_export_id: int | None = None,
) -> Page[BundleInfo]:
    query = select(ModelBundle).where(ModelBundle.business_line == business_line)
    if training_export_id is not None:
        query = query.where(ModelBundle.training_export_id == training_export_id)
    page = paging.apply(query.order_by(ModelBundle.id.desc()))
    return paging.wrap(
        [BundleInfo.model_validate(item) for item in session.scalars(page)],
        count_rows(session, query),
    )


@router.post("", status_code=201)
def register(
    user: AdminUser,
    session: DbSession,
    settings: AppSettings,
    upload: Annotated[Upload, Depends(stage)],
    business_line: Line,
    training_export_id: Annotated[int, Query(gt=0, lt=2**63)],
    trained_at: AwareDatetime,
    expected_sha256: SHA256 | None = None,
) -> BundleInfo:
    batch = session.get(TrainingExport, training_export_id)
    if batch is None or batch.business_line != business_line:
        raise invalid("training_export_id", "bundle_batch_mismatch")
    if trained_at > datetime.now(UTC) + timedelta(
        minutes=1
    ) or trained_at < batch.created_at.replace(second=0, microsecond=0):
        raise invalid("trained_at", "bundle_training_time")
    if expected_sha256 and expected_sha256 != upload.digest:
        raise invalid("file", "bundle_hash_mismatch")
    signature = inspect_upload(upload, business_line, settings.classification_url)
    if signature.training_sha256 and signature.training_sha256 != batch.data_version:
        raise invalid("training_export_id", "bundle_data_mismatch")

    identifier = session.scalar(
        insert(ModelBundle)
        .values(
            business_line=business_line,
            sha256=upload.digest,
            size_bytes=upload.size,
            schema_version=signature.schema_version,
            settings_hash=signature.settings,
            training_export_id=batch.id,
            training_verified=signature.training_sha256 is not None,
            trained_at=trained_at,
            created_by_id=user.id,
        )
        .on_conflict_do_nothing(index_elements=["sha256"])
        .returning(ModelBundle.id)
    )
    if identifier is None:
        raise conflict("bundle_registered")
    bundle = session.get_one(ModelBundle, identifier)
    record(
        session,
        actor_id=user.id,
        action="model_bundle_registered",
        subject_type="model_bundle",
        subject_id=identifier,
        after={
            "business_line": business_line,
            "sha256": upload.digest,
            "training_export_id": batch.id,
            "training_verified": bundle.training_verified,
        },
    )
    # Atomic publication on the same volume. Never write to the live deployment directory.
    upload.path.replace(upload.path.with_name(f"{upload.digest}.npz"))
    result = BundleInfo.model_validate(bundle)
    session.commit()
    return result
