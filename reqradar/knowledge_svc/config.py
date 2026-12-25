"""knowledge-service 配置（ReqRadar 适配版，基于 MemLake config.py）。

三层配置中的业务/服务配置：数据库、Embedding 服务地址与 Profile、检索/审批治理阈值。
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # 数据库（psycopg3 async；knowledge schema 由模型 metadata 指定）
    DATABASE_URL: str = Field(
        default="postgresql+psycopg_async://reqradar:reqradar_dev@localhost:5432/reqradar",
        validation_alias=AliasChoices("KNOWLEDGE_DATABASE_URL", "DATABASE_URL"),
    )
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20

    # Embedding / Rerank（共享 embedding 服务 + 业务 profile）
    EMBEDDING_HOST: str = "localhost"
    EMBEDDING_PORT: int = 8001
    EMBEDDING_PROFILE: str = "knowledge_default"
    EMBEDDING_PROFILE_VERSION: str = ""
    EMBEDDING_DIMENSION: int = 1024
    RERANK_MODEL_PATH: str = ""
    RERANK_TOP_K: int = 10
    ENABLE_RERANK: bool = True

    # AGE 图
    AGE_GRAPH_NAME: str = "reqradar_knowledge"

    # 后台向量补全 / 审批宽松模式
    EMBED_ON_WRITE_ENABLED: bool = True
    # 缺失/旧签名向量节点对账任务（启动时 + 周期扫描，保证审批后补向量不丢失）
    EMBED_RECONCILE_ENABLED: bool = True
    EMBED_RECONCILE_INTERVAL_SECONDS: int = 300
    LAX_MODE_ENABLED: bool = False  # ReqRadar 默认严格审批
    # 项目级策略：非空时仅允许 allowlist 内项目启用 lax 自动通过（project_id 列表）
    LAX_PROJECT_ALLOWLIST: list[str] = Field(default_factory=list)

    # 冲突 / 标签扩展 / 批次限制
    CONFLICT_SIMILARITY_THRESHOLD: float = 0.85
    # 按节点类型覆盖阈值，如 {"Risk": 0.82}（JSON 配置）
    CONFLICT_THRESHOLD_BY_TYPE: dict[str, float] = Field(default_factory=dict)
    CONFLICT_SUGGEST_PENDING: float = 0.95
    TAG_EXPANSION_THRESHOLD: float = 0.7
    MAX_ITEMS_PER_BATCH: int = 50
    MAX_CONTENT_LENGTH: int = 10000

    # 可观测性
    OBS_METRICS_ENABLED: bool = True
    OBS_LOG_FORMAT: str = "console"

    # 内部服务鉴权（可信调用方服务级凭据 + 短期签名 Principal token）
    INTERNAL_API_KEY: str = "dev-internal-key"
    KNOWLEDGE_SERVICE_CREDENTIALS: dict[str, str] = Field(default_factory=dict)
    KNOWLEDGE_TRUSTED_SERVICES: list[str] = Field(
        default_factory=lambda: [
            "api-service",
            "cognitive-rt",
            "integration-service",
            "ingestion-service",
            "auth-service",
        ]
    )
    PRINCIPAL_TOKEN_TTL_SECONDS: int = 120
    INTERNAL_SIGNATURE_TOLERANCE_SECONDS: int = 300
    STALE_AFTER_DAYS: int = 90
    MIN_CONTEXT_CONFIDENCE: float = 0.6
    # freshness 后台标记任务（active -> stale）
    STALE_SWEEP_ENABLED: bool = True
    STALE_SWEEP_INTERVAL_SECONDS: int = 21600
    HEALTH_REQUIRE_EMBEDDING: bool = True

    @field_validator("KNOWLEDGE_SERVICE_CREDENTIALS", mode="before")
    @classmethod
    def _empty_credentials_dict(cls, value: object) -> object:
        if value is None or value == "":
            return {}
        return value

    def validate_runtime(self) -> None:
        if self.MAX_ITEMS_PER_BATCH < 1:
            raise ValueError("MAX_ITEMS_PER_BATCH 必须 >= 1")
        if self.MAX_CONTENT_LENGTH < 1:
            raise ValueError("MAX_CONTENT_LENGTH 必须 >= 1")
        if not 0.0 <= self.CONFLICT_SIMILARITY_THRESHOLD <= 1.0:
            raise ValueError("CONFLICT_SIMILARITY_THRESHOLD 必须在 0..1")
        if not 0.0 <= self.CONFLICT_SUGGEST_PENDING <= 1.0:
            raise ValueError("CONFLICT_SUGGEST_PENDING 必须在 0..1")
        if self.EMBEDDING_DIMENSION < 1:
            raise ValueError("EMBEDDING_DIMENSION 必须 >= 1")
        try:
            make_url(self.DATABASE_URL)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(
                "DATABASE_URL 无法解析；请检查密码是否包含未转义的 @ : / ? # 等字符，"
                "或 URL 缺少驱动/主机/数据库名"
            ) from exc


@lru_cache
def get_settings() -> Settings:
    return Settings()
