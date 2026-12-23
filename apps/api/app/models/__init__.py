"""Table definitions. Import every model module here so Alembic sees all tables."""

from app.models.annotation import Annotation, AnnotationDecision
from app.models.annotation_assignment import AnnotationAssignment, AnnotationBatch
from app.models.annotation_confirmation import AnnotationConfirmation
from app.models.app_setting import AppSetting
from app.models.audit import AuditEvent
from app.models.base import Base
from app.models.batch_job import BatchJob
from app.models.category import UNCLASSIFIED_CODE, Category, PriorityRule
from app.models.classification import Classification
from app.models.config_audit import ConfigAudit
from app.models.customer import Customer, CustomerDomain, CustomerEmail
from app.models.dataset import DatasetFingerprint, DatasetGroup
from app.models.digest import Delivery, Digest
from app.models.effective_config import ConfigState, EffectiveConfig, PipelineVersion
from app.models.evaluation import EvalCase, EvalLicenseReport, EvalResult, EvalRun
from app.models.exclusion import Exclusion
from app.models.filter_entry import FilterEntry
from app.models.forward import ForwardDelivery, ForwardRequest
from app.models.gmail_oauth import GmailOAuthToken
from app.models.gmail_sync import GmailSyncState
from app.models.history import HistoricalAnnotation, HistoricalImport
from app.models.job_run import JobRun
from app.models.license import LicenseDecision, LicenseTask
from app.models.llm_usage import LLMUsage
from app.models.mail_group import MailGroup, MessageGroup, in_unknown_group
from app.models.message import ORIGINAL_TOO_LARGE, Message, MessageAttachment
from app.models.model_evaluation import ModelBundle, ModelEvaluation, ModelEvaluationItem
from app.models.model_prediction import ModelPrediction
from app.models.recipient_rule import RecipientRule
from app.models.reprocess import ReprocessProposal
from app.models.retention import ContentRestriction, LegalHold
from app.models.scope import DepartmentScope
from app.models.suggestion import Suggestion
from app.models.thread import Thread
from app.models.training_export import TrainingExport, TrainingExportItem
from app.models.user import AppUser, UserSession

__all__ = [
    "Suggestion",
    "Annotation",
    "AnnotationAssignment",
    "AnnotationBatch",
    "AnnotationDecision",
    "AnnotationConfirmation",
    "AuditEvent",
    "ContentRestriction",
    "LegalHold",
    "UNCLASSIFIED_CODE",
    "AppSetting",
    "AppUser",
    "Base",
    "BatchJob",
    "Category",
    "Classification",
    "LicenseDecision",
    "LicenseTask",
    "Customer",
    "CustomerDomain",
    "CustomerEmail",
    "Delivery",
    "Digest",
    "Exclusion",
    "DatasetFingerprint",
    "DatasetGroup",
    "EvalCase",
    "EvalLicenseReport",
    "EvalResult",
    "EvalRun",
    "ConfigAudit",
    "ConfigState",
    "EffectiveConfig",
    "PipelineVersion",
    "FilterEntry",
    "ForwardDelivery",
    "ForwardRequest",
    "GmailOAuthToken",
    "GmailSyncState",
    "HistoricalAnnotation",
    "HistoricalImport",
    "JobRun",
    "LLMUsage",
    "MailGroup",
    "Message",
    "MessageAttachment",
    "MessageGroup",
    "ModelBundle",
    "ModelEvaluation",
    "ModelEvaluationItem",
    "ModelPrediction",
    "ORIGINAL_TOO_LARGE",
    "PriorityRule",
    "RecipientRule",
    "ReprocessProposal",
    "DepartmentScope",
    "Thread",
    "TrainingExport",
    "TrainingExportItem",
    "UserSession",
    "in_unknown_group",
]
