from pydantic import BaseModel, Field
from datetime import datetime
from enum import Enum

class EvidenceType(str, Enum):
    TIMELINESS = "timeliness"
    CODE = "code"
    DOCUMENT = "document"
    SCREENSHOT = "screenshot"
    COLLABORATION = "collaboration"

class Evidence(BaseModel):
    id: str
    person_id: str              # pseudonymous ID, not a real name (see privacy)
    task_id: str
    evidence_type: EvidenceType
    source: str                 # "github", "jira", ...
    timestamp: datetime
    payload: dict               # raw details (PR number, doc hash, ...)
    verification: float | None = Field(None, ge=0, le=1)   # v
    confidence: float | None = Field(None, ge=0, le=1)     # c
    explanation: str | None = None