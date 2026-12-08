"""Independent, auditable Studio launch and signed result records."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from database import Base
from models.compat import CompatJSONB, CompatUUID


class StudioLaunch(Base):
    __tablename__ = "studio_launches"

    id: Mapped[uuid.UUID] = mapped_column(CompatUUID, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(CompatUUID, ForeignKey("users.id"), nullable=False, index=True)
    course_id: Mapped[uuid.UUID] = mapped_column(CompatUUID, ForeignKey("courses.id"), nullable=False)
    chapter_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    knowledge_point_id: Mapped[uuid.UUID] = mapped_column(CompatUUID, ForeignKey("knowledge_nodes.id"), nullable=False)
    # Keep the immutable task reference even when a plan is later deleted.
    learning_task_id: Mapped[uuid.UUID | None] = mapped_column(CompatUUID, nullable=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(CompatUUID, nullable=False)
    asset_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StudioLearningResult(Base):
    __tablename__ = "studio_learning_results"
    __table_args__ = (UniqueConstraint("client_id", "event_id", name="uq_studio_result_client_event"),
                      UniqueConstraint("client_id", "studio_session_id", name="uq_studio_result_client_session"))

    id: Mapped[uuid.UUID] = mapped_column(CompatUUID, primary_key=True, default=uuid.uuid4)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(CompatUUID, nullable=False)
    launch_id: Mapped[uuid.UUID] = mapped_column(CompatUUID, ForeignKey("studio_launches.id"), nullable=False)
    studio_session_id: Mapped[uuid.UUID] = mapped_column(CompatUUID, nullable=False)
    completion_status: Mapped[str] = mapped_column(String(16), nullable=False)
    asset_version: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence: Mapped[dict] = mapped_column(CompatJSONB, nullable=False)
    processing_status: Mapped[str] = mapped_column(String(24), nullable=False, default="recorded_only")
    processing_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
