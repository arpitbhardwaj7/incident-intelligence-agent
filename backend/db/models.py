import json
from datetime import datetime
from sqlalchemy import Column, String, Float, Boolean, Text, DateTime
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import settings

DATABASE_URL = f"sqlite+aiosqlite:///{settings.sqlite_db_path}"

engine = create_async_engine(DATABASE_URL, echo=False)
AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class IncidentSession(Base):
    __tablename__ = "incident_sessions"

    id = Column(String, primary_key=True)
    alert_text = Column(Text, nullable=False)
    service = Column(String, nullable=True)
    severity = Column(String, nullable=True)
    root_cause_category = Column(String, nullable=True)
    confidence_score = Column(Float, nullable=True)
    pipeline_status = Column(String, default="running")
    current_agent = Column(String, nullable=True)
    full_state = Column(Text, nullable=True)   # JSON-serialized PipelineState
    postmortem_draft = Column(Text, nullable=True)
    resolved = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)

    def get_state(self) -> dict:
        if self.full_state:
            return json.loads(self.full_state)
        return {}

    def set_state(self, state: dict):
        self.full_state = json.dumps(state, default=str)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
