"""knowledge-service 内部 API 请求 DTO。"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    query: str
    node_types: list[str] | None = None
    tags: list[str] | None = None
    tags_op: Literal["all", "any"] = "all"
    freshness: str | None = None
    confidence_min: float | None = None
    status: str = "approved"
    top_k: int = Field(default=10, ge=1, le=200)
    min_score: float | None = None
    match_mode: Literal["all", "any"] = "all"
    fields: list[str] | None = None
    include_full_content: bool = False
    skip_rerank: bool = False
    semantic_tags: bool = False
    graph_node_id: uuid.UUID | None = None
    graph_depth: int = Field(default=3, ge=1, le=5)


class SubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    batch_type: str = "submit_knowledge"
    operation_id: str = Field(min_length=1)
    submission_id: uuid.UUID | None = None
    items: list[dict[str, Any]] = Field(min_length=1)


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_comment: str | None = None


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_comment: str = Field(min_length=1)


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = None


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    operation_id: str | None = None


class FreshnessReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_revisions: dict[str, str] = Field(default_factory=dict)
    dry_run: bool = False
    limit: int = Field(default=500, ge=1, le=2000)


class GovernanceRecomputeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dry_run: bool = False
    limit: int = Field(default=500, ge=1, le=2000)


class WatermarkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=128)
    source_revisions: dict[str, str] = Field(default_factory=dict)
    indexed_revision: str | None = Field(default=None, max_length=64)


class SubmissionProcessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["auto", "approve", "reject"]
    review_comment: str | None = None
    batch_ids: list[uuid.UUID] | None = None
    limit: int = Field(default=200, ge=1, le=200)


class GraphTraverseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    node_id: uuid.UUID
    edge_types: list[str] | None = None
    node_types: list[str] | None = None
    depth: int = Field(default=2, ge=1, le=5)
    limit: int = Field(default=100, ge=1, le=500)
    barrier_node_types: list[str] | None = None


class ReindexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID | None = None
    node_ids: list[uuid.UUID] | None = None
    batch_size: int | None = Field(default=None, ge=1, le=500)


class StatsBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class ProfilesBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class RequirementSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    operation_id: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    archived: bool = False
    auto_approve: bool = False
    requirement_key: str | None = None
    title: str | None = None
    content: str | None = None
    priority: str | None = None
    module: str | None = None
    acceptance_criteria: Any | None = None
    source_doc: str | None = None
    source_ref: str | None = None
    version: str | None = None
    tags: list[str] = Field(default_factory=list)
    release_id: str | None = None
    document_id: str | None = None
    doc_ref: dict[str, Any] | None = None
    doc_refs: list[dict[str, Any]] | None = None
    evidence: list[dict[str, Any]] | None = None
    related_relations: list[dict[str, Any]] | None = None
    analysis_session_id: str | None = None
    source_document_id: str | None = None
    supersedes_external_id: str | None = None
    version_of_external_id: str | None = None


class ProfilePutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: uuid.UUID
    operation_id: str = Field(min_length=1)
    name: str
    description: str
    tech_stack: Any
    architecture: Any
    conventions: Any | None = None
    team: Any | None = None
    tags: list[str] = Field(default_factory=list)
    title: str | None = None
    content: str | None = None
    source: dict[str, Any] | None = None
