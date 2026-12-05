"""Data contracts for the central AI SRE Engine."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class Runbook:
    """Parsed SRE runbook loaded from data/runbooks/*.md."""

    id: str
    title: str
    alert_types: list[str]
    branches: list[str]
    triggers: list[str]
    keywords: list[str]
    inspect_commands: list[str]
    auto_actions: list[str]
    escalate_when: list[str]
    content: str
    score: int = 0
    matched_on: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class InspectCommandRecord:
    """An inspection command chosen by the AI during diagnosis."""

    tool_name: str
    command: str
    reason: str
    output_preview: str
    executed: bool = False  # True when executed read-only against live K8s; False in mock mode


@dataclass
class AIAnalysisResult:
    """Final output returned by the central AI SRE Engine."""

    status: str  # "analyzed" | "not_configured" | "error"
    model_id: str
    region: str
    incident_id: str = ""
    runbooks_consulted: list[dict] = field(default_factory=list)
    memory_used: dict = field(default_factory=dict)
    inspect_commands_chosen: list[dict] = field(default_factory=list)
    diagnosis: str = ""
    root_cause: str = ""
    runbook_used: str = ""
    confidence: float = 0.0
    decision: str = "assign_to_human"  # "recommend_action" | "assign_to_human"
    recommended_actions: list[dict] = field(default_factory=list)
    human_escalation: dict = field(default_factory=dict)
    critic_review: dict = field(default_factory=dict)
    recovery_status: str = "single_pass"  # "resolved" | "mitigated" | "unrecoverable" | "escalated" | "single_pass"
    close_status: str = "unresolved"  # "resolved" | "mitigated" | "unresolved"
    iterations_used: int = 1
    ledger: dict = field(default_factory=dict)
    thought_trace: list[dict] = field(default_factory=list)
    actions_history: list[dict] = field(default_factory=list)
    ai_latency_ms: float = 0.0
    error: str | None = None


class IncidentRecord(BaseModel):
    """Validated schema for stored incidents in MongoDB / local JSON."""

    incident_id: str
    created_at: str
    updated_at: str
    cluster: str = ""
    namespace: str = "default"
    pod: str = "unknown"
    deployment: str = ""
    fingerprint: str = ""
    alert_type: str = "incident"
    severity: str = "warning"
    predicted_branch: str = ""
    rules: list[str] = Field(default_factory=list)
    runbook_used: str = ""
    root_cause: str = ""
    diagnosis: str = ""
    decision: str = "assign_to_human"
    recommended_actions: list[dict] = Field(default_factory=list)
    recovery_status: str = ""
    iterations_used: int = 1
    outcome: str = "pending"
    assigned_to: str = ""
    assigned_at: str = ""
    assignment_notes: str = ""
    action_taken: str = ""
    outcome_notes: str = ""
    resolved_at: str = ""
    resolved_by: str = ""  # "ai" | "escalated" | "human" | ""
