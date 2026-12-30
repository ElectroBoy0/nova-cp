from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.base import TimestampMixin, UUIDMixin

if TYPE_CHECKING:
    from app.models.user import User


class Submission(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "submissions"

    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Multi-platform submission identifiers
    platform: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="codeforces",
        server_default="codeforces",
        index=True,
    )
    external_submission_id: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Codeforces specific submission ID (nullable for non-CF platforms such as AtCoder)
    cf_submission_id: Mapped[int | None] = mapped_column(
        BigInteger, unique=True, nullable=True, index=True
    )

    # Problem details
    contest_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contest_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    platform_problem_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    problem_index: Mapped[str] = mapped_column(String(20), nullable=False)
    problem_name: Mapped[str] = mapped_column(String(500), nullable=False)
    problem_rating: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Store tags as JSON list
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    # Submission details
    verdict: Mapped[str] = mapped_column(String(50), nullable=False)
    passed_test_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    time_consumed_millis: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    memory_consumed_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    creation_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Relationship back to User
    user: Mapped[User] = relationship("User")

    __table_args__ = (
        Index("ix_submissions_user_id_verdict", "user_id", "verdict"),
        Index("ix_submissions_user_contest_prob", "user_id", "contest_id", "problem_index"),
        Index("ix_submissions_user_platform", "user_id", "platform"),
        Index(
            "uq_submissions_platform_ext_id",
            "platform",
            "external_submission_id",
            unique=True,
        ),
    )

    def __repr__(self) -> str:
        sub_id = self.external_submission_id or self.cf_submission_id
        return f"<Submission platform={self.platform!r} id={sub_id!r} verdict={self.verdict}>"
