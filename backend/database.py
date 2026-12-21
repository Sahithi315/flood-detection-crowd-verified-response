"""SQLAlchemy database models and session management (SQLite)."""

import datetime as dt
import os
from pathlib import Path
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(ROOT_DIR / 'backend' / 'flood_response.db').as_posix()}")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class ReportCluster(Base):
    """Deduplicated spatial-temporal cluster of citizen reports."""
    __tablename__ = "report_clusters"

    id = Column(Integer, primary_key=True, index=True)
    category = Column(String(32), index=True, nullable=False)
    lat = Column(Float, nullable=False)
    lon = Column(Float, nullable=False)
    report_count = Column(Integer, default=1, nullable=False)
    total_people = Column(Integer, default=1, nullable=False)
    reliability_score = Column(Float, default=0.5, nullable=False)
    verification_status = Column(String(24), default="pending", index=True, nullable=False)
    verification_reasons = Column(Text, default="[]", nullable=False)  # JSON list of strings
    flood_confidence = Column(Float, default=0.0, nullable=False)
    exposure_score = Column(Float, default=0.0, nullable=False)
    nearest_facility_km = Column(Float, default=0.0, nullable=False)
    road_blocked_nearby = Column(Boolean, default=False, nullable=False)
    priority_score = Column(Float, default=0.0, index=True, nullable=False)
    responder_status = Column(String(24), default="open", index=True, nullable=False)  # open, assigned, resolved
    is_synthetic = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=dt.datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=dt.datetime.utcnow, onupdate=dt.datetime.utcnow, nullable=False)

    reports = relationship("CitizenReport", back_populates="cluster", cascade="all, delete-orphan")


class CitizenReport(Base):
    """Individual citizen report (idempotent on client_id UUID)."""
    __tablename__ = "citizen_reports"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(String(64), unique=True, index=True, nullable=False)
    cluster_id = Column(Integer, ForeignKey("report_clusters.id"), nullable=True)
    reported_type = Column(String(32), nullable=False)
    classified_type = Column(String(32), nullable=False)
    classification_source = Column(String(32), default="rule", nullable=False)
    lat = Column(Float, nullable=False)
    lon = Column(Float, nullable=False)
    text = Column(Text, default="", nullable=False)
    people_count = Column(Integer, default=1, nullable=False)
    contact = Column(String(64), nullable=True)
    offline_created_at = Column(DateTime, nullable=False)
    server_received_at = Column(DateTime, default=dt.datetime.utcnow, nullable=False)
    is_synthetic = Column(Boolean, default=False, nullable=False)

    cluster = relationship("ReportCluster", back_populates="reports")


class Alert(Base):
    """Bilingual location-targeted emergency alerts pushed by responders."""
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    title_en = Column(String(200), nullable=False)
    title_kn = Column(String(200), nullable=False)
    message_en = Column(Text, nullable=False)
    message_kn = Column(Text, nullable=False)
    severity = Column(String(24), default="warning", nullable=False)  # info, warning, critical
    center_lat = Column(Float, nullable=False)
    center_lon = Column(Float, nullable=False)
    radius_m = Column(Float, default=5000.0, nullable=False)
    active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=dt.datetime.utcnow, nullable=False)


def init_db() -> None:
    """Create all tables if they do not exist."""
    Base.metadata.create_all(bind=engine)


def get_db():
    """FastAPI dependency yielding a SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
