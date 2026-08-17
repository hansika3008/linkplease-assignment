from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint

from app.database import Base


class Rule(Base):
    __tablename__ = "rules"

    id = Column(Integer, primary_key=True, index=True)
    keyword = Column(String, nullable=False)
    dm_message = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String, unique=True, nullable=False, index=True)
    event_type = Column(String, nullable=False)
    comment_id = Column(String, nullable=True)
    user_id = Column(String, nullable=True)
    text = Column(String, nullable=True)
    processed = Column(String, default="pending")


class DMJob(Base):
    __tablename__ = "dm_jobs"
    __table_args__ = (
        UniqueConstraint(
            "rule_id",
            "user_id",
            name="uq_dm_jobs_rule_user",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(Integer, nullable=False)
    user_id = Column(String, nullable=False)
    comment_id = Column(String, nullable=False)
    message = Column(String, nullable=False)
    status = Column(String, default="queued")
    attempts = Column(Integer, default=0)
    dm_id = Column(String, nullable=True)


class DuplicateEvent(Base):
    __tablename__ = "duplicate_events"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class DeletedComment(Base):
    __tablename__ = "deleted_comments"

    id = Column(Integer, primary_key=True, index=True)
    comment_id = Column(String, unique=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
