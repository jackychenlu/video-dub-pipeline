#!/usr/bin/env python3
"""
本機狀態（SQLite）：處理任務與上傳紀錄
"""

import enum
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy import (
    JSON, Column, DateTime, Enum, ForeignKey, Integer, String, Text,
    create_engine, event,
)
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, declarative_base, relationship, sessionmaker

from src.config import DATABASE_URL

logger = logging.getLogger(__name__)

Base = declarative_base()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskStatus(enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class Task(Base):
    """處理任務"""
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    input_path = Column(String(500), nullable=False, index=True)
    target_lang = Column(String(10), default="zh-TW")
    status = Column(Enum(TaskStatus), default=TaskStatus.PENDING, index=True)
    message = Column(Text)
    result = Column(JSON)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))

    uploads = relationship("UploadRecord", back_populates="task", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Task {self.id}: {self.input_path} [{self.status.value}]>"


class UploadRecord(Base):
    """上傳紀錄；同一支影片、同一語言、同一平台成功過就不再上傳"""
    __tablename__ = "upload_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    platform = Column(String(20), nullable=False)
    platform_video_id = Column(String(100))
    url = Column(String(500))
    title = Column(String(200))
    status = Column(String(20))  # success, failed
    error_message = Column(Text)
    raw_response = Column(JSON)
    created_at = Column(DateTime(timezone=True), default=_utcnow)

    task = relationship("Task", back_populates="uploads")

    def __repr__(self):
        return f"<UploadRecord {self.platform}:{self.platform_video_id}>"


@event.listens_for(Engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    if type(dbapi_conn).__module__.startswith("sqlite3"):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()


_engine = None
_SessionFactory = None


def get_engine():
    global _engine
    if _engine is None:
        url = make_url(DATABASE_URL)
        if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
            Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(url, future=True)
    return _engine


def get_session() -> Session:
    global _SessionFactory
    if _SessionFactory is None:
        _SessionFactory = sessionmaker(bind=get_engine(), future=True, expire_on_commit=False)
    return _SessionFactory()


def init_db():
    """建立所有表（已存在則略過）"""
    Base.metadata.create_all(get_engine())


def create_task(input_path: str, target_lang: str = "zh-TW") -> Task:
    with get_session() as session:
        task = Task(input_path=input_path, target_lang=target_lang, status=TaskStatus.PENDING)
        session.add(task)
        session.commit()
        return task


def update_task_status(task_id: int, status: TaskStatus, message: Optional[str] = None,
                       result: Optional[Dict[str, Any]] = None):
    with get_session() as session:
        task = session.get(Task, task_id)
        if task is None:
            return
        task.status = status
        if message:
            task.message = message
        if result is not None:
            task.result = result
        if status == TaskStatus.PROCESSING and not task.started_at:
            task.started_at = _utcnow()
        if status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            task.completed_at = _utcnow()
        session.commit()


def has_completed_task(input_path: str, target_lang: str) -> bool:
    with get_session() as session:
        return session.query(Task.id).filter(
            Task.input_path == input_path,
            Task.target_lang == target_lang,
            Task.status == TaskStatus.COMPLETED,
        ).first() is not None


def find_successful_upload(input_path: str, target_lang: str, platform: str) -> Optional[UploadRecord]:
    with get_session() as session:
        return (
            session.query(UploadRecord)
            .join(Task)
            .filter(
                Task.input_path == input_path,
                Task.target_lang == target_lang,
                UploadRecord.platform == platform,
                UploadRecord.status == "success",
            )
            .order_by(UploadRecord.id.desc())
            .first()
        )


def add_upload_record(task_id: int, platform: str, platform_video_id: Optional[str] = None,
                      url: Optional[str] = None, title: Optional[str] = None, status: str = "success",
                      error: Optional[str] = None, raw: Optional[dict] = None) -> UploadRecord:
    with get_session() as session:
        record = UploadRecord(
            task_id=task_id, platform=platform, platform_video_id=platform_video_id,
            url=url, title=title, status=status, error_message=error, raw_response=raw,
        )
        session.add(record)
        session.commit()
        return record
