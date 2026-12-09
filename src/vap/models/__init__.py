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
    "Membership",
    "Message",
    "PhoneEndpoint",
    "Role",
    "ToolCall",
    "TranscriptSegment",
    "Turn",
    "User",
    "Workspace",
]
