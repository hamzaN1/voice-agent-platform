from vap.models.base import Base
from vap.models.business import (
    BusinessProfileRow,
    Employee,
    EmployeeStatus,
    EmployeeVersion,
    PhoneEndpoint,
)
from vap.models.calls import (
    Appointment,
    Contact,
    Conversation,
    Message,
    ToolCall,
    TranscriptSegment,
    Turn,
)
from vap.models.identity import AuditLog, Invitation, Membership, Role, User, Workspace
from vap.models.knowledge import KnowledgeDocument, KnowledgeSource, ProfileDraft

TENANT_TABLES = [
    "business_profiles",
    "employees",
    "employee_versions",
    "phone_endpoints",
    "contacts",
    "conversations",
    "turns",
    "transcript_segments",
    "tool_calls",
    "appointments",
    "messages",
    "knowledge_sources",
    "knowledge_documents",
    "profile_drafts",
]

__all__ = [
    "TENANT_TABLES",
    "Appointment",
    "AuditLog",
    "Base",
    "BusinessProfileRow",
    "Contact",
    "Conversation",
    "Employee",
    "EmployeeStatus",
    "EmployeeVersion",
    "Invitation",
    "KnowledgeDocument",
    "KnowledgeSource",
    "Membership",
    "Message",
    "PhoneEndpoint",
    "ProfileDraft",
    "Role",
    "ToolCall",
    "TranscriptSegment",
    "Turn",
    "User",
    "Workspace",
]
