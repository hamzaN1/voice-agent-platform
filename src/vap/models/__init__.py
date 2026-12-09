from vap.models.analytics import ConversationAnalysis, Webhook, WebhookDelivery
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
from vap.models.sims import SimResult, SimRun, SimScenario, SimSuite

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
    "sim_suites",
    "sim_scenarios",
    "sim_runs",
    "sim_results",
    "conversation_analyses",
    "webhooks",
    "webhook_deliveries",
]

__all__ = [
    "TENANT_TABLES",
    "Appointment",
    "AuditLog",
    "Base",
    "BusinessProfileRow",
    "Contact",
    "Conversation",
    "ConversationAnalysis",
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
    "SimResult",
    "SimRun",
    "SimScenario",
    "SimSuite",
    "ToolCall",
    "TranscriptSegment",
    "Turn",
    "User",
    "Webhook",
    "WebhookDelivery",
    "Workspace",
]
