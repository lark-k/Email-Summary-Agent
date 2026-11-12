from fastapi import APIRouter

from app.admin.auth import AdminUser, CurrentUser, current_user, require_admin
from app.admin.auth import router as auth_router
from app.admin.digests import router as digests_router
from app.admin.exclusions import router as exclusions_router
from app.admin.jobs import router as jobs_router
from app.admin.overview import router as overview_router
from app.admin.threads import router as threads_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(overview_router)
router.include_router(threads_router)
router.include_router(digests_router)
router.include_router(jobs_router)
router.include_router(exclusions_router)

__all__ = ["AdminUser", "CurrentUser", "current_user", "require_admin", "router"]
