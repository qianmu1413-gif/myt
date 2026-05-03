# Import all models here for Alembic / metadata discovery
from app.models.account import Account
from app.models.account_profile_observation import AccountProfileObservation
from app.models.account_runtime_binding import AccountRuntimeBinding
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.log import OperationLog
from app.models.message_center import XHSConversation, XHSMessage, XHSMessageSyncRun
from app.models.slot import Slot
from app.models.task import Task
from app.models.cover import (
    CoverAsset,
    CoverExport,
    CoverGeneration,
    CoverProject,
    CoverReferenceAnalysis,
    CoverTemplate,
)
from app.models import content_studio as _content_studio  # noqa: F401

__all__ = [
    "Device",
    "Account",
    "AccountProfileObservation",
    "Slot",
    "CloudInstance",
    "AccountRuntimeBinding",
    "Task",
    "OperationLog",
    "XHSConversation",
    "XHSMessage",
    "XHSMessageSyncRun",
    "CoverProject",
    "CoverTemplate",
    "CoverReferenceAnalysis",
    "CoverGeneration",
    "CoverAsset",
    "CoverExport",
]
