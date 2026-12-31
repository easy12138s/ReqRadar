"""v1.3 分析领域枚举与状态机（cognitive-rt 归属）。"""

from __future__ import annotations

from enum import StrEnum


class AnalysisSessionStatus(StrEnum):
    CREATED = "CREATED"
    ACTIVE = "ACTIVE"
    REVIEWABLE = "REVIEWABLE"
    NEEDS_ATTENTION = "NEEDS_ATTENTION"
    FINALIZING = "FINALIZING"
    COMPLETED = "COMPLETED"
    FINALIZATION_FAILED = "FINALIZATION_FAILED"
    CANCELLED = "CANCELLED"


class ConversationStatus(StrEnum):
    OPEN = "OPEN"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"


class RunType(StrEnum):
    FULL_ANALYSIS = "FULL_ANALYSIS"
    INCREMENTAL_EXPLORATION = "INCREMENTAL_EXPLORATION"
    LOCAL_VALIDATION = "LOCAL_VALIDATION"
    PLAN_GENERATION = "PLAN_GENERATION"


class RunStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_USER = "WAITING_USER"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


ACTIVE_RUN_STATUSES = (RunStatus.PENDING.value, RunStatus.RUNNING.value, RunStatus.WAITING_USER.value)
TERMINAL_RUN_STATUSES = (RunStatus.SUCCESS.value, RunStatus.PARTIAL.value, RunStatus.FAILED.value, RunStatus.CANCELLED.value)


class ArtifactType(StrEnum):
    REPORT = "REPORT"
    PLAN = "PLAN"


class ArtifactStatus(StrEnum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"


class QualityStatus(StrEnum):
    PENDING = "PENDING"
    PASS = "PASS"
    NEEDS_REVISION = "NEEDS_REVISION"
    FAILED = "FAILED"
    OVERRIDDEN = "OVERRIDDEN"


class FinalizationStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class MessageType(StrEnum):
    TEXT = "TEXT"
    RUN_STATUS = "RUN_STATUS"
    TOOL_CALL = "TOOL_CALL"
    TOOL_RESULT = "TOOL_RESULT"
    ARTIFACT_CREATED = "ARTIFACT_CREATED"
    ARTIFACT_DIFF = "ARTIFACT_DIFF"
    VALIDATION_RESULT = "VALIDATION_RESULT"
    KNOWLEDGE_SUGGESTION = "KNOWLEDGE_SUGGESTION"
    KNOWLEDGE_NOMINATION = "KNOWLEDGE_NOMINATION"
    ACTION_REQUEST = "ACTION_REQUEST"
    USAGE_SUMMARY = "USAGE_SUMMARY"
    SESSION_STATUS = "SESSION_STATUS"


class Intent(StrEnum):
    READ_ONLY_QUERY = "READ_ONLY_QUERY"
    USER_SUPPLEMENT = "USER_SUPPLEMENT"
    ARTIFACT_EDIT = "ARTIFACT_EDIT"
    INCREMENTAL_EXPLORATION = "INCREMENTAL_EXPLORATION"
    LOCAL_VALIDATION = "LOCAL_VALIDATION"
    PLAN_GENERATION = "PLAN_GENERATION"
    KNOWLEDGE_NOMINATION = "KNOWLEDGE_NOMINATION"
    FINALIZE_SESSION = "FINALIZE_SESSION"


class MemoryType(StrEnum):
    FACT = "FACT"
    DECISION = "DECISION"
    FINDING = "FINDING"
    ASSUMPTION = "ASSUMPTION"
    EXPERIENCE = "EXPERIENCE"


class WikiStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    CONFLICTED = "CONFLICTED"
    ARCHIVED = "ARCHIVED"


class FinalizationStageName(StrEnum):
    REPORT_VALIDATION = "REPORT_VALIDATION"
    ARTIFACT_FREEZE = "ARTIFACT_FREEZE"
    SESSION_WIKI_FREEZE = "SESSION_WIKI_FREEZE"
    PROJECT_WIKI_PROCESSING = "PROJECT_WIKI_PROCESSING"
    KNOWLEDGE_CANDIDATE_DETECTION = "KNOWLEDGE_CANDIDATE_DETECTION"
    USAGE_AGGREGATION = "USAGE_AGGREGATION"
    SESSION_COMPLETION = "SESSION_COMPLETION"


CORE_FINALIZATION_STAGES = frozenset(
    {
        FinalizationStageName.REPORT_VALIDATION.value,
        FinalizationStageName.ARTIFACT_FREEZE.value,
        FinalizationStageName.SESSION_WIKI_FREEZE.value,
        FinalizationStageName.SESSION_COMPLETION.value,
    }
)
FINALIZATION_STAGE_ORDER = tuple(s.value for s in FinalizationStageName)


class ModelRole(StrEnum):
    PRIMARY = "primary"
    AUXILIARY = "auxiliary"
    REPORT = "report"
    CONVERSATION = "conversation"
    REVIEW = "review"


class TaskRole(StrEnum):
    PRIMARY_ANALYSIS = "primary_analysis"
    REPORT_GENERATION = "report_generation"
    REVIEW_QUALITY = "review_quality"
    CONVERSATION_INTENT = "conversation_intent"
    CONVERSATION_REPLY = "conversation_reply"
    AUXILIARY_RETRIEVAL = "auxiliary_retrieval"
    AUXILIARY_SUMMARY = "auxiliary_summary"
    AUXILIARY_WIKI = "auxiliary_wiki"


TASK_ROLE_ALIASES = {"requirement_analysis": TaskRole.PRIMARY_ANALYSIS.value}
TASK_ROLE_MODEL_ROLE = {
    TaskRole.PRIMARY_ANALYSIS.value: ModelRole.PRIMARY.value,
    TaskRole.REPORT_GENERATION.value: ModelRole.REPORT.value,
    TaskRole.REVIEW_QUALITY.value: ModelRole.REVIEW.value,
    TaskRole.CONVERSATION_INTENT.value: ModelRole.CONVERSATION.value,
    TaskRole.CONVERSATION_REPLY.value: ModelRole.CONVERSATION.value,
    TaskRole.AUXILIARY_RETRIEVAL.value: ModelRole.AUXILIARY.value,
    TaskRole.AUXILIARY_SUMMARY.value: ModelRole.AUXILIARY.value,
    TaskRole.AUXILIARY_WIKI.value: ModelRole.AUXILIARY.value,
}


def normalize_task_role(role: str | None) -> str | None:
    if role is None:
        return None
    return TASK_ROLE_ALIASES.get(str(role), str(role))
