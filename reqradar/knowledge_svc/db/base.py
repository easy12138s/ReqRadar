"""SQLAlchemy Base（knowledge schema 默认）。"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """所有 knowledge_svc ORM 模型的基础类；表统一落在 knowledge schema。"""

    metadata = MetaData(schema="knowledge")
