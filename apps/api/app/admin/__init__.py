from fastapi import APIRouter

from app.admin.auth import AdminUser, CurrentUser, current_user, require_admin
from app.admin.auth import router as auth_router
from app.admin.overview import router as overview_router
from app.admin.threads import router as threads_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(overview_router)
router.include_router(threads_router)

__all__ = ["AdminUser", "CurrentUser", "current_user", "require_admin", "router"]
