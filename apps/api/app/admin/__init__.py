from fastapi import APIRouter

from app.admin.annotations import router as annotations_router
from app.admin.assignments import router as assignments_router
from app.admin.auth import AdminUser, CurrentUser, current_user, require_admin
from app.admin.auth import router as auth_router
from app.admin.batch_jobs import router as batch_jobs_router
from app.admin.categories import router as categories_router
from app.admin.configs import router as configs_router
from app.admin.customers import router as customers_router
from app.admin.datasets import router as datasets_router
from app.admin.digests import router as digests_router
from app.admin.evaluations import router as evaluations_router
from app.admin.exclusions import router as exclusions_router
from app.admin.filter_entries import router as filter_entries_router
from app.admin.forwards import router as forwards_router
from app.admin.google_auth import router as google_auth_router
from app.admin.jobs import router as jobs_router
from app.admin.metrics import router as metrics_router
from app.admin.model_bundles import router as model_bundles_router
from app.admin.model_comparison import router as model_comparison_router
from app.admin.model_deployments import router as model_deployments_router
from app.admin.model_evaluations import router as model_evaluations_router
from app.admin.overview import router as overview_router
from app.admin.recipient_rules import router as recipient_rules_router
from app.admin.reprocess import router as reprocess_router
from app.admin.retention import router as retention_router
from app.admin.review import router as review_router
from app.admin.scopes import router as scopes_router
from app.admin.settings import router as settings_router
from app.admin.suggestions import router as suggestions_router
from app.admin.threads import router as threads_router
from app.admin.training_exports import router as training_exports_router
from app.admin.users import router as users_router

router = APIRouter()
router.include_router(configs_router)
router.include_router(suggestions_router)
router.include_router(annotations_router)
router.include_router(assignments_router)
router.include_router(auth_router)
router.include_router(google_auth_router)
router.include_router(overview_router)
router.include_router(threads_router)
router.include_router(users_router)
router.include_router(review_router)
router.include_router(retention_router)
router.include_router(digests_router)
router.include_router(jobs_router)
router.include_router(metrics_router)
router.include_router(exclusions_router)
router.include_router(settings_router)
router.include_router(categories_router)
router.include_router(customers_router)
router.include_router(datasets_router)
router.include_router(training_exports_router)
router.include_router(scopes_router)
router.include_router(recipient_rules_router)
router.include_router(filter_entries_router)
router.include_router(forwards_router)
router.include_router(evaluations_router)
router.include_router(model_bundles_router)
router.include_router(model_comparison_router)
router.include_router(model_deployments_router)
router.include_router(model_evaluations_router)
router.include_router(reprocess_router)
router.include_router(batch_jobs_router)

__all__ = ["AdminUser", "CurrentUser", "current_user", "require_admin", "router"]
