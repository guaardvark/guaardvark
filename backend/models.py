# backend/models.py
# Version 1.10: Enhanced Rule model with description, type, project_id, and updated constraints.
# MODIFIED: Added email and phone to Client model.

import json
import logging
import uuid
from datetime import datetime

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship  # Ensure relationship is imported

from backend.utils.clock import iso_local, iso_utc, utcnow
from backend.utils.display_paths import display_path, display_text

logger = logging.getLogger(__name__)
db = SQLAlchemy()



# --- Association Table for Project <-> Rule/Prompt ---
project_rules_association = Table(
    "project_rules_association",
    db.metadata,
    Column(
        "project_id",
        Integer,
        ForeignKey("projects.id", name="fk_assoc_project_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "rule_id",
        Integer,
        ForeignKey("rules.id", name="fk_assoc_rule_id", ondelete="CASCADE"),
        primary_key=True,
    ),
)
# --- End Association Table ---


# --- Setting Model ---
class Setting(db.Model):
    __tablename__ = "settings"
    key = db.Column(db.Text, primary_key=True)
    value = db.Column(db.Text, nullable=True)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )

    def __repr__(self):
        from backend.utils.settings_utils import is_secret_key

        val = "<redacted>" if is_secret_key(self.key) else self.value
        return f"<Setting {self.key}={val}>"

    def to_dict(self):
        return {
            "key": self.key,
            "value": self.value,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


# --- SystemSetting Model ---
class SystemSetting(db.Model):
    __tablename__ = "system_settings"
    key = db.Column(db.String(100), primary_key=True)
    value = db.Column(db.Text, nullable=True)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )

    def __repr__(self):
        from backend.utils.settings_utils import is_secret_key

        val = "<redacted>" if is_secret_key(self.key) else self.value
        return f"<SystemSetting {self.key}={val}>"

    def to_dict(self):
        return {
            "key": self.key,
            "value": self.value,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


# --- Model Definitions ---


class Model(db.Model):
    __tablename__ = "models"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    version = db.Column(db.String(80), nullable=True)
    quantized = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )

    def __repr__(self):
        return f"<Model {self.name}>"

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "quantized": self.quantized,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Client(db.Model):
    __tablename__ = "clients"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False, unique=True, index=True)
    email = db.Column(db.String(255), nullable=True, unique=True, index=True)  # ADDED
    phone = db.Column(db.String(50), nullable=True)  # ADDED
    description = db.Column(db.Text, nullable=True)  # ADDED for metadata indexing
    logo_path = db.Column(db.String(255), nullable=True)
    notes = db.Column(db.Text, nullable=True)

    # Extended fields for website metadata
    contact_url = db.Column(db.String(500), nullable=True)  # Contact URL
    location = db.Column(db.String(255), nullable=True)     # City, State
    primary_service = db.Column(db.String(255), nullable=True)
    secondary_service = db.Column(db.String(255), nullable=True)
    brand_tone = db.Column(db.String(50), nullable=True, default='neutral')
    business_hours = db.Column(db.Text, nullable=True)
    social_links = db.Column(db.Text, nullable=True)  # JSON array of {platform, url}

    # RAG Enhancement fields for intelligent content generation
    industry = db.Column(db.String(100), nullable=True)  # Industry vertical
    target_audience = db.Column(db.Text, nullable=True)  # Ideal customer profile
    unique_selling_points = db.Column(db.Text, nullable=True)  # Key differentiators
    competitor_urls = db.Column(db.Text, nullable=True)  # JSON array of competitor URLs
    brand_voice_examples = db.Column(db.Text, nullable=True)  # Sample content showing voice
    keywords = db.Column(db.Text, nullable=True)  # JSON array of target SEO keywords
    content_goals = db.Column(db.Text, nullable=True)  # Content marketing objectives
    regulatory_constraints = db.Column(db.Text, nullable=True)  # Compliance requirements
    geographic_coverage = db.Column(db.String(100), nullable=True)  # Service area scope
    projects = db.relationship(
        "Project", backref="client_ref", lazy="dynamic", cascade="all, delete-orphan"
    )
    # Use back_populates to avoid duplicate backref conflicts
    websites = db.relationship(
        "Website",
        back_populates="client_ref",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )

    def __repr__(self):
        return f"<Client {self.id}: {self.name}>"

    def to_dict(self):
        project_count = self.projects.count()

        # Helper function to safely parse JSON arrays with backward compatibility
        def safe_parse_json_array(value):
            if not value:
                return []
            # If already a list, return it
            if isinstance(value, list):
                return value
            # If it's a string, try to parse as JSON
            if isinstance(value, str):
                value = value.strip()
                # Check if it looks like JSON array
                if value.startswith('['):
                    try:
                        parsed = json.loads(value)
                        return parsed if isinstance(parsed, list) else []
                    except (json.JSONDecodeError, TypeError):
                        return []
                else:
                    # Legacy string format - convert to single-item array
                    return [value] if value else []
            return []

        # Parse social links JSON
        social_links = safe_parse_json_array(self.social_links)

        # Parse competitor URLs JSON
        competitor_urls = safe_parse_json_array(self.competitor_urls)

        # Parse keywords JSON
        keywords = safe_parse_json_array(self.keywords)

        # Parse new array fields (with backward compatibility for old string data)
        industry = safe_parse_json_array(self.industry)
        target_audience = safe_parse_json_array(self.target_audience)
        unique_selling_points = safe_parse_json_array(self.unique_selling_points)
        content_goals = safe_parse_json_array(self.content_goals)
        geographic_coverage = safe_parse_json_array(self.geographic_coverage)

        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "phone": self.phone,
            "logo_path": self.logo_path,
            "notes": self.notes,
            "contact_url": self.contact_url,
            "location": self.location,
            "primary_service": self.primary_service,
            "secondary_service": self.secondary_service,
            "brand_tone": self.brand_tone,
            "business_hours": self.business_hours,
            "social_links": social_links,
            # RAG enhancement fields (now all arrays)
            "industry": industry,
            "target_audience": target_audience,
            "unique_selling_points": unique_selling_points,
            "competitor_urls": competitor_urls,
            "brand_voice_examples": self.brand_voice_examples,
            "keywords": keywords,
            "content_goals": content_goals,
            "regulatory_constraints": self.regulatory_constraints,
            "geographic_coverage": geographic_coverage,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "project_count": project_count,
        }


class Rule(db.Model):
    __tablename__ = "rules"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=True, unique=False, index=True)
    level = db.Column(db.String(50), nullable=False, index=True)
    type = db.Column(
        db.String(50), nullable=True, index=True, default="PROMPT_TEMPLATE"
    )
    command_label = db.Column(db.String(100), nullable=True, unique=True, index=True)
    reference_id = db.Column(db.String(255), nullable=True, index=True)
    rule_text = db.Column(db.Text, nullable=False)

    description = db.Column(db.Text, nullable=True)
    output_schema_name = db.Column(db.String(100), nullable=True)
    target_models_json = db.Column(
        "target_models", db.Text, nullable=True, default='["__ALL__"]'
    )
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_rule_project_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project = db.relationship(
        "Project",
        backref=db.backref("primary_rules", lazy="dynamic"),
        foreign_keys=[project_id],
    )
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )
    __table_args__ = (
        CheckConstraint(
            level.in_(
                [
                    "SYSTEM",
                    "PROJECT",
                    "CLIENT",
                    "USER_GLOBAL",
                    "USER_SPECIFIC",
                    "PROMPT",
                    "LEARNED",
                ]
            ),
            name="ck_rule_level_updated",
        ),
        CheckConstraint(
            type.in_(
                [
                    "PROMPT_TEMPLATE",
                    "QA_TEMPLATE",
                    "COMMAND_RULE",
                    "FILTER_RULE",
                    "FORMATTING_RULE",
                    "SYSTEM_PROMPT",
                    "OTHER",
                ]
            ),
            name="ck_rule_type",
        ),
        CheckConstraint('LENGTH(rule_text) <= 50000', name='ck_rule_text_length_extended'),
        Index("ix_rule_level_name", "level", "name"),
        Index(
            "uq_rule_identity_active",
            "name",
            "level",
            "type",
            unique=True,
            postgresql_where=text("is_active = TRUE AND name != 'qa_default'"),
        ),
    )
    linked_projects = db.relationship(
        "Project",
        secondary=project_rules_association,
        back_populates="linked_rules",
        lazy="dynamic",
    )

    @property
    def target_models(self):
        if not self.target_models_json:
            return ["__ALL__"]
        try:
            models = json.loads(self.target_models_json)
            return models if isinstance(models, list) else ["__ALL__"]
        except (json.JSONDecodeError, TypeError):
            return ["__ALL__"]

    @target_models.setter
    def target_models(self, value):
        if value is None or not value:
            self.target_models_json = json.dumps(["__ALL__"])
        elif isinstance(value, list):
            if all(isinstance(item, str) for item in value):
                self.target_models_json = json.dumps(value)
            else:
                self.target_models_json = json.dumps(["__ALL__"])
                logger.warning(
                    "Invalid items in target_models list, defaulting to ALL."
                )
        else:
            self.target_models_json = json.dumps(["__ALL__"])
            logger.warning(
                f"Invalid type for target_models ({type(value)}), defaulting to ALL."
            )

    def __repr__(self):
        return f"<Rule id={self.id} level={self.level} type={self.type} name={self.name} cmd={self.command_label} active={self.is_active}>"

    def to_dict(self):
        project_info = (
            {"id": self.project.id, "name": self.project.name} if self.project else None
        )
        return {
            "id": self.id,
            "name": self.name,
            "level": self.level,
            "type": self.type,
            "description": self.description,
            "command_label": self.command_label,
            "output_schema_name": self.output_schema_name,
            "reference_id": self.reference_id,
            "rule_text": self.rule_text,
            "target_models": self.target_models,
            "is_active": self.is_active,
            "project_id": self.project_id,
            "project": project_info,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Task(db.Model):
    __tablename__ = "tasks"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(50), default="pending", index=True)
    priority = db.Column(db.Integer, default=2)

    due_date = db.Column(db.DateTime, nullable=True)
    type = db.Column(db.String(100), nullable=True, index=True)
    job_id = db.Column(db.String(36), nullable=True, index=True)
    output_filename = db.Column(db.String(255), nullable=True)
    prompt_text = db.Column(db.Text, nullable=True)
    model_name = db.Column(db.String(120), nullable=True)
    workflow_config = db.Column(db.Text, nullable=True)  # JSON config for workflow execution
    client_name = db.Column(db.String(255), nullable=True)  # Store client name for display
    target_website = db.Column(db.String(2048), nullable=True)  # Store target website URL
    competitor_url = db.Column(db.String(2048), nullable=True)  # Store competitor website URL for analysis

    # created_at is local wall time like the other models; updated_at is naive
    # UTC, which every status writer and the stuck-task sweep rely on.
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)
    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_task_project_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    client_id = db.Column(
        db.Integer,
        db.ForeignKey("clients.id", name="fk_task_client_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    website_id = db.Column(
        db.Integer,
        db.ForeignKey("websites.id", name="fk_task_website_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    
    # Scheduler fields (from scheduler_001 migration)
    schedule_type = db.Column(db.String(50), nullable=True, default='immediate', index=True)
    cron_expression = db.Column(db.String(100), nullable=True)
    next_run_at = db.Column(db.DateTime, nullable=True, index=True)
    last_run_at = db.Column(db.DateTime, nullable=True)
    parent_task_id = db.Column(
        db.Integer,
        db.ForeignKey("tasks.id", name="fk_task_parent_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    retry_count = db.Column(db.Integer, nullable=True, default=0)
    max_retries = db.Column(db.Integer, nullable=True, default=3)
    retry_delay = db.Column(db.Integer, nullable=True, default=60)
    error_message = db.Column(db.Text, nullable=True)
    task_handler = db.Column(db.String(100), nullable=True, index=True)
    handler_config = db.Column(db.JSON, nullable=True)
    progress = db.Column(db.Integer, nullable=True, default=0)  # 0-100
    # Place in the night shift's line, set by dragging; lowest runs first.
    queue_rank = db.Column(db.Float, nullable=True)
    # Generated output from the task handler — LLM reply, tool output, etc.
    # Written by unified_task_executor.update_task_result() on successful runs.
    result = db.Column(db.Text, nullable=True)
    
    # Relationships
    project = db.relationship("Project", backref=db.backref("tasks", lazy="dynamic"))
    client_ref = db.relationship("Client", backref=db.backref("client_tasks", lazy="dynamic"))
    website_ref = db.relationship("Website", backref=db.backref("website_tasks", lazy="dynamic"))

    def __repr__(self):
        return (
            f"<Task {self.id}: {self.name} ({self.status}) Project:{self.project_id}>"
        )

    def to_dict(self):
        project_info = (
            {"id": self.project.id, "name": self.project.name} if self.project else None
        )
        client_info = (
            {"id": self.client_ref.id, "name": self.client_ref.name} if self.client_ref else None
        )
        website_info = (
            # Website has no `name` column — fall back to its URL as the label.
            {
                "id": self.website_ref.id,
                "name": getattr(self.website_ref, "name", None) or self.website_ref.url,
                "url": self.website_ref.url,
            }
            if self.website_ref
            else None
        )
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "status": self.status,
            "priority": self.priority,
            "due_date": self.due_date.isoformat() if self.due_date else None,
            "type": self.type,
            "job_id": self.job_id,
            "output_filename": self.output_filename,
            "prompt_text": self.prompt_text,
            "model_name": self.model_name,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "project_id": self.project_id,
            "project": project_info,
            "client_id": self.client_id,
            "client": client_info,
            "client_name": self.client_name,
            "website_id": self.website_id,
            "website": website_info,
            "target_website": self.target_website,
            "competitor_url": self.competitor_url,
            # Scheduler fields
            "schedule_type": self.schedule_type,
            "queue_rank": self.queue_rank,
            "cron_expression": self.cron_expression,
            "next_run_at": self.next_run_at.isoformat() if self.next_run_at else None,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "parent_task_id": self.parent_task_id,
            "retry_count": self.retry_count or 0,
            "max_retries": self.max_retries or 3,
            "retry_delay": self.retry_delay or 60,
            "error_message": self.error_message,
            "task_handler": self.task_handler,
            "handler_config": self.handler_config,
            "progress": self.progress or 0,
            "result": self.result,
        }


class SocialOutreachLog(db.Model):
    """Audit row for every drafted/posted/aborted outreach action.

    Lives alongside the jsonl audit file — the jsonl is the trail of record;
    this table makes it queryable from the API/UI.
    """
    __tablename__ = "social_outreach_log"
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)
    platform = db.Column(db.String(40), nullable=False, index=True)  # reddit/discord/facebook
    action = db.Column(db.String(40), nullable=False)  # comment/share/abort
    target_url = db.Column(db.String(2048), nullable=True)
    target_thread_id = db.Column(db.String(255), nullable=True, index=True)
    draft_text = db.Column(db.Text, nullable=True)
    posted_text = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(40), nullable=False, default="drafted", index=True)
    grade_score = db.Column(db.Float, nullable=True)
    abort_reason = db.Column(db.String(512), nullable=True)
    # What the draft answers, as JSON ({title, text, author, community, why}),
    # kept when the Content agent writes its text over the recon payload.
    source_json = db.Column(db.Text, nullable=True)
    # The image the draft posts with, as JSON ({document_id, path, alt});
    # see social_outreach/infographics.media_for.
    media_json = db.Column(db.Text, nullable=True)
    task_id = db.Column(
        db.Integer,
        db.ForeignKey("tasks.id", name="fk_social_outreach_task_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    def to_dict(self):
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "platform": self.platform,
            "action": self.action,
            "target_url": self.target_url,
            "target_thread_id": self.target_thread_id,
            "draft_text": self.draft_text,
            "posted_text": self.posted_text,
            "status": self.status,
            "grade_score": self.grade_score,
            "abort_reason": self.abort_reason,
            "task_id": self.task_id,
        }


class Project(db.Model):
    __tablename__ = "projects"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False, unique=True)
    description = db.Column(db.Text, nullable=True)
    client_id = db.Column(
        db.Integer,
        db.ForeignKey("clients.id", name="fk_project_client_id"),
        nullable=True,
        index=True,
    )

    # RAG Enhancement fields for project-specific content strategy
    project_type = db.Column(db.String(100), nullable=True)  # Website Redesign, Content Campaign, etc.
    target_keywords = db.Column(db.Text, nullable=True)  # JSON array of project-specific keywords
    content_strategy = db.Column(db.Text, nullable=True)  # Overall content approach
    deliverables = db.Column(db.Text, nullable=True)  # Expected outputs
    seo_strategy = db.Column(db.Text, nullable=True)  # SEO approach
    # The project's folder on disk. Its code is listed, searched and read in
    # place during the project's chats, and its GUAARDVARK.md is the project's
    # instructions (backend/services/project_root.py).
    root_path = db.Column(db.String(2048), nullable=True)

    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )
    documents = db.relationship(
        "Document", backref="project", lazy="dynamic", cascade="all, delete-orphan"
    )
    websites = db.relationship(
        "Website", backref="project", lazy="dynamic", cascade="all, delete-orphan"
    )
    linked_rules = db.relationship(
        "Rule",
        secondary=project_rules_association,
        back_populates="linked_projects",
        lazy="dynamic",
    )

    def to_dict(self):
        from backend.utils.serialization_utils import format_logo_path
        client_info = (
            {
                "id": self.client_ref.id,
                "name": self.client_ref.name,
                "logo_path": format_logo_path(self.client_ref.logo_path),
            }
            if self.client_ref
            else None
        )
        doc_count = self.documents.count()
        website_count = self.websites.count()
        task_count = self.tasks.count()
        rule_count = self.linked_rules.count()
        primary_rule_count = (
            self.primary_rules.count() if hasattr(self, "primary_rules") else 0
        )

        # Parse target keywords JSON
        target_keywords = []
        if self.target_keywords:
            try:
                target_keywords = json.loads(self.target_keywords)
            except (json.JSONDecodeError, TypeError):
                target_keywords = []

        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "client_id": self.client_id,
            "client": client_info,
            # RAG enhancement fields
            "project_type": self.project_type,
            "target_keywords": target_keywords,
            "content_strategy": self.content_strategy,
            "deliverables": self.deliverables,
            "seo_strategy": self.seo_strategy,
            "root_path": self.root_path,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "document_count": doc_count,
            "website_count": website_count,
            "task_count": task_count,
            "rule_count": rule_count,
            "primary_rule_count": primary_rule_count,
        }


class Website(db.Model):
    __tablename__ = "websites"
    id = db.Column(db.Integer, primary_key=True)
    url = db.Column(db.String(2048), nullable=False, unique=True)
    sitemap = db.Column(db.String(2048), nullable=True)
    competitor_url = db.Column(db.String(2048), nullable=True)  # Competitor website for analysis
    # Local folder holding this site's static source on disk — the working dir
    # for swarm/agent code runs (auto-detect git vs. edit-in-place).
    local_path = db.Column(db.String(2048), nullable=True)
    status = db.Column(db.String(50), default="pending", index=True)
    last_crawled = db.Column(db.DateTime, nullable=True)
    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_website_project_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    client_id = db.Column(
        db.Integer,
        db.ForeignKey("clients.id", name="fk_website_client_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Establish two-way relationship with Client using back_populates
    client_ref = db.relationship(
        "Client", back_populates="websites", foreign_keys=[client_id]
    )
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )

    def to_dict(self):
        from backend.utils.serialization_utils import format_logo_path
        doc_count = self.documents.count() if hasattr(self, "documents") else 0
        project_info = (
            {"id": self.project.id, "name": self.project.name} if self.project else None
        )
        client_info = (
            {"id": self.client_ref.id, "name": self.client_ref.name, "logo_path": format_logo_path(self.client_ref.logo_path)}
            if self.client_ref
            else None
        )
        return {
            "id": self.id,
            "url": self.url,
            "sitemap": self.sitemap,
            "competitor_url": self.competitor_url,
            "status": self.status,
            "last_crawled": (
                self.last_crawled.isoformat() if self.last_crawled else None
            ),
            "project_id": self.project_id,
            "project": project_info,
            "client_id": self.client_id,
            "client": client_info,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "document_count": doc_count,
            "local_path": self.local_path,
        }


class Folder(db.Model):
    """File system folder model for organizing documents"""
    __tablename__ = "folders"
    __table_args__ = (
        db.Index("ix_folder_parent_name", "parent_id", "name"),
    )
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    path = db.Column(db.String(1024), nullable=False, unique=True)  # Full path on disk relative to uploads/
    parent_id = db.Column(
        db.Integer,
        db.ForeignKey("folders.id", name="fk_folder_parent_id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )

    # Repository features
    is_repository = db.Column(db.Boolean, default=False, nullable=False, index=True)
    description = db.Column(db.Text, nullable=True)  # AI-generated architectural summary
    repo_metadata = db.Column(db.Text, nullable=True)  # JSON: languages, frameworks, key_components

    # Entity links (same as Document model — allows folder-level property assignment)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id", name="fk_folder_client_id"), nullable=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", name="fk_folder_project_id"), nullable=True)
    website_id = db.Column(db.Integer, db.ForeignKey("wordpress_sites.id", name="fk_folder_website_id"), nullable=True)
    tags = db.Column(db.Text, nullable=True)  # Comma-separated tags
    notes = db.Column(db.Text, nullable=True)

    # Relationships
    parent = db.relationship("Folder", remote_side=[id], backref=db.backref("subfolders", lazy="dynamic"))
    documents = db.relationship("Document", back_populates="folder", lazy="dynamic", cascade="all, delete-orphan")
    client = db.relationship("Client", foreign_keys=[client_id])
    project = db.relationship("Project", foreign_keys=[project_id])

    def to_dict(self):
        # Parse repo_metadata if present
        metadata = {}
        if self.repo_metadata:
            try:
                metadata = json.loads(self.repo_metadata)
            except (json.JSONDecodeError, TypeError):
                metadata = {}

        return {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "parent_id": self.parent_id,
            "is_repository": self.is_repository,
            "description": self.description,
            "repo_metadata": metadata,
            "client_id": self.client_id,
            "project_id": self.project_id,
            "website_id": self.website_id,
            "tags": self.tags,
            "notes": self.notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "subfolder_count": self.subfolders.count() if self.subfolders else 0,
            "document_count": self.documents.count() if self.documents else 0,
            "indexed_document_count": sum(1 for d in self.documents if d.index_status == 'INDEXED') if self.documents else 0,
        }

    def to_dict_light(self):
        """Lightweight serialization - no relationship loads, counts injected externally"""
        data = {
            "id": self.id,
            "name": self.name,
            "path": self.path,
            "parent_id": self.parent_id,
            "is_repository": self.is_repository,
            "client_id": self.client_id,
            "project_id": self.project_id,
            "website_id": self.website_id,
            "tags": self.tags,
            "notes": self.notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "subfolder_count": 0,
            "document_count": 0,
            "indexed_document_count": 0,
        }
        if self.is_repository:
            metadata = {}
            if self.repo_metadata:
                try:
                    metadata = json.loads(self.repo_metadata)
                except (json.JSONDecodeError, TypeError):
                    metadata = {}
            data["description"] = self.description
            data["repo_metadata"] = metadata
        return data

    def __repr__(self):
        return f"<Folder {self.name} ({self.path})>"


class Document(db.Model):
    __tablename__ = "documents"
    __table_args__ = (
        # Unique on (folder_id, filename) so two files with the same name
        # can't coexist in the same folder. NULLS NOT DISTINCT (PG15+) means
        # root-level docs (folder_id IS NULL) also enforce the rule among
        # themselves. The filename_resolver helper applies the Files-app
        # suffix convention before insert; this constraint is the backstop.
        db.Index(
            "uq_doc_folder_filename",
            "folder_id",
            "filename",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        db.Index("ix_doc_folder_uploaded", "folder_id", "uploaded_at"),
        db.Index("ix_doc_folder_size", "folder_id", "size"),
    )
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), nullable=False)
    path = db.Column(db.String(1024), nullable=False, unique=True)
    type = db.Column(db.String(50), nullable=True)
    # A row that nothing has queued is NOT_INDEXED (the status the Files page
    # shows with no dot). Paths that queue a Celery task set INDEXING or
    # PENDING themselves. Python-side default only; the column has no server
    # default, so this is not a schema change.
    index_status = db.Column(db.String(50), default="NOT_INDEXED", index=True)
    indexed_at = db.Column(db.DateTime, nullable=True)
    error_message = db.Column(db.Text, nullable=True)

    # NEW: Enhanced file storage for code files - using LONGTEXT for larger content
    content = db.Column(db.Text, nullable=True)  # Store complete file content for code files (up to 2GB)
    is_code_file = db.Column(db.Boolean, default=False)  # Flag for code files that should be stored for discussion
    size = db.Column(db.Integer, nullable=True)  # File size in bytes
    file_metadata = db.Column(db.Text, nullable=True)  # JSON metadata (renamed from 'metadata' due to SQLAlchemy reservation)
    # Originating document for derived/converted files. Added live by a production
    # migration but never back-ported to the model; reconciled here at the v2.6.1
    # squash. Plain nullable integer to match live exactly (no FK constraint there).
    source_document_id = db.Column(db.Integer, nullable=True)

    # RAG Enhancement fields for intelligent document categorization
    content_category = db.Column(db.String(100), nullable=True)  # Style Guide, Brand Assets, Training Data, etc.
    relevance_score = db.Column(db.Float, nullable=True, default=5.0)  # RAG priority (1-10)
    summary = db.Column(db.Text, nullable=True)  # AI-generated summary of document
    rag_context = db.Column(db.Text, nullable=True)  # When/how this document should inform content

    # Folder hierarchy
    folder_id = db.Column(
        db.Integer,
        db.ForeignKey("folders.id", name="fk_document_folder_id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    # Optional entity links (nullable)
    client_id = db.Column(
        db.Integer,
        db.ForeignKey("clients.id", name="fk_document_client_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "projects.id", name="fk_document_project_id", ondelete="SET NULL"
        ),
        nullable=True,
        index=True,
    )
    website_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "websites.id", name="fk_document_website_id", ondelete="SET NULL"
        ),
        nullable=True,
        index=True,
    )
    tags = db.Column(db.Text, nullable=True)
    notes = db.Column(db.Text, nullable=True)  # User notes - used for RAG context
    indexing_job_id = db.Column(db.String(255), nullable=True, index=True)  # Progress tracking job ID
    uploaded_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )
    # Relationships
    folder = db.relationship("Folder", back_populates="documents")
    client = db.relationship("Client", backref=db.backref("client_documents", lazy="dynamic"))
    website = db.relationship(
        "Website", backref=db.backref("documents", lazy="dynamic")
    )

    def to_dict(self):
        from backend.utils.serialization_utils import format_logo_path
        folder_info = (
            {"id": self.folder.id, "name": self.folder.name, "path": self.folder.path} if self.folder else None
        )
        client_info = (
            {"id": self.client.id, "name": self.client.name, "logo_path": format_logo_path(self.client.logo_path)} if self.client else None
        )
        project_info = (
            {"id": self.project.id, "name": self.project.name} if self.project else None
        )
        website_info = (
            {"id": self.website.id, "url": self.website.url} if self.website else None
        )
        parsed_tags = []
        if self.tags:
            try:
                tags_data = json.loads(self.tags)
                if isinstance(tags_data, list):
                    parsed_tags = tags_data
                else:
                    parsed_tags = [
                        tag.strip() for tag in str(tags_data).split(",") if tag.strip()
                    ]
            except json.JSONDecodeError:
                parsed_tags = [
                    tag.strip() for tag in self.tags.split(",") if tag.strip()
                ]

        # Parse metadata if it exists
        parsed_metadata = {}
        if self.file_metadata:
            try:
                parsed_metadata = json.loads(self.file_metadata)
            except json.JSONDecodeError:
                parsed_metadata = {}
                
        return {
            "id": self.id,
            "filename": self.filename,
            "path": self.path,
            "type": self.type,
            "index_status": self.index_status,
            "indexed_at": self.indexed_at.isoformat() if self.indexed_at else None,
            "error_message": self.error_message,

            # Enhanced file storage fields
            "content": self.content,  # Complete file content for code files
            "is_code_file": self.is_code_file,  # Flag for code files
            "size": self.size,  # File size in bytes
            "metadata": parsed_metadata,  # Parsed metadata

            # RAG enhancement fields
            "content_category": self.content_category,
            "relevance_score": self.relevance_score,
            "summary": self.summary,
            "rag_context": self.rag_context,

            # Folder and entity links
            "folder_id": self.folder_id,
            "folder": folder_info,
            "client_id": self.client_id,
            "client": client_info,
            "project_id": self.project_id,
            "project": project_info,
            "website_id": self.website_id,
            "website": website_info,
            "tags": parsed_tags,
            "notes": self.notes,
            "indexing_job_id": self.indexing_job_id,  # Include job ID for progress tracking
            "uploaded_at": self.uploaded_at.isoformat() if self.uploaded_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def to_dict_light(self):
        """Lightweight serialization - no content, no relationship loads, no JSON parsing"""
        return {
            "id": self.id,
            "filename": self.filename,
            "path": self.path,
            "type": self.type,
            "size": self.size,
            "index_status": self.index_status,
            "is_code_file": self.is_code_file,
            "folder_id": self.folder_id,
            "uploaded_at": self.uploaded_at.isoformat() if self.uploaded_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class LLMSession(db.Model):
    __tablename__ = "llm_sessions"
    id = db.Column(db.String(36), primary_key=True)
    user = db.Column(db.String(80), nullable=False, index=True)
    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_llmsession_project_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Modal session: "chat" routes through the LLM as usual; "agent" routes
    # every non-slash message straight to /api/agent-control/execute. The
    # frontend reads this on session-load to show the right visual chrome,
    # and the user toggles via /agent and /chat slash commands.
    mode = db.Column(
        db.String(20), nullable=False, default="chat", server_default="chat"
    )
    # Plan mode, independent of chat/agent mode: research with read-only
    # tools, then act only on a plan the person approved (ChatPlan).
    plan_mode = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    messages = db.relationship(
        "LLMMessage", backref="session", lazy="dynamic", cascade="all, delete-orphan"
    )

    def __repr__(self):
        return f"<LLMSession {self.id}>"


class LLMMessage(db.Model):
    __tablename__ = "llm_messages"
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.String(36),
        db.ForeignKey("llm_sessions.id", name="fk_llmmessage_session_id"),
        nullable=False,
        index=True,
    )
    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_llmmessage_project_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    role = db.Column(db.String(10), nullable=False)
    content = db.Column(db.Text, nullable=False)
    extra_data = db.Column(db.JSON, nullable=True)
    timestamp = db.Column(
        db.DateTime, default=lambda: datetime.now(), index=True
    )
    __table_args__ = (
        CheckConstraint(
            role.in_(["user", "assistant", "system"]), name="ck_message_role"
        ),
    )

    def __repr__(self):
        return f"<LLMMessage {self.id} ({self.role})>"

    def to_dict(self):
        return {
            "id": self.id,
            "session_id": self.session_id,
            "project_id": self.project_id,
            "role": self.role,
            "content": self.content,
            "extra_data": self.extra_data,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
        }


class LLMSessionSummary(db.Model):
    """Rolling summaries for old chat history windows."""
    __tablename__ = "llm_session_summaries"

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(
        db.String(36),
        db.ForeignKey("llm_sessions.id", name="fk_llmsummary_session_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    start_message_id = db.Column(db.Integer, nullable=True)
    end_message_id = db.Column(db.Integer, nullable=True)
    summary = db.Column(db.Text, nullable=False)
    message_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "session_id": self.session_id,
            "start_message_id": self.start_message_id,
            "end_message_id": self.end_message_id,
            "summary": self.summary,
            "message_count": self.message_count,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SymbolHit(db.Model):
    """Runtime-liveness record: what code ACTUALLY RAN, not just what imported.

    Each row is one tracked symbol (a Celery task today; routes/tools later in
    Phase 2). `mode_flags` is a bitfield ORing together the execution modes a
    symbol was hit under (bit 1 = celery task, future bits = http/cli/etc).
    `static_reachability` is populated by the import-graph audit; a NULL/false
    value means "not known reachable", TRUE means "statically reachable" — the
    prune job never removes reachable-but-cold rows (once-a-month handlers).
    """
    __tablename__ = "symbol_hits"

    symbol_id = db.Column(db.String(128), primary_key=True)
    symbol_kind = db.Column(db.String(16))
    display_name = db.Column(db.String(255))
    module = db.Column(db.String(255), nullable=True)
    mode_flags = db.Column(db.Integer, default=0)
    hit_count = db.Column(db.BigInteger, default=0)
    last_fired_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)
    static_reachability = db.Column(db.Boolean, nullable=True)

    def to_dict(self):
        return {
            "symbol_id": self.symbol_id,
            "symbol_kind": self.symbol_kind,
            "display_name": self.display_name,
            "module": self.module,
            "mode_flags": self.mode_flags,
            "hit_count": self.hit_count,
            "last_fired_at": self.last_fired_at.isoformat() if self.last_fired_at else None,
            "static_reachability": self.static_reachability,
        }


def _shown_path(path):
    """A stored path as a page prints it (checkout-relative or ``~/...``).
    The sibling field keeps the real path for anything sent back."""
    return display_path(path) if path else path


class TrainingDataset(db.Model):
    __tablename__ = "training_datasets"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False, unique=True)
    description = db.Column(db.Text, nullable=True)
    path = db.Column(db.String(1024), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )

    def __repr__(self):
        return f"<TrainingDataset {self.id}: {self.name}>"

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "path": self.path,
            "display": {"path": _shown_path(self.path)},
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class DeviceProfile(db.Model):
    __tablename__ = "device_profiles"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    device_type = db.Column(db.String(50))  # 'gpu' or 'cpu'
    gpu_vram_mb = db.Column(db.Integer)
    system_ram_mb = db.Column(db.Integer)
    max_batch_size = db.Column(db.Integer, default=2)
    max_seq_length = db.Column(db.Integer, default=2048)
    supports_4bit = db.Column(db.Boolean, default=True)
    requires_cpu_offload = db.Column(db.Boolean, default=False)
    is_default = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)
    compute_capability = db.Column(db.String(10))  # CUDA compute capability e.g., "8.9"
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())

    def __repr__(self):
        return f"<DeviceProfile {self.id}: {self.name}>"

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "device_type": self.device_type,
            "gpu_vram_mb": self.gpu_vram_mb,
            "system_ram_mb": self.system_ram_mb,
            "max_batch_size": self.max_batch_size,
            "max_seq_length": self.max_seq_length,
            "supports_4bit": self.supports_4bit,
            "requires_cpu_offload": self.requires_cpu_offload,
            "is_default": self.is_default,
            "is_active": self.is_active,
            "compute_capability": self.compute_capability,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class TrainingJob(db.Model):
    __tablename__ = "training_jobs"
    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.String(64), unique=True, index=True)  # UUID
    name = db.Column(db.String(255))
    
    # Config
    base_model = db.Column(db.String(255))
    output_model_name = db.Column(db.String(255))
    dataset_id = db.Column(db.Integer, db.ForeignKey("training_datasets.id"))
    config_json = db.Column(db.Text)  # JSON: {steps, lr, batch, rank, seq_length}
    device_profile_id = db.Column(db.Integer, db.ForeignKey("device_profiles.id"))
    
    # Status
    pipeline_stage = db.Column(db.String(50))  # parsing, filtering, training, exporting, importing
    status = db.Column(db.String(50), default="pending")  # pending, running, completed, failed, cancelled
    progress = db.Column(db.Integer, default=0)  # 0-100
    current_step = db.Column(db.Integer, default=0)
    total_steps = db.Column(db.Integer)
    error_message = db.Column(db.Text)
    metrics_json = db.Column(db.Text)  # JSON: {loss, epoch, lr, etc}
    
    # Output
    lora_path = db.Column(db.String(1024))
    gguf_path = db.Column(db.String(1024))
    ollama_model_name = db.Column(db.String(255))
    quantization_level = db.Column(db.String(50))  # e.g., q4_k_m, q8_0, f16
    
    # Timing
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    started_at = db.Column(db.DateTime)
    completed_at = db.Column(db.DateTime)
    celery_task_id = db.Column(db.String(64))

    # Resume/Abort support
    checkpoint_path = db.Column(db.String(1024))  # Path to last checkpoint for resume
    pid = db.Column(db.Integer)  # Process ID for abort via SIGTERM
    is_resumable = db.Column(db.Boolean, default=False)  # Whether job can be resumed

    # Relationships
    dataset = db.relationship("TrainingDataset", backref="training_jobs")
    device_profile = db.relationship("DeviceProfile", backref="training_jobs")

    def __repr__(self):
        return f"<TrainingJob {self.id}: {self.job_id} - {self.name}>"

    def to_dict(self):
        config = {}
        metrics = {}
        try:
            if self.config_json:
                config = json.loads(self.config_json)
        except (ValueError, TypeError):
            pass
        try:
            if self.metrics_json:
                metrics = json.loads(self.metrics_json)
        except (ValueError, TypeError):
            pass

        return {
            "id": self.id,
            "job_id": self.job_id,
            "name": self.name,
            "base_model": self.base_model,
            "output_model_name": self.output_model_name,
            "dataset_id": self.dataset_id,
            "config": config,
            "device_profile_id": self.device_profile_id,
            "pipeline_stage": self.pipeline_stage,
            "status": self.status,
            "progress": self.progress,
            "current_step": self.current_step,
            "total_steps": self.total_steps,
            "error_message": self.error_message,
            "metrics": metrics,
            "lora_path": self.lora_path,
            "gguf_path": self.gguf_path,
            "ollama_model_name": self.ollama_model_name,
            "quantization_level": self.quantization_level,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "celery_task_id": self.celery_task_id,
            "checkpoint_path": self.checkpoint_path,
            "pid": self.pid,
            "is_resumable": self.is_resumable,
            "display": {
                "input_path": _shown_path(config.get("input_path")) if isinstance(config, dict) else None,
                "gguf_path": _shown_path(self.gguf_path),
                "error_message": display_text(self.error_message) if self.error_message else self.error_message,
            },
        }


# --- Content Generation Models ---

class Generation(db.Model):
    """Tracks content generation batches for traceability and persistence"""
    __tablename__ = "generations"

    id = db.Column(db.String(36), primary_key=True)  # UUID
    site_key = db.Column(db.String(255), nullable=True, index=True)  # Maps to website selection
    delimiter = db.Column(db.String(10), nullable=False, default=',')  # CSV delimiter
    structured_html = db.Column(db.Boolean, nullable=False, default=False)
    brand_tone = db.Column(db.String(50), nullable=True)
    meta_json = db.Column(db.Text, nullable=True)  # JSON: phone, contactUrl, location, services, hours, socials
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), nullable=False)

    # FileGenerationPage context fields
    client = db.Column(db.String(255), nullable=True, index=True)
    project = db.Column(db.String(255), nullable=True)
    website = db.Column(db.String(500), nullable=True)
    competitor = db.Column(db.String(500), nullable=True)

    # Relationships
    pages = db.relationship("Page", back_populates="generation", lazy="dynamic", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Generation {self.id}: {self.site_key}>"

    def to_dict(self):
        meta = {}
        if self.meta_json:
            try:
                meta = json.loads(self.meta_json)
            except (json.JSONDecodeError, TypeError):
                meta = {}

        return {
            "id": self.id,
            "site_key": self.site_key,
            "delimiter": self.delimiter,
            "structured_html": self.structured_html,
            "brand_tone": self.brand_tone,
            "meta": meta,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "page_count": self.pages.count() if hasattr(self, 'pages') else 0,
            "client": self.client,
            "project": self.project,
            "website": self.website,
            "competitor": self.competitor
        }


class Page(db.Model):
    """Individual generated pages/posts with content and metadata"""
    __tablename__ = "pages"

    id = db.Column(db.String(36), primary_key=True)  # UUID
    generation_id = db.Column(db.String(36), db.ForeignKey("generations.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.Text, nullable=False)
    slug = db.Column(db.String(500), nullable=False, index=True)
    category = db.Column(db.Text, nullable=True)
    tags = db.Column(db.Text, nullable=True)  # JSON array or comma-separated
    content = db.Column(db.Text, nullable=False)  # HTML or plaintext per toggle
    excerpt = db.Column(db.Text, nullable=True)
    meta_json = db.Column(db.Text, nullable=True)  # JSON: any per-row extras
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), nullable=False)

    # Approval/deletion status
    status = db.Column(db.String(20), nullable=False, default='pending', index=True)  # pending, approved, deleted
    approved_at = db.Column(db.DateTime, nullable=True)
    deleted_at = db.Column(db.DateTime, nullable=True)

    # Relationships
    generation = db.relationship("Generation", back_populates="pages")

    # Indexes for performance
    __table_args__ = (
        Index("ix_page_generation_created", "generation_id", "created_at"),
        Index("ix_page_slug_generation", "slug", "generation_id"),
    )

    def __repr__(self):
        return f"<Page {self.id}: {self.title[:50]}>"

    def to_dict(self):
        meta = {}
        if self.meta_json:
            try:
                meta = json.loads(self.meta_json)
            except (json.JSONDecodeError, TypeError):
                meta = {}

        return {
            "id": self.id,
            "generation_id": self.generation_id,
            "title": self.title,
            "slug": self.slug,
            "category": self.category,
            "tags": self.tags,
            "content": self.content,
            "excerpt": self.excerpt,
            "meta": meta,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "status": self.status,
            "approved_at": self.approved_at.isoformat() if self.approved_at else None,
            "deleted_at": self.deleted_at.isoformat() if self.deleted_at else None
        }


class Image(db.Model):
    """Image asset management for future roadmap"""
    __tablename__ = "images"

    id = db.Column(db.String(36), primary_key=True)  # UUID
    hash = db.Column(db.String(64), nullable=False, unique=True, index=True)  # File hash for deduplication
    file_name = db.Column(db.String(255), nullable=False)
    file_path = db.Column(db.String(1024), nullable=True)  # Path to stored file
    file_size = db.Column(db.Integer, nullable=True)  # File size in bytes
    mime_type = db.Column(db.String(100), nullable=True)
    tags = db.Column(db.Text, nullable=True)  # JSON array of tags
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), nullable=False)
    last_used_at = db.Column(db.DateTime, nullable=True)

    # Indexes
    __table_args__ = (
        Index("ix_image_hash_filename", "hash", "file_name"),
        Index("ix_image_created_used", "created_at", "last_used_at"),
    )

    def __repr__(self):
        return f"<Image {self.id}: {self.file_name}>"

    def to_dict(self):
        tags = []
        if self.tags:
            try:
                tags = json.loads(self.tags)
            except (json.JSONDecodeError, TypeError):
                tags = []

        return {
            "id": self.id,
            "hash": self.hash,
            "file_name": self.file_name,
            "file_path": self.file_path,
            "file_size": self.file_size,
            "mime_type": self.mime_type,
            "tags": tags,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None
        }


# --- Interconnector Models ---
class InterconnectorNode(db.Model):
    """Track registered interconnector nodes."""
    __tablename__ = "interconnector_nodes"
    node_id = db.Column(db.String(36), primary_key=True)  # UUID
    node_name = db.Column(db.String(255), nullable=False)
    host = db.Column(db.String(255), nullable=False)
    port = db.Column(db.Integer(), nullable=False)
    node_mode = db.Column(db.String(50), nullable=False)  # master/client
    status = db.Column(db.String(50), nullable=False, default="active")  # active/inactive/disconnected
    last_heartbeat = db.Column(db.DateTime(), nullable=True)
    # Structured hardware profile (hardware.json contents). Replaces the old
    # `capabilities` minimal blob. See plans/2026-04-21-cluster-foundation-*.md.
    hardware_profile = db.Column(db.Text(), nullable=False, server_default="{}", default="{}")
    # Flipped by the heartbeat sweeper (cluster_heartbeat_sweeper.py, added in Task 13) when
    # last_heartbeat goes stale. Routing excludes offline nodes.
    online = db.Column(db.Boolean(), nullable=False, server_default=db.true(), default=True)
    sync_entities = db.Column(db.Text(), nullable=True)  # JSON array
    registered_at = db.Column(db.DateTime(), default=lambda: datetime.now())
    last_sync_time = db.Column(db.DateTime(), nullable=True)
    model_name = db.Column(db.String(100))
    vram_total = db.Column(db.Integer)  # MB
    vram_free = db.Column(db.Integer)  # MB
    specialties = db.Column(db.Text(), default="[]")  # JSON array
    current_load = db.Column(db.Float, default=0.0)  # 0.0-1.0

    def __repr__(self):
        return f"<InterconnectorNode {self.node_id}: {self.node_name}>"

    def to_dict(self):
        import json
        return {
            "node_id": self.node_id,
            "node_name": self.node_name,
            "host": self.host,
            "port": self.port,
            "node_mode": self.node_mode,
            "status": self.status,
            "last_heartbeat": self.last_heartbeat.isoformat() if self.last_heartbeat else None,
            "hardware_profile": json.loads(self.hardware_profile) if self.hardware_profile else {},
            "online": self.online,
            "sync_entities": json.loads(self.sync_entities) if self.sync_entities else [],
            "registered_at": self.registered_at.isoformat() if self.registered_at else None,
            "last_sync_time": self.last_sync_time.isoformat() if self.last_sync_time else None,
            "model_name": self.model_name,
            "vram_total": self.vram_total,
            "vram_free": self.vram_free,
            "specialties": json.loads(self.specialties) if self.specialties else [],
            "current_load": self.current_load,
        }


class InterconnectorSyncHistory(db.Model):
    """Track synchronization history."""
    __tablename__ = "interconnector_sync_history"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(db.String(36), db.ForeignKey("interconnector_nodes.node_id", ondelete="CASCADE"), nullable=False)
    sync_direction = db.Column(db.String(50), nullable=False)  # pull/push/bidirectional
    entities_synced = db.Column(db.Text(), nullable=True)  # JSON array
    items_processed = db.Column(db.Integer(), nullable=False, default=0)
    items_created = db.Column(db.Integer(), nullable=False, default=0)
    items_updated = db.Column(db.Integer(), nullable=False, default=0)
    conflicts_resolved = db.Column(db.Integer(), nullable=False, default=0)
    sync_duration_ms = db.Column(db.Integer(), nullable=True)
    status = db.Column(db.String(50), nullable=False, default="success")  # success/failed/partial
    error_message = db.Column(db.Text(), nullable=True)
    sync_timestamp = db.Column(db.DateTime(), default=lambda: datetime.now())

    node = db.relationship("InterconnectorNode", backref="sync_history")

    def __repr__(self):
        return f"<InterconnectorSyncHistory {self.id}: {self.sync_direction} @ {self.sync_timestamp}>"

    def to_dict(self):
        import json
        return {
            "id": self.id,
            "node_id": self.node_id,
            "sync_direction": self.sync_direction,
            "entities_synced": json.loads(self.entities_synced) if self.entities_synced else [],
            "items_processed": self.items_processed,
            "items_created": self.items_created,
            "items_updated": self.items_updated,
            "conflicts_resolved": self.conflicts_resolved,
            "sync_duration_ms": self.sync_duration_ms,
            "status": self.status,
            "error_message": self.error_message,
            "sync_timestamp": self.sync_timestamp.isoformat() if self.sync_timestamp else None,
        }


class InterconnectorConflict(db.Model):
    """Track synchronization conflicts."""
    __tablename__ = "interconnector_conflicts"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(db.String(36), db.ForeignKey("interconnector_nodes.node_id", ondelete="CASCADE"), nullable=False)
    entity_type = db.Column(db.String(100), nullable=False)  # clients, projects, etc.
    entity_id = db.Column(db.String(255), nullable=False)  # String to handle different ID types
    local_data = db.Column(db.Text(), nullable=True)  # JSON
    remote_data = db.Column(db.Text(), nullable=True)  # JSON
    conflict_fields = db.Column(db.Text(), nullable=True)  # JSON array of conflicting field names
    resolution_strategy = db.Column(db.String(50), nullable=True)  # last_write_wins, manual, etc.
    resolved = db.Column(db.Boolean(), nullable=False, default=False)
    resolved_at = db.Column(db.DateTime(), nullable=True)
    resolved_by = db.Column(db.String(255), nullable=True)  # node_id that resolved it
    created_at = db.Column(db.DateTime(), default=lambda: datetime.now())

    node = db.relationship("InterconnectorNode", backref="conflicts")

    def __repr__(self):
        return f"<InterconnectorConflict {self.id}: {self.entity_type}#{self.entity_id}>"

    def to_dict(self):
        import json
        return {
            "id": self.id,
            "node_id": self.node_id,
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "local_data": json.loads(self.local_data) if self.local_data else None,
            "remote_data": json.loads(self.remote_data) if self.remote_data else None,
            "conflict_fields": json.loads(self.conflict_fields) if self.conflict_fields else [],
            "resolution_strategy": self.resolution_strategy,
            "resolved": self.resolved,
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
            "resolved_by": self.resolved_by,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class InterconnectorPendingChange(db.Model):
    """Queue pending changes when offline."""
    __tablename__ = "interconnector_pending_changes"
    id = db.Column(db.Integer, primary_key=True)
    change_type = db.Column(db.String(50), nullable=False)  # create/update/delete
    entity_type = db.Column(db.String(100), nullable=False)
    entity_id = db.Column(db.String(255), nullable=False)
    entity_data = db.Column(db.Text(), nullable=True)  # JSON
    queued_at = db.Column(db.DateTime(), default=lambda: datetime.now())
    retry_count = db.Column(db.Integer(), nullable=False, default=0)
    last_retry_at = db.Column(db.DateTime(), nullable=True)
    status = db.Column(db.String(50), nullable=False, default="pending")  # pending/processing/failed/success

    def __repr__(self):
        return f"<InterconnectorPendingChange {self.id}: {self.change_type} {self.entity_type}#{self.entity_id}>"

    def to_dict(self):
        import json
        return {
            "id": self.id,
            "change_type": self.change_type,
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "entity_data": json.loads(self.entity_data) if self.entity_data else None,
            "queued_at": self.queued_at.isoformat() if self.queued_at else None,
            "retry_count": self.retry_count,
            "last_retry_at": self.last_retry_at.isoformat() if self.last_retry_at else None,
            "status": self.status,
        }


# --- Interconnector Sync Profiles ---
class InterconnectorSyncProfile(db.Model):
    """Predefined sync configuration profiles."""
    __tablename__ = "interconnector_sync_profiles"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False, unique=True, index=True)
    description = db.Column(db.Text(), nullable=True)
    profile_type = db.Column(db.String(50))  # quick/full/custom/minimal/code_only/data_only
    entity_config = db.Column(db.Text())  # JSON: entity filters
    file_config = db.Column(db.Text())  # JSON: file filters
    is_default = db.Column(db.Boolean(), default=False)
    created_at = db.Column(db.DateTime(), default=lambda: datetime.now())
    updated_at = db.Column(db.DateTime(), onupdate=lambda: datetime.now())

    def to_dict(self):
        import json
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "profile_type": self.profile_type,
            "entity_config": json.loads(self.entity_config) if self.entity_config else {},
            "file_config": json.loads(self.file_config) if self.file_config else {},
            "is_default": self.is_default,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


# --- Interconnector Broadcast Models ---
class InterconnectorBroadcast(db.Model):
    """Track broadcast push operations from master."""
    __tablename__ = "interconnector_broadcasts"

    id = db.Column(db.String(36), primary_key=True)  # UUID
    sync_type = db.Column(db.String(20), nullable=False)  # entities/files/both
    entities = db.Column(db.Text())  # JSON array
    file_paths = db.Column(db.Text())  # JSON array
    require_approval = db.Column(db.Boolean(), default=True)
    priority = db.Column(db.String(20), default="normal")
    status = db.Column(db.String(50), default="pending")
    initiated_at = db.Column(db.DateTime(), default=lambda: datetime.now())
    scheduled_for = db.Column(db.DateTime(), nullable=True)
    completed_at = db.Column(db.DateTime(), nullable=True)
    total_clients = db.Column(db.Integer(), default=0)
    successful_count = db.Column(db.Integer(), default=0)
    failed_count = db.Column(db.Integer(), default=0)
    pending_count = db.Column(db.Integer(), default=0)

    def to_dict(self):
        import json
        return {
            "id": self.id,
            "sync_type": self.sync_type,
            "entities": json.loads(self.entities) if self.entities else [],
            "file_paths": json.loads(self.file_paths) if self.file_paths else [],
            "require_approval": self.require_approval,
            "priority": self.priority,
            "status": self.status,
            "initiated_at": self.initiated_at.isoformat() if self.initiated_at else None,
            "scheduled_for": self.scheduled_for.isoformat() if self.scheduled_for else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "total_clients": self.total_clients,
            "successful_count": self.successful_count,
            "failed_count": self.failed_count,
            "pending_count": self.pending_count,
        }


class InterconnectorBroadcastTarget(db.Model):
    """Track individual client targets in a broadcast."""
    __tablename__ = "interconnector_broadcast_targets"

    id = db.Column(db.Integer, primary_key=True)
    broadcast_id = db.Column(
        db.String(36),
        db.ForeignKey("interconnector_broadcasts.id", ondelete="CASCADE"),
    )
    node_id = db.Column(
        db.String(36),
        db.ForeignKey("interconnector_nodes.node_id", ondelete="CASCADE"),
    )
    status = db.Column(db.String(50), default="pending")
    started_at = db.Column(db.DateTime(), nullable=True)
    completed_at = db.Column(db.DateTime(), nullable=True)
    items_pushed = db.Column(db.Integer(), default=0)
    error_message = db.Column(db.Text(), nullable=True)
    retry_count = db.Column(db.Integer(), default=0)
    approval_status = db.Column(db.String(50), default="pending")  # pending/approved/declined

    def to_dict(self):
        return {
            "id": self.id,
            "broadcast_id": self.broadcast_id,
            "node_id": self.node_id,
            "status": self.status,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "items_pushed": self.items_pushed,
            "error_message": self.error_message,
            "retry_count": self.retry_count,
            "approval_status": self.approval_status,
        }


# --- Interconnector Approvals ---
class InterconnectorPendingApproval(db.Model):
    """Track pending approval requests for file/entity sync."""
    __tablename__ = "interconnector_pending_approvals"

    id = db.Column(db.Integer, primary_key=True)
    push_id = db.Column(db.String(36), nullable=False)  # From broadcast/manual push
    source_node = db.Column(db.String(36), nullable=False)  # Master node ID
    sync_type = db.Column(db.String(20), nullable=False)  # files/entities/both
    files_data = db.Column(db.Text())  # JSON: list of file changes
    entities_data = db.Column(db.Text())  # JSON: entity changes
    received_at = db.Column(db.DateTime(), default=lambda: datetime.now())
    reviewed_at = db.Column(db.DateTime(), nullable=True)
    status = db.Column(db.String(50), default="pending")  # pending/approved/declined/partial
    decision_reason = db.Column(db.Text(), nullable=True)
    approved_files = db.Column(db.Text(), nullable=True)  # JSON: partial approval
    approved_entities = db.Column(db.Text(), nullable=True)  # JSON: partial approval
    auto_applied = db.Column(db.Boolean(), default=False)

    def to_dict(self):
        import json
        return {
            "id": self.id,
            "push_id": self.push_id,
            "source_node": self.source_node,
            "sync_type": self.sync_type,
            "files_data": json.loads(self.files_data) if self.files_data else [],
            "entities_data": json.loads(self.entities_data) if self.entities_data else {},
            "received_at": self.received_at.isoformat() if self.received_at else None,
            "reviewed_at": self.reviewed_at.isoformat() if self.reviewed_at else None,
            "status": self.status,
            "decision_reason": self.decision_reason,
            "approved_files": json.loads(self.approved_files) if self.approved_files else [],
            "approved_entities": json.loads(self.approved_entities) if self.approved_entities else {},
            "auto_applied": self.auto_applied,
        }


class InterconnectorNodeIdentity(db.Model):
    """A machine's public key, as enrolled on the master (backend/utils/node_auth.py).

    pending until the operator approves it; only an approved machine gets
    certificates. revoked stops its certificates at once. The node row in
    interconnector_nodes is created on the first enrolment after approval.
    """
    __tablename__ = "interconnector_node_identities"

    node_id = db.Column(db.String(36), primary_key=True)
    public_key = db.Column(db.String(64), nullable=False)  # raw Ed25519, base64url
    status = db.Column(db.String(20), nullable=False, default="pending")  # pending/approved/revoked
    node_name = db.Column(db.String(255), nullable=True)
    hostname = db.Column(db.String(255), nullable=True)
    host = db.Column(db.String(255), nullable=True)  # address the request came from
    requested_at = db.Column(db.DateTime(), default=lambda: datetime.now())
    decided_at = db.Column(db.DateTime(), nullable=True)
    cert_expires_at = db.Column(db.DateTime(), nullable=True)

    def to_dict(self):
        from backend.utils.node_auth import fingerprint
        return {
            "node_id": self.node_id,
            "fingerprint": fingerprint(self.public_key),
            "status": self.status,
            "node_name": self.node_name,
            "hostname": self.hostname,
            "host": self.host,
            "requested_at": self.requested_at.isoformat() if self.requested_at else None,
            "decided_at": self.decided_at.isoformat() if self.decided_at else None,
            "cert_expires_at": self.cert_expires_at.isoformat() if self.cert_expires_at else None,
        }


# --- Uncle Claude Family Architecture Models ---
class InterconnectorLearning(db.Model):
    __tablename__ = "interconnector_learnings"

    id = db.Column(db.Integer, primary_key=True)
    source_node_id = db.Column(db.String(36), nullable=False)
    timestamp = db.Column(db.DateTime(), default=lambda: datetime.now(), nullable=False)
    learning_type = db.Column(db.String(50), nullable=False)  # bug_fix, optimization, pattern, model_insight, security
    description = db.Column(db.Text(), nullable=False)
    code_diff = db.Column(db.Text())
    confidence = db.Column(db.Float, default=0.5)
    model_used = db.Column(db.String(100))
    applied_by = db.Column(db.Text(), default="[]")  # JSON array of node_ids
    uncle_reviewed = db.Column(db.Boolean(), default=False)
    uncle_feedback = db.Column(db.Text())

    def to_dict(self):
        return {
            "id": self.id,
            "source_node_id": self.source_node_id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "learning_type": self.learning_type,
            "description": self.description,
            "code_diff": self.code_diff,
            "confidence": self.confidence,
            "model_used": self.model_used,
            "applied_by": json.loads(self.applied_by) if self.applied_by else [],
            "uncle_reviewed": self.uncle_reviewed,
            "uncle_feedback": self.uncle_feedback,
        }


class SelfImprovementRun(db.Model):
    __tablename__ = "self_improvement_runs"

    id = db.Column(db.Integer, primary_key=True)
    timestamp = db.Column(db.DateTime(), default=lambda: datetime.now(), nullable=False)
    node_id = db.Column(db.String(36))
    trigger = db.Column(db.String(50), nullable=False)  # scheduled, reactive, directed, family_learning
    status = db.Column(db.String(50), default="running")  # running, success, failed, blocked_by_guardian
    test_results_before = db.Column(db.Text())  # JSON
    test_results_after = db.Column(db.Text())  # JSON
    changes_made = db.Column(db.Text(), default="[]")  # JSON array of {file, diff}
    uncle_reviewed = db.Column(db.Boolean(), default=False)
    uncle_feedback = db.Column(db.Text())
    learning_id = db.Column(db.Integer, db.ForeignKey("interconnector_learnings.id", name="fk_sir_learning_id", ondelete="SET NULL"), nullable=True)
    error_message = db.Column(db.Text())
    duration_seconds = db.Column(db.Float)

    learning = db.relationship("InterconnectorLearning", backref="improvement_runs", lazy="select")

    def to_dict(self):
        return {
            "id": self.id,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "node_id": self.node_id,
            "trigger": self.trigger,
            "status": self.status,
            "test_results_before": json.loads(self.test_results_before) if self.test_results_before else None,
            "test_results_after": json.loads(self.test_results_after) if self.test_results_after else None,
            "changes_made": json.loads(self.changes_made) if self.changes_made else [],
            "uncle_reviewed": self.uncle_reviewed,
            "uncle_feedback": self.uncle_feedback,
            "learning_id": self.learning_id,
            "error_message": self.error_message,
            "duration_seconds": self.duration_seconds,
        }


class PendingFix(db.Model):
    """Staged code fixes awaiting review before application.

    run_id nullable=True is *intentional* for ad-hoc/manual proposals
    (e.g. direct guarded_code edits, lesson reconciler, or UI-triggered outside
    a SelfImprovementRun). Per infra/security audit (data-integrity wart noted
    in CLAUDE.md etc.). UI should group these under "manual/ad-hoc".
    Prefer providing run_id when possible for audit trail.
    """
    __tablename__ = "pending_fixes"

    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, db.ForeignKey("self_improvement_runs.id", name="fk_pendingfix_run_id", ondelete="CASCADE"), nullable=True)
    file_path = db.Column(db.String(1024), nullable=False)
    original_content = db.Column(db.Text())  # old_text passed to edit_code
    proposed_new_content = db.Column(db.Text())  # new_text passed to edit_code
    proposed_diff = db.Column(db.Text(), nullable=False)  # unified diff for display
    fix_description = db.Column(db.Text())
    severity = db.Column(db.String(20), default="medium")  # critical, high, medium, low
    status = db.Column(db.String(20), default="proposed")  # proposed, triaged, approved, applied, rejected
    reviewed_by = db.Column(db.String(50))  # uncle_claude, user, or null
    review_notes = db.Column(db.Text())
    created_at = db.Column(db.DateTime(), default=lambda: datetime.now())
    reviewed_at = db.Column(db.DateTime())
    applied_at = db.Column(db.DateTime())

    run = db.relationship("SelfImprovementRun", backref="pending_fixes", lazy="select")

    def to_dict(self):
        return {
            "id": self.id,
            "run_id": self.run_id,
            # Repo-relative for display: the absolute path names the machine
            # and the account, and the Settings dialog is on camera in Ep 11.
            "file_path": self.display_path(),
            "proposed_diff": self.proposed_diff,
            "fix_description": self.fix_description,
            "severity": self.severity,
            "status": self.status,
            "reviewed_by": self.reviewed_by,
            "review_notes": self.review_notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "reviewed_at": self.reviewed_at.isoformat() if self.reviewed_at else None,
            "applied_at": self.applied_at.isoformat() if self.applied_at else None,
        }

    def display_path(self) -> str:
        """The stored path relative to the repo root when it lies inside it."""
        path = self.file_path or ""
        try:
            import os
            from backend import config
            root = os.path.realpath(str(config.GUAARDVARK_ROOT))
            real = os.path.realpath(path)
            if real == root or real.startswith(root + os.sep):
                return os.path.relpath(real, root)
        except Exception:
            pass
        return path


# --- WordPress Integration Models ---
class WordPressSite(db.Model):
    """Track registered WordPress sites for content pull/push operations."""
    __tablename__ = "wordpress_sites"
    id = db.Column(db.Integer, primary_key=True)
    url = db.Column(db.String(2048), nullable=False, unique=True)
    site_name = db.Column(db.String(255), nullable=True)
    username = db.Column(db.String(255), nullable=True)  # Optional, only for direct WordPress REST API
    # Kept empty. The LLAMANATOR2 API key or WordPress Application Password
    # lives in the credential store (backend.services.wordpress_credentials);
    # rows from older installs are moved there at startup.
    api_key = db.Column(db.Text, nullable=False, default="")
    connection_type = db.Column(db.String(50), default="llamanator", nullable=False)  # "llamanator" or "wordpress"
    client_id = db.Column(
        db.Integer,
        db.ForeignKey("clients.id", name="fk_wp_site_client_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_wp_site_project_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    website_id = db.Column(
        db.Integer,
        db.ForeignKey("websites.id", name="fk_wp_site_website_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    pull_settings = db.Column(db.Text, nullable=True)  # JSON: what to pull, filters
    push_settings = db.Column(db.Text, nullable=True)  # JSON: what to push, auto-push settings
    status = db.Column(db.String(50), default="active", nullable=False, index=True)  # active/inactive/error
    last_pull_at = db.Column(db.DateTime, nullable=True)
    last_push_at = db.Column(db.DateTime, nullable=True)
    last_test_at = db.Column(db.DateTime, nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )
    
    # Relationships
    client_ref = db.relationship("Client", backref=db.backref("wordpress_sites", lazy="dynamic"))
    project_ref = db.relationship("Project", backref=db.backref("wordpress_sites", lazy="dynamic"))
    website_ref = db.relationship("Website", backref=db.backref("wordpress_sites", lazy="dynamic"))
    pages = db.relationship("WordPressPage", back_populates="wordpress_site", lazy="dynamic", cascade="all, delete-orphan")
    
    def __repr__(self):
        return f"<WordPressSite {self.id}: {self.url}>"
    
    def to_dict(self):
        pull_settings = {}
        push_settings = {}
        if self.pull_settings:
            try:
                pull_settings = json.loads(self.pull_settings)
            except (json.JSONDecodeError, TypeError):
                pull_settings = {}
        if self.push_settings:
            try:
                push_settings = json.loads(self.push_settings)
            except (json.JSONDecodeError, TypeError):
                push_settings = {}

        from backend.services.wordpress_credentials import key_status

        key = key_status(self)
        return {
            "id": self.id,
            "url": self.url,
            "site_name": self.site_name,
            "username": self.username if self.username else None,  # Convert empty string to None for API
            # Never the key itself: whether one is stored, and its last four characters.
            "has_api_key": key["configured"],
            "api_key_hint": key["hint"],
            "api_key_encrypted": key["encrypted"],
            "connection_type": self.connection_type,
            "client_id": self.client_id,
            "client": {"id": self.client_ref.id, "name": self.client_ref.name} if self.client_ref else None,
            "project_id": self.project_id,
            "project": {"id": self.project_ref.id, "name": self.project_ref.name} if self.project_ref else None,
            "website_id": self.website_id,
            "website": {"id": self.website_ref.id, "url": self.website_ref.url} if self.website_ref else None,
            "pull_settings": pull_settings,
            "push_settings": push_settings,
            "status": self.status,
            "last_pull_at": self.last_pull_at.isoformat() if self.last_pull_at else None,
            "last_push_at": self.last_push_at.isoformat() if self.last_push_at else None,
            "last_test_at": self.last_test_at.isoformat() if self.last_test_at else None,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "page_count": self.pages.count() if hasattr(self, "pages") else 0,
        }


# --- Outbound Connection Models ---
class Connection(db.Model):
    """A configured outbound endpoint: a social account, AI provider or MCP server.

    Metadata only. Secrets live in the 0600 credential store keyed by
    ``credential_ref`` — see ``backend.utils.credential_store``.
    """
    __tablename__ = "connections"
    __table_args__ = (
        db.UniqueConstraint(
            "family", "provider", "account_slug",
            name="uq_connection_family_provider_account",
        ),
        db.Index("ix_connection_family_status", "family", "status"),
    )

    id = db.Column(db.Integer, primary_key=True)
    family = db.Column(db.String(24), nullable=False, index=True)  # social/ai_provider/mcp_server
    provider = db.Column(db.String(50), nullable=False, index=True)  # youtube/bluesky/mastodon
    account_slug = db.Column(db.String(64), nullable=False, default="default")
    display_name = db.Column(db.String(255), nullable=True)
    handle = db.Column(db.String(255), nullable=True)  # @handle / channel id / instance URL
    auth_kind = db.Column(db.String(24), nullable=False, default="api_token")
    credential_ref = db.Column(db.String(255), nullable=True, unique=True)
    credential_source = db.Column(db.String(16), nullable=False, default="file")  # file/env/none
    scopes = db.Column(db.Text, nullable=True)  # JSON array
    config = db.Column(db.Text, nullable=True)  # JSON, non-secret options only
    capabilities_cache = db.Column(db.Text, nullable=True)  # JSON snapshot of the provider spec
    status = db.Column(db.String(24), nullable=False, default="unconfigured", index=True)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    token_expires_at = db.Column(db.DateTime, nullable=True)
    last_test_at = db.Column(db.DateTime, nullable=True)
    last_used_at = db.Column(db.DateTime, nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )

    def __repr__(self):
        return f"<Connection {self.id}: {self.family}/{self.provider}/{self.account_slug}>"

    @property
    def ref(self):
        """Credential-store key for this connection."""
        return self.credential_ref or f"{self.family}:{self.provider}:{self.account_slug}"

    def _json_field(self, raw, fallback):
        if not raw:
            return fallback
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return fallback

    def _public_opt_in(self):
        """Whether this connection may use the visibilities its provider holds
        back, and why: the effective state, with the provider's legacy
        install-wide setting applied (``gates.public_opt_in_state``). None
        when the provider holds none back, or the state cannot be read."""
        try:
            from backend.services.connections.gates import public_opt_in_state

            return public_opt_in_state(self.provider, self.config)
        except Exception:  # noqa: BLE001 - must not 500 the list; the publish path re-checks
            return None

    def to_dict(self, *, env_keys=()):
        """Serialise for the API. Never emits a secret value."""
        status = {
            "configured": False,
            "hint": "",
            "source": "none",
            "fields": [],
            "encrypted": False,
        }
        try:
            from backend.utils.credential_store import get_status

            status = get_status(self.ref, env_keys=env_keys)
        except Exception:  # noqa: BLE001 - a broken store must not 500 the list
            pass

        return {
            "id": self.id,
            "family": self.family,
            "provider": self.provider,
            "account_slug": self.account_slug,
            "display_name": self.display_name,
            "handle": self.handle,
            "auth_kind": self.auth_kind,
            "credential_source": status.get("source", self.credential_source),
            "has_credentials": bool(status.get("configured")),
            "credential_hint": status.get("hint", ""),
            "credential_fields": status.get("fields", []),
            "credential_encrypted": bool(status.get("encrypted")),
            "credential_env_key": status.get("env_key"),
            "scopes": self._json_field(self.scopes, []),
            "config": self._json_field(self.config, {}),
            "capabilities": self._json_field(self.capabilities_cache, {}),
            "public_opt_in": self._public_opt_in(),
            "status": self.status,
            "enabled": self.enabled,
            "token_expires_at": self.token_expires_at.isoformat() if self.token_expires_at else None,
            "last_test_at": self.last_test_at.isoformat() if self.last_test_at else None,
            "last_used_at": self.last_used_at.isoformat() if self.last_used_at else None,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class PublishRecord(db.Model):
    """State machine and audit row for one publish attempt.

    Distinct from ``SocialOutreachLog``: that table is "comment on someone
    else's thread", this is "post my own asset". They share the Redis cadence
    budget so the two paths cannot collectively exceed one per-platform limit.
    """
    __tablename__ = "publish_records"

    id = db.Column(db.Integer, primary_key=True)
    connection_id = db.Column(
        db.Integer,
        db.ForeignKey("connections.id", name="fk_publish_connection_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Denormalised so history survives deleting the connection.
    platform = db.Column(db.String(50), nullable=False, index=True)
    document_id = db.Column(
        db.Integer,
        db.ForeignKey("documents.id", name="fk_publish_document_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    media_refs = db.Column(db.Text, nullable=True)  # JSON [{document_id, path, mime, bytes}]
    title = db.Column(db.String(512), nullable=True)
    body = db.Column(db.Text, nullable=True)
    link_url = db.Column(db.String(2048), nullable=True)
    tags = db.Column(db.Text, nullable=True)  # JSON array
    visibility = db.Column(db.String(24), nullable=False, default="private")
    status = db.Column(db.String(24), nullable=False, default="queued", index=True)
    remote_id = db.Column(db.String(255), nullable=True)
    remote_url = db.Column(db.String(2048), nullable=True)
    task_id = db.Column(
        db.Integer,
        db.ForeignKey("tasks.id", name="fk_publish_task_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    error_message = db.Column(db.Text, nullable=True)
    requested_by = db.Column(db.String(64), nullable=False, default="ui")  # ui/chat/mcp/schedule
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )
    posted_at = db.Column(db.DateTime, nullable=True)
    # When it should go public; None means as soon as it is approved.
    scheduled_at = db.Column(db.DateTime, nullable=True, index=True)
    # The platform holds it for scheduled_at (remote_id names the held post).
    scheduled_natively = db.Column(db.Boolean, nullable=False, default=False)
    # When a person approved it on the Approvals page. A scheduled record goes
    # out only with it, or when gates.requires_approval says it needs none.
    approved_at = db.Column(db.DateTime, nullable=True)
    # The post discloses AI use, by the platform's mechanism (see AIDisclosure).
    ai_disclosure = db.Column(db.Boolean, nullable=False, default=False)
    # When Delete on platform removed it.
    deleted_at = db.Column(db.DateTime, nullable=True)
    # JSON {name: value} for the provider's per-post fields (ProviderSpec.post_fields).
    post_options = db.Column(db.Text, nullable=True)
    # Raised by each saved edit while it waits for approval; an approval names
    # the revision the person was shown (publish_service.approve).
    revision = db.Column(db.Integer, nullable=False, default=0)
    # The last edit: when, from which source (gates.KNOWN_SOURCES), and a JSON
    # list of every field changed since it was queued.
    edited_at = db.Column(db.DateTime, nullable=True)
    edited_by = db.Column(db.String(64), nullable=True)
    edited_fields = db.Column(db.Text, nullable=True)

    connection = db.relationship("Connection", backref=db.backref("publishes", lazy="dynamic"))

    def __repr__(self):
        return f"<PublishRecord {self.id}: {self.platform} {self.status}>"

    def to_dict(self):
        def _json(raw, fallback):
            if not raw:
                return fallback
            try:
                return json.loads(raw)
            except (ValueError, TypeError):
                return fallback

        return {
            "id": self.id,
            "connection_id": self.connection_id,
            "platform": self.platform,
            "document_id": self.document_id,
            "media_refs": _json(self.media_refs, []),
            "title": self.title,
            "body": self.body,
            "link_url": self.link_url,
            "tags": _json(self.tags, []),
            "visibility": self.visibility,
            "status": self.status,
            "remote_id": self.remote_id,
            "remote_url": self.remote_url,
            "task_id": self.task_id,
            "attempt_count": self.attempt_count,
            "error_message": self.error_message,
            "requested_by": self.requested_by,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "posted_at": self.posted_at.isoformat() if self.posted_at else None,
            # Scheduling times carry the server's offset, so a browser in another
            # zone reads the same moment.
            "scheduled_at": self.scheduled_at.astimezone().isoformat() if self.scheduled_at else None,
            "scheduled_natively": bool(self.scheduled_natively),
            "approved_at": self.approved_at.astimezone().isoformat() if self.approved_at else None,
            "ai_disclosure": bool(self.ai_disclosure),
            "deleted_at": self.deleted_at.astimezone().isoformat() if self.deleted_at else None,
            "post_options": _json(self.post_options, {}),
            "revision": self.revision or 0,
            "edited_at": self.edited_at.astimezone().isoformat() if self.edited_at else None,
            "edited_by": self.edited_by,
            "edited_fields": _json(self.edited_fields, []),
        }


class WordPressPage(db.Model):
    """Store pulled WordPress content for processing and improvement."""
    __tablename__ = "wordpress_pages"
    id = db.Column(db.Integer, primary_key=True)
    wordpress_site_id = db.Column(
        db.Integer,
        db.ForeignKey("wordpress_sites.id", name="fk_wp_page_site_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    wordpress_post_id = db.Column(db.Integer, nullable=False, index=True)  # Original WP post ID
    post_type = db.Column(db.String(50), nullable=False, default="post", index=True)  # post/page/custom
    title = db.Column(db.Text, nullable=False)
    content = db.Column(db.Text, nullable=True)  # Full content
    excerpt = db.Column(db.Text, nullable=True)
    slug = db.Column(db.String(500), nullable=True, index=True)
    status = db.Column(db.String(50), nullable=False, default="publish", index=True)
    date = db.Column(db.DateTime, nullable=True)
    modified = db.Column(db.DateTime, nullable=True)
    author_id = db.Column(db.Integer, nullable=True)
    author_name = db.Column(db.String(255), nullable=True)
    categories = db.Column(db.Text, nullable=True)  # JSON array
    tags = db.Column(db.Text, nullable=True)  # JSON array
    featured_image_url = db.Column(db.String(2048), nullable=True)
    featured_image_id = db.Column(db.Integer, nullable=True)
    meta_data = db.Column(db.Text, nullable=True)  # JSON: SEO metadata, custom fields
    sitemap_priority = db.Column(db.Float, nullable=True)
    sitemap_changefreq = db.Column(db.String(50), nullable=True)
    
    # SEO Metadata Fields
    seo_title = db.Column(db.Text, nullable=True)
    seo_description = db.Column(db.Text, nullable=True)
    focus_keywords = db.Column(db.Text, nullable=True)  # JSON array
    robots_meta = db.Column(db.Text, nullable=True)  # JSON array
    canonical_url = db.Column(db.String(2048), nullable=True)
    schema_markup = db.Column(db.Text, nullable=True)  # JSON array of schema objects
    seo_plugin = db.Column(db.String(50), nullable=True)  # 'seo_concept' | 'rank_math' | null

    # SEO Scores
    seo_score = db.Column(db.Integer, nullable=True)  # 0-100
    page_score = db.Column(db.Integer, nullable=True)  # 0-100
    seo_score_breakdown = db.Column(db.Text, nullable=True)  # JSON: {title: score, description: score, etc.}

    # Analytics Data (GSC + GA)
    analytics_data = db.Column(db.Text, nullable=True)  # JSON: {clicks, impressions, position, ctr, keywords, pageviews, visitors}

    # PageSpeed Scores
    pagespeed_score_mobile = db.Column(db.Integer, nullable=True)  # 0-100
    pagespeed_score_desktop = db.Column(db.Integer, nullable=True)  # 0-100
    pagespeed_data = db.Column(db.Text, nullable=True)  # JSON: Full PageSpeed API response

    # Image SEO Data
    image_seo_data = db.Column(db.Text, nullable=True)  # JSON: Array of image objects with alt/title/missing flags

    # Historical Tracking
    seo_score_history = db.Column(db.Text, nullable=True)  # JSON: [{date: str, score: int}, ...]
    analytics_synced_at = db.Column(db.DateTime, nullable=True)
    pagespeed_synced_at = db.Column(db.DateTime, nullable=True)
    
    # Pull status
    pull_status = db.Column(db.String(50), default="pending", nullable=False, index=True)  # pending/pulled/error
    pulled_at = db.Column(db.DateTime, nullable=True)
    original_content_hash = db.Column(db.String(64), nullable=True)  # SHA256 hash for change detection
    
    # Processing status
    process_status = db.Column(db.String(50), default="pending", nullable=False, index=True)  # pending/processing/completed/reviewed/approved/rejected
    improved_title = db.Column(db.Text, nullable=True)
    improved_content = db.Column(db.Text, nullable=True)
    improved_excerpt = db.Column(db.Text, nullable=True)
    improved_meta_description = db.Column(db.Text, nullable=True)
    improved_meta_title = db.Column(db.Text, nullable=True)
    improved_schema = db.Column(db.Text, nullable=True)  # JSON schema markup
    improvement_summary = db.Column(db.Text, nullable=True)  # What was changed and why
    processed_at = db.Column(db.DateTime, nullable=True)
    
    # Review status
    review_status = db.Column(db.String(50), nullable=True, index=True)  # pending/approved/rejected/edited
    reviewed_by = db.Column(db.String(255), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    review_notes = db.Column(db.Text, nullable=True)
    
    # Push status
    push_status = db.Column(db.String(50), nullable=True, index=True)  # pending/pushing/completed/error
    pushed_at = db.Column(db.DateTime, nullable=True)
    push_error = db.Column(db.Text, nullable=True)
    wordpress_response = db.Column(db.Text, nullable=True)  # JSON response from WordPress API
    
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime,
        default=lambda: datetime.now(),
        onupdate=lambda: datetime.now(),
    )
    
    # Relationships
    wordpress_site = db.relationship("WordPressSite", back_populates="pages")
    
    # Indexes for performance
    __table_args__ = (
        Index("ix_wp_page_site_post", "wordpress_site_id", "wordpress_post_id"),
        Index("ix_wp_page_process_status", "process_status", "pull_status"),
        Index("ix_wp_page_review_status", "review_status", "process_status"),
        Index("ix_wp_page_seo_score", "seo_score"),
        Index("ix_wp_page_seo_plugin", "seo_plugin"),
        Index("ix_wp_page_analytics_synced", "analytics_synced_at"),
    )
    
    def __repr__(self):
        return f"<WordPressPage {self.id}: {self.title[:50]}>"
    
    def to_dict(self):
        categories = []
        tags = []
        meta_data = {}
        
        if self.categories:
            try:
                categories = json.loads(self.categories)
            except (json.JSONDecodeError, TypeError):
                categories = []
        if self.tags:
            try:
                tags = json.loads(self.tags)
            except (json.JSONDecodeError, TypeError):
                tags = []
        if self.meta_data:
            try:
                meta_data = json.loads(self.meta_data)
            except (json.JSONDecodeError, TypeError):
                meta_data = {}
        
        # Parse SEO fields
        focus_keywords = []
        if self.focus_keywords:
            try:
                focus_keywords = json.loads(self.focus_keywords)
            except (json.JSONDecodeError, TypeError):
                pass
        
        robots_meta = []
        if self.robots_meta:
            try:
                robots_meta = json.loads(self.robots_meta)
            except (json.JSONDecodeError, TypeError):
                pass
        
        schema_markup = []
        if self.schema_markup:
            try:
                schema_markup = json.loads(self.schema_markup)
            except (json.JSONDecodeError, TypeError):
                pass
        
        analytics_data = {}
        if self.analytics_data:
            try:
                analytics_data = json.loads(self.analytics_data)
            except (json.JSONDecodeError, TypeError):
                pass
        
        pagespeed_data = {}
        if self.pagespeed_data:
            try:
                pagespeed_data = json.loads(self.pagespeed_data)
            except (json.JSONDecodeError, TypeError):
                pass
        
        image_seo_data = []
        if self.image_seo_data:
            try:
                image_seo_data = json.loads(self.image_seo_data)
            except (json.JSONDecodeError, TypeError):
                pass
        
        seo_score_history = []
        if self.seo_score_history:
            try:
                seo_score_history = json.loads(self.seo_score_history)
            except (json.JSONDecodeError, TypeError):
                pass
        
        seo_score_breakdown = {}
        if self.seo_score_breakdown:
            try:
                seo_score_breakdown = json.loads(self.seo_score_breakdown)
            except (json.JSONDecodeError, TypeError):
                pass
        
        improved_schema = {}
        if self.improved_schema:
            try:
                improved_schema = json.loads(self.improved_schema)
            except (json.JSONDecodeError, TypeError):
                improved_schema = {}
        
        wordpress_response = {}
        if self.wordpress_response:
            try:
                wordpress_response = json.loads(self.wordpress_response)
            except (json.JSONDecodeError, TypeError):
                wordpress_response = {}
        
        return {
            "id": self.id,
            "wordpress_site_id": self.wordpress_site_id,
            "wordpress_post_id": self.wordpress_post_id,
            "post_type": self.post_type,
            "title": self.title,
            "content": self.content,
            "excerpt": self.excerpt,
            "slug": self.slug,
            "status": self.status,
            "date": self.date.isoformat() if self.date else None,
            "modified": self.modified.isoformat() if self.modified else None,
            "author_id": self.author_id,
            "author_name": self.author_name,
            "categories": categories,
            "tags": tags,
            "featured_image_url": self.featured_image_url,
            "featured_image_id": self.featured_image_id,
            "meta_data": meta_data,
            "sitemap_priority": self.sitemap_priority,
            "sitemap_changefreq": self.sitemap_changefreq,
            "pull_status": self.pull_status,
            "pulled_at": self.pulled_at.isoformat() if self.pulled_at else None,
            "original_content_hash": self.original_content_hash,
            "process_status": self.process_status,
            "improved_title": self.improved_title,
            "improved_content": self.improved_content,
            "improved_excerpt": self.improved_excerpt,
            "improved_meta_description": self.improved_meta_description,
            "improved_meta_title": self.improved_meta_title,
            "improved_schema": improved_schema,
            "improvement_summary": self.improvement_summary,
            "processed_at": self.processed_at.isoformat() if self.processed_at else None,
            "review_status": self.review_status,
            "reviewed_by": self.reviewed_by,
            "reviewed_at": self.reviewed_at.isoformat() if self.reviewed_at else None,
            "review_notes": self.review_notes,
            "push_status": self.push_status,
            "pushed_at": self.pushed_at.isoformat() if self.pushed_at else None,
            "push_error": self.push_error,
            "wordpress_response": wordpress_response,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "seo": {
                "title": self.seo_title,
                "description": self.seo_description,
                "focus_keywords": focus_keywords,
                "robots_meta": robots_meta,
                "canonical_url": self.canonical_url,
                "schema_markup": schema_markup,
                "seo_plugin": self.seo_plugin,
                "seo_score": self.seo_score,
                "page_score": self.page_score,
                "seo_score_breakdown": seo_score_breakdown,
                "analytics_data": analytics_data,
                "pagespeed_score_mobile": self.pagespeed_score_mobile,
                "pagespeed_score_desktop": self.pagespeed_score_desktop,
                "pagespeed_data": pagespeed_data,
                "image_seo_data": image_seo_data,
                "seo_score_history": seo_score_history,
                "analytics_synced_at": self.analytics_synced_at.isoformat() if self.analytics_synced_at else None,
                "pagespeed_synced_at": self.pagespeed_synced_at.isoformat() if self.pagespeed_synced_at else None
            }
        }


# ---------------------------------------------------------------------------
# RAG Autoresearch Models
# ---------------------------------------------------------------------------

class ExperimentRun(db.Model):
    """Tracks individual autoresearch experiment results."""
    __tablename__ = "experiment_runs"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    run_tag = db.Column(db.String(100), nullable=True, index=True)
    phase = db.Column(db.Integer, nullable=False, default=1)
    parameter_changed = db.Column(db.String(200), nullable=False)
    old_value = db.Column(db.String(500), nullable=True)
    new_value = db.Column(db.String(500), nullable=False)
    hypothesis = db.Column(db.Text, nullable=True)
    composite_score = db.Column(db.Float, nullable=False)
    baseline_score = db.Column(db.Float, nullable=True)
    delta = db.Column(db.Float, nullable=True)
    status = db.Column(db.String(20), nullable=False, default="discard")  # keep, discard, crash
    eval_details = db.Column(db.JSON, nullable=True)
    duration_seconds = db.Column(db.Float, nullable=True)
    node_id = db.Column(db.String(36), nullable=True)  # nullable for standalone instances
    # Provenance: was the proposal LLM-generated or the random fallback, and
    # which models proposed/judged (visible LLM-vs-random ratio in reports).
    proposal_source = db.Column(db.String(20), nullable=True)  # llm, random
    proposer_model = db.Column(db.String(100), nullable=True)
    judge_model = db.Column(db.String(100), nullable=True)
    retrieval_metrics = db.Column(db.JSON, nullable=True)  # hit_rate_at_k/mrr/ndcg_at_10
    created_at = db.Column(db.DateTime, default=utcnow, index=True)

    def to_dict(self):
        return {
            "id": self.id, "run_tag": self.run_tag, "phase": self.phase,
            "parameter_changed": self.parameter_changed,
            "old_value": self.old_value, "new_value": self.new_value,
            "hypothesis": self.hypothesis,
            "composite_score": self.composite_score,
            "baseline_score": self.baseline_score, "delta": self.delta,
            "status": self.status, "eval_details": self.eval_details,
            "duration_seconds": self.duration_seconds,
            "node_id": self.node_id,
            "proposal_source": self.proposal_source,
            "proposer_model": self.proposer_model,
            "judge_model": self.judge_model,
            "retrieval_metrics": self.retrieval_metrics,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class EvalPair(db.Model):
    """Auto-generated Q&A pairs for RAG evaluation."""
    __tablename__ = "eval_pairs"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    eval_generation_id = db.Column(db.String(50), nullable=True, index=True)
    question = db.Column(db.Text, nullable=False)
    expected_answer = db.Column(db.Text, nullable=False)
    source_doc_id = db.Column(db.Integer, db.ForeignKey("documents.id"), nullable=True)
    source_chunk_hash = db.Column(db.String(64), nullable=True)  # legacy: sha256(whole doc)
    # sha256 of each ACTUAL index chunk the question was generated from —
    # comparable with hashes of retrieved chunk texts (retrieval metrics).
    source_chunk_hashes = db.Column(db.JSON, nullable=True)
    corpus_type = db.Column(db.String(20), nullable=True)  # code, knowledge, client
    quality_score = db.Column(db.Float, nullable=True)
    # Only active pairs run in evals; regeneration deactivates the previous
    # generation instead of stacking cost forever.
    is_active = db.Column(db.Boolean, default=True, index=True)
    stale_reason = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    source_document = db.relationship("Document", backref="eval_pairs", lazy=True)

    def to_dict(self):
        return {
            "id": self.id, "eval_generation_id": self.eval_generation_id,
            "question": self.question, "expected_answer": self.expected_answer,
            "source_doc_id": self.source_doc_id,
            "source_chunk_hash": self.source_chunk_hash,
            "source_chunk_hashes": self.source_chunk_hashes,
            "corpus_type": self.corpus_type,
            "quality_score": self.quality_score,
            "is_active": self.is_active,
            "stale_reason": self.stale_reason,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class ResearchConfig(db.Model):
    """Snapshot of RAG configuration with its eval score."""
    __tablename__ = "research_configs"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    params = db.Column(db.JSON, nullable=False)
    composite_score = db.Column(db.Float, nullable=True)
    is_active = db.Column(db.Boolean, default=False, index=True)
    promoted_at = db.Column(db.DateTime, nullable=True)
    source = db.Column(db.String(30), nullable=True)  # local, family_broadcast, uncle_directive
    # promoted = live-eligible; candidate = awaiting A/B confirmation (nightly
    # runs, family broadcasts); rejected/superseded = history.
    status = db.Column(db.String(20), nullable=True, default="promoted")
    created_at = db.Column(db.DateTime, default=utcnow)

    def to_dict(self):
        return {
            "id": self.id, "params": self.params,
            "composite_score": self.composite_score,
            "is_active": self.is_active,
            "promoted_at": self.promoted_at.isoformat() if self.promoted_at else None,
            "source": self.source,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class ResearchRun(db.Model):
    """One bounded autoresearch session (e.g. an overnight run)."""
    __tablename__ = "research_runs"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    run_tag = db.Column(db.String(100), nullable=False, unique=True, index=True)
    mode = db.Column(db.String(30), nullable=False, default="rag_tuning")
    # pending | running | completed | halted | failed_precondition | killed
    status = db.Column(db.String(30), nullable=False, default="pending", index=True)
    started_at = db.Column(db.DateTime, nullable=True)
    ended_at = db.Column(db.DateTime, nullable=True)
    wall_clock_budget_s = db.Column(db.Integer, nullable=True)
    experiments_planned = db.Column(db.Integer, nullable=True)
    experiments_completed = db.Column(db.Integer, nullable=True, default=0)
    baseline_score = db.Column(db.Float, nullable=True)
    best_score = db.Column(db.Float, nullable=True)
    promotions = db.Column(db.JSON, nullable=True)  # list of ResearchConfig ids
    report_md = db.Column(db.Text, nullable=True)
    halt_reason = db.Column(db.String(200), nullable=True)
    # The research program text frozen at kickoff (reproducibility).
    program_snapshot = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, index=True)

    def to_dict(self, include_report: bool = False):
        d = {
            "id": self.id, "run_tag": self.run_tag, "mode": self.mode,
            "status": self.status,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "wall_clock_budget_s": self.wall_clock_budget_s,
            "experiments_planned": self.experiments_planned,
            "experiments_completed": self.experiments_completed,
            "baseline_score": self.baseline_score,
            "best_score": self.best_score,
            "promotions": self.promotions,
            "halt_reason": self.halt_reason,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        if include_report:
            d["report_md"] = self.report_md
            d["program_snapshot"] = self.program_snapshot
        return d


# --- Demonstration / Learning Models ---

class Demonstration(db.Model):
    __tablename__ = "demonstrations"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=True, index=True)
    description = db.Column(db.Text, nullable=False)
    context_url = db.Column(db.String(1024), nullable=True)
    context_app = db.Column(db.String(255), nullable=True)
    tags = db.Column(db.JSON, nullable=True, default=list)
    autonomy_level = db.Column(
        db.String(20),
        nullable=False,
        default="guided",
        index=True,
    )
    success_count = db.Column(db.Integer, nullable=False, default=0)
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    parent_demonstration_id = db.Column(
        db.Integer,
        db.ForeignKey("demonstrations.id", name="fk_demo_parent_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    is_complete = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(), onupdate=lambda: datetime.now())

    steps = db.relationship(
        "DemoStep",
        backref="demonstration",
        lazy="dynamic",
        order_by="DemoStep.step_index",
        cascade="all, delete-orphan",
    )
    attempts = db.relationship(
        "Demonstration",
        backref=db.backref("parent", remote_side="Demonstration.id"),
        lazy="dynamic",
    )

    __table_args__ = (
        CheckConstraint(
            autonomy_level.in_(["guided", "supervised", "autonomous"]),
            name="ck_demo_autonomy_level",
        ),
    )

    def __repr__(self):
        return f"<Demonstration {self.id}: {self.name or self.description[:40]}>"

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "context_url": self.context_url,
            "context_app": self.context_app,
            "tags": self.tags or [],
            "autonomy_level": self.autonomy_level,
            "success_count": self.success_count,
            "attempt_count": self.attempt_count,
            "parent_demonstration_id": self.parent_demonstration_id,
            "is_complete": self.is_complete,
            "steps": [s.to_dict() for s in self.steps],
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class DemoStep(db.Model):
    __tablename__ = "demo_steps"

    id = db.Column(db.Integer, primary_key=True)
    demonstration_id = db.Column(
        db.Integer,
        db.ForeignKey("demonstrations.id", name="fk_demostep_demo_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step_index = db.Column(db.Integer, nullable=False)
    action_type = db.Column(db.String(20), nullable=False)
    target_description = db.Column(db.Text, nullable=False)
    element_context = db.Column(db.Text, nullable=True)
    coordinates_x = db.Column(db.Integer, nullable=True)
    coordinates_y = db.Column(db.Integer, nullable=True)
    text = db.Column(db.Text, nullable=True)
    keys = db.Column(db.String(255), nullable=True)
    intent = db.Column(db.Text, nullable=True)
    precondition = db.Column(db.Text, nullable=True)
    variability = db.Column(db.Boolean, nullable=False, default=False)
    wait_condition = db.Column(db.Text, nullable=True)
    is_mistake = db.Column(db.Boolean, nullable=False, default=False)
    screenshot_before = db.Column(db.String(1024), nullable=True)
    screenshot_after = db.Column(db.String(1024), nullable=True)

    __table_args__ = (
        CheckConstraint(
            action_type.in_(["click", "type", "hotkey", "scroll"]),
            name="ck_demostep_action_type",
        ),
        db.UniqueConstraint("demonstration_id", "step_index", name="uq_demo_step_index"),
    )

    def __repr__(self):
        return f"<DemoStep {self.demonstration_id}:{self.step_index} {self.action_type}>"

    def to_dict(self):
        return {
            "id": self.id,
            "step_index": self.step_index,
            "action_type": self.action_type,
            "target_description": self.target_description,
            "element_context": self.element_context,
            "coordinates": [self.coordinates_x, self.coordinates_y] if self.coordinates_x is not None else None,
            "text": self.text,
            "keys": self.keys,
            "intent": self.intent,
            "precondition": self.precondition,
            "variability": self.variability,
            "wait_condition": self.wait_condition,
            "is_mistake": self.is_mistake,
            "screenshot_before": self.screenshot_before,
            "screenshot_after": self.screenshot_after,
        }


# --- Helper Functions ---
def get_model_by_name(name: str) -> Model | None:
    if not db:
        return None
    return db.session.query(Model).filter_by(name=name).first()


def get_active_model_name() -> str:
    if not db or not Setting:
        return "default_model_name"
    setting = db.session.get(Setting, "active_model_name")
    return setting.value if setting else "default_model_name"


class ToolFeedback(db.Model):
    """A thumb on one reply or tool card, and what it taught.

    One row per (message_id, kind); a re-thumb updates it, an un-thumb marks
    it retracted. `provenance` is a snapshot of what produced the reply and
    `applied` the ledger of effects, so feedback_teacher can reverse them.
    `positive` is kept in sync with `verdict` for the readers that predate it
    (lesson distillation, recipe induction).
    """
    __tablename__ = "tool_feedback"
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.String(36), index=True)
    # lesson_id: set when this pearl was captured inside an active Begin/End Lesson
    # bracket — gates the per-👍 auto-distill and links the row to the lesson summary.
    lesson_id = db.Column(db.String(36), nullable=True, index=True)
    tool_name = db.Column(db.String(100), nullable=False, index=True)
    task = db.Column(db.Text, nullable=True) # The user's original task or tool parameter
    positive = db.Column(db.Boolean, nullable=False)
    steps = db.Column(db.Integer, nullable=True) # For agent tasks: number of steps taken
    time_seconds = db.Column(db.Float, nullable=True) # Execution time
    model = db.Column(db.String(100), nullable=True) # Model name used for the tool
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    # The reply this thumb names, and the turn it came from.
    message_id = db.Column(db.Integer, nullable=True, index=True)
    request_id = db.Column(db.String(64), nullable=True, index=True)
    # "response" for the reply itself, "tool:<name>@<step>.<call>" for a tool card.
    kind = db.Column(db.String(120), nullable=True, default="response")
    verdict = db.Column(db.String(8), nullable=True)  # up | down | none
    # The why: reason text and tags. Wired end to end; the input UI follows.
    why_text = db.Column(db.Text, nullable=True)
    why_tags = db.Column(db.JSON, nullable=True)
    provenance = db.Column(db.JSON, nullable=True)
    applied = db.Column(db.JSON, nullable=True)
    updated_at = db.Column(db.DateTime, nullable=True)
    retracted_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.Index(
            "ux_tool_feedback_message_kind", "message_id", "kind", unique=True,
            postgresql_where=db.text("message_id IS NOT NULL"),
            sqlite_where=db.text("message_id IS NOT NULL"),
        ),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "session_id": self.session_id,
            "lesson_id": self.lesson_id,
            "tool_name": self.tool_name,
            "task": self.task,
            "positive": self.positive,
            "steps": self.steps,
            "time_seconds": self.time_seconds,
            "model": self.model,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "message_id": self.message_id,
            "request_id": self.request_id,
            "kind": self.kind,
            "verdict": self.verdict,
            "why_text": self.why_text,
            "why_tags": self.why_tags or [],
            "provenance": self.provenance or {},
            "applied": self.applied or [],
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "retracted_at": self.retracted_at.isoformat() if self.retracted_at else None,
        }

class AgentMemory(db.Model):
    """Long-term memory for the agent to store user preferences, facts, and instructions."""
    __tablename__ = "agent_memories"
    id = db.Column(db.String(36), primary_key=True)
    content = db.Column(db.Text, nullable=False)
    source = db.Column(db.String(50), default="manual", index=True)  # manual, chat, cli, auto
    session_id = db.Column(db.String(36), nullable=True, index=True)
    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_agentmemory_project_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    user_id = db.Column(db.String(80), nullable=True, index=True)
    workspace_root = db.Column(db.String(1024), nullable=True, index=True)
    lesson_id = db.Column(db.String(36), nullable=True, index=True)
    tags = db.Column(db.Text, nullable=True)  # JSON array
    type = db.Column(db.String(50), default="note", index=True)  # note, fact, instruction, snippet
    importance = db.Column(db.Float, default=0.5, index=True)  # 0.0 to 1.0
    confidence = db.Column(db.Float, default=1.0, index=True)
    status = db.Column(db.String(32), default="active", index=True)
    access_count = db.Column(db.Integer, default=0)
    last_accessed_at = db.Column(db.DateTime, nullable=True)
    extra_data = db.Column("metadata", db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(), onupdate=lambda: datetime.now())

    # Not a column. True on the row memory_api.add_memory returns in place of
    # a copy it did not write, because the same text was already saved there.
    # Read it straight after that call: the session hands the same instance
    # to later queries, flag included.
    already_saved = False

    def to_dict(self):
        tags = []
        if self.tags:
            try:
                tags = json.loads(self.tags)
            except (json.JSONDecodeError, TypeError):
                tags = []
        try:
            from backend.services.memory_contract import source_trust_weight
            tw = source_trust_weight(self.source)
        except Exception:
            tw = {"manual": 1.0, "cli": 0.95, "chat": 0.88, "agent": 0.82}.get(
                (self.source or "").lower(), 0.7
            )
        return {
            "id": self.id,
            "content": self.content,
            "source": self.source,
            "session_id": self.session_id,
            "project_id": self.project_id,
            "user_id": self.user_id,
            "workspace_root": self.workspace_root,
            "lesson_id": self.lesson_id,
            "tags": tags,
            "type": self.type,
            "importance": self.importance,
            "confidence": self.confidence,
            "status": self.status,
            "access_count": self.access_count,
            "last_accessed_at": self.last_accessed_at.isoformat() if self.last_accessed_at else None,
            "metadata": self.extra_data or {},
            "trust_weight": tw,
            "rank_score": round(float(self.importance or 0.5) * float(self.confidence or 1.0) * tw, 4),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class AgentMemoryAudit(db.Model):
    """Append-only audit of memory mutations."""
    __tablename__ = "agent_memory_audit"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    memory_id = db.Column(db.String(36), nullable=True, index=True)
    action = db.Column(db.String(32), nullable=False, index=True)
    actor = db.Column(db.String(80), nullable=True, index=True)
    before = db.Column(db.JSON, nullable=True)
    after = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "memory_id": self.memory_id,
            "action": self.action,
            "actor": self.actor,
            "before": self.before,
            "after": self.after,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class AgentTaskRun(db.Model):
    """One screen-control task, from execute_task entry to its exit.

    The agent's episodic memory. Beliefs and lessons already persist in
    agent_memories; until this table the task itself did not: its steps lived
    in the service's process memory and were overwritten by the next task.
    Written once at task exit, on every exit path.
    """

    __tablename__ = "agent_task_runs"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    task = db.Column(db.Text, nullable=False)
    # sha256[:16] of the normalised task text: the "same task before" lookup key.
    task_key = db.Column(db.String(64), nullable=False, index=True)
    session_id = db.Column(db.String(64), nullable=True, index=True)
    brain = db.Column(db.String(128), nullable=True)
    eye = db.Column(db.String(128), nullable=True)
    unified = db.Column(db.Boolean, default=True)
    mode = db.Column(db.String(16), default="api", index=True)  # chat | lesson | api | training
    started_at = db.Column(db.DateTime, nullable=False)
    ended_at = db.Column(db.DateTime, nullable=False)
    total_seconds = db.Column(db.Float, default=0.0)
    success = db.Column(db.Boolean, default=False, index=True)
    reason = db.Column(db.String(128), nullable=True, index=True)
    # Which rule ended the loop: done | early_done | recipe | stalled | ceiling |
    # timeout | killed | superseded | max_failures | loop | budget | error | other
    stop_rule = db.Column(db.String(32), nullable=True, index=True)
    verified = db.Column(db.Boolean, default=False)
    steps_count = db.Column(db.Integer, default=0)
    click_attempts = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "task": self.task,
            "task_key": self.task_key,
            "session_id": self.session_id,
            "brain": self.brain,
            "eye": self.eye,
            "unified": bool(self.unified),
            "mode": self.mode,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "total_seconds": self.total_seconds,
            "success": bool(self.success),
            "reason": self.reason,
            "stop_rule": self.stop_rule,
            "verified": bool(self.verified),
            "steps_count": self.steps_count,
            "click_attempts": self.click_attempts,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class AgentTaskStep(db.Model):
    """One step of an AgentTaskRun: what was decided, done, and observed."""

    __tablename__ = "agent_task_steps"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    run_id = db.Column(db.String(36), nullable=False, index=True)
    iteration = db.Column(db.Integer, nullable=False)
    action_type = db.Column(db.String(32), nullable=True)
    target = db.Column(db.Text, nullable=True)
    text = db.Column(db.Text, nullable=True)
    keys = db.Column(db.JSON, nullable=True)
    coordinates = db.Column(db.JSON, nullable=True)
    failed = db.Column(db.Boolean, default=False)
    verified = db.Column(db.Boolean, default=False)
    post_action_effect = db.Column(db.String(64), nullable=True)
    reason = db.Column(db.String(128), nullable=True)
    reasoning = db.Column(db.Text, nullable=True)
    expected_effect = db.Column(db.Text, nullable=True)
    success_proof = db.Column(db.Text, nullable=True)
    scene_description = db.Column(db.Text, nullable=True)
    servo_attempt = db.Column(db.Integer, nullable=True)
    result = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "run_id": self.run_id,
            "iteration": self.iteration,
            "action_type": self.action_type,
            "target": self.target,
            "text": self.text,
            "keys": self.keys,
            "coordinates": self.coordinates,
            "failed": bool(self.failed),
            "verified": bool(self.verified),
            "post_action_effect": self.post_action_effect,
            "reason": self.reason,
            "reasoning": self.reasoning,
            "expected_effect": self.expected_effect,
            "success_proof": self.success_proof,
            "scene_description": self.scene_description,
            "servo_attempt": self.servo_attempt,
            "result": self.result,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class AgentActionProvenance(db.Model):
    """Append-only audit of tool/agent actions for trust and debugging."""

    __tablename__ = "agent_action_provenance"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id = db.Column(db.String(64), nullable=False, index=True)
    request_id = db.Column(db.String(64), nullable=True, index=True)
    iteration = db.Column(db.Integer, nullable=True)
    tool_name = db.Column(db.String(128), nullable=False)
    params_snapshot = db.Column(db.JSON, nullable=True)
    approval_scope = db.Column(db.String(32), nullable=True)
    approved = db.Column(db.Boolean, nullable=True)
    outcome_success = db.Column(db.Boolean, nullable=True)
    outcome_preview = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "session_id": self.session_id,
            "request_id": self.request_id,
            "iteration": self.iteration,
            "tool_name": self.tool_name,
            "params_snapshot": self.params_snapshot,
            "approval_scope": self.approval_scope,
            "approved": self.approved,
            "outcome_success": self.outcome_success,
            "outcome_preview": self.outcome_preview,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class RetentionAudit(db.Model):
    """Audit trail for every deletion in the system.

    Per plans/2026-04-29-data-retention.md §6. Default retention across
    the system is keep-forever; this table is what makes that policy
    enforceable and auditable for business/legal contexts. Rows are
    written whenever data is actually removed — manual delete, bulk
    delete, auto-purge — so the user (or their counsel) can answer
    "what was removed, when, by whom, under what filter."

    NOT auto-pruned. The audit log itself is load-bearing.
    """
    __tablename__ = "retention_audit"

    # BigInteger on Postgres; SQLite only autoincrements INTEGER primary keys,
    # and the in-memory test databases would otherwise insert a NULL id.
    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True, autoincrement=True)
    occurred_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now())
    actor = db.Column(db.String(32), nullable=False)  # 'user' | 'system'
    kind = db.Column(db.String(64), nullable=False)
    operation = db.Column(db.String(64), nullable=False)  # manual_delete | bulk_delete | auto_purge
    item_count = db.Column(db.Integer, nullable=False)
    bytes_freed = db.Column(db.BigInteger, nullable=True)
    parameters = db.Column(db.JSON, nullable=True)
    triggered_by = db.Column(db.String(255), nullable=True)

    __table_args__ = (
        db.Index("ix_retention_audit_occurred", "occurred_at"),
        db.Index("ix_retention_audit_kind", "kind"),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "occurred_at": self.occurred_at.isoformat() if self.occurred_at else None,
            "actor": self.actor,
            "kind": self.kind,
            "operation": self.operation,
            "item_count": self.item_count,
            "bytes_freed": self.bytes_freed,
            "parameters": self.parameters,
            "triggered_by": self.triggered_by,
        }


class JobHistory(db.Model):
    """Terminal-status snapshot of every Job that ran in the system.

    Populated when a Job reaches completed / failed / cancelled status.
    Denormalized — carries every field the Tasks/Jobs History tab needs
    so the page never JOINs back to the native source. Native rows can
    be deleted without losing history.

    Per plans/2026-04-29-data-retention.md the default retention is
    keep-forever; opt-in pruners live behind a Settings → Data Retention
    surface. NOT pruned by any default Celery beat task.
    """
    __tablename__ = "job_history"

    id = db.Column(db.String(255), primary_key=True)  # "{kind}:{native_id}"
    kind = db.Column(db.String(64), nullable=False)
    native_id = db.Column(db.String(255), nullable=False)
    label = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(32), nullable=False)  # terminal value
    progress = db.Column(db.Float, nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=False)
    duration_s = db.Column(db.Float, nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    parent_id = db.Column(db.String(255), nullable=True)
    # Named job_metadata in the column to dodge SQLAlchemy's reserved 'metadata'.
    job_metadata = db.Column(db.JSON, nullable=True)
    recorded_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now())

    __table_args__ = (
        db.Index("ix_job_history_kind_finished", "kind", "finished_at"),
        db.Index("ix_job_history_finished", "finished_at"),
        db.Index("ix_job_history_status", "status"),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "kind": self.kind,
            "native_id": self.native_id,
            "label": self.label,
            "status": self.status,
            "progress": self.progress,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "duration_s": self.duration_s,
            "error_message": self.error_message,
            "parent_id": self.parent_id,
            "metadata": self.job_metadata or {},
            "recorded_at": self.recorded_at.isoformat() if self.recorded_at else None,
        }


class VideoProjectLifecycleMixin:
    """The lifecycle spine every video-project kind shares (Production, MusicVideo, …).

    These are the columns the shared ``PipelineService`` state machine reads/writes —
    status / current_stage / settings_json / error_blob + name + timestamps + id.
    Declared ONCE here (mirrors the P0.1 behavior dedup) so the engine can treat any
    kind uniformly; ``isinstance(row, VideoProjectLifecycleMixin)`` == "this is a video
    project." DDL is byte-identical to the pre-extraction inline columns — important
    because this repo syncs schema with ``db.create_all()`` (creates, never ALTERs), so
    only the unambiguous PLAIN columns live here. Per-table bits that would differ —
    ``project_id``'s FK constraint name and the ``project`` backref — stay on each
    subclass to keep the generated DDL exactly the same.
    """
    #: Stable kind discriminator; subclasses override. Not a DB column (no ALTER).
    KIND: str = "video"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(64), nullable=False, default="draft", index=True)
    current_stage = db.Column(db.String(64), nullable=False, default="draft")
    settings_json = db.Column(db.JSON, nullable=False, default=dict)
    error_blob = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=db.func.now())
    updated_at = db.Column(db.DateTime, nullable=False, default=db.func.now(), onupdate=db.func.now())

    @property
    def kind(self) -> str:
        return self.KIND


class Production(VideoProjectLifecycleMixin, db.Model):
    """A ViMax-style production run. Owns the swarm pipeline state."""
    __tablename__ = "productions"
    KIND = "film"

    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_production_project_id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    script_text = db.Column(db.Text, nullable=False)

    project = db.relationship("Project", backref="productions")


class MusicVideo(VideoProjectLifecycleMixin, db.Model):
    """A song-driven music-video run. Owns its own swarm-style pipeline state.

    Shares the lifecycle spine (status/current_stage/error_blob/settings_json + name +
    timestamps + id) via VideoProjectLifecycleMixin, so the music_video state machine +
    tasks read 1:1 against the same PipelineService as Production — but it is a SEPARATE
    table because a music video is song+style shaped, not script/shot/subject shaped.
    """
    __tablename__ = "music_videos"
    KIND = "music_video"

    project_id = db.Column(
        db.Integer,
        db.ForeignKey("projects.id", name="fk_music_video_project_id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    # The uploaded song. FK is SET NULL on delete (don't block a Document delete);
    # song_path caches the resolved on-disk path so an in-flight render survives it.
    # Presence is required at creation time (enforced in the API), not at the column.
    song_document_id = db.Column(
        db.Integer,
        db.ForeignKey("documents.id", name="fk_music_video_song_document_id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    song_path = db.Column(db.String(512), nullable=True)
    style_prompt = db.Column(db.Text, nullable=False)
    # [{index, start_s, end_s, energy, section_label}] — the energy-aware cut plan.
    cut_plan = db.Column(db.JSON, nullable=True)
    # [{index, start, end, clip_path, status}] — the per-clip generation cursor.
    clips = db.Column(db.JSON, nullable=True)
    output_document_id = db.Column(
        db.Integer,
        db.ForeignKey("documents.id", name="fk_music_video_output_document_id", ondelete="SET NULL"),
        nullable=True,
    )

    project = db.relationship("Project", backref="music_videos")


class MusicVideoRevision(db.Model):
    """A saved version of a music video's creative state (plan, prompts, settings).

    Written on approve / reassemble / revise and on an explicit "Save version";
    restore brings the plan back and keeps any clip file whose inputs still match.
    A NEW table (create_all adds it on boot; no ALTER of music_videos).
    """
    __tablename__ = "music_video_revisions"

    id = db.Column(db.Integer, primary_key=True)
    music_video_id = db.Column(
        db.Integer,
        db.ForeignKey("music_videos.id", name="fk_mv_revision_music_video_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    label = db.Column(db.String(255), nullable=True)
    # approve | reassemble | revise | manual | restore
    reason = db.Column(db.String(32), nullable=False, default="manual")
    snapshot = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime, nullable=False, default=db.func.now())

    music_video = db.relationship(
        "MusicVideo",
        backref=db.backref("revisions", cascade="all, delete-orphan", lazy="dynamic"),
    )

    def to_dict(self, *, include_snapshot: bool = False) -> dict:
        snap = self.snapshot or {}
        out = {
            "id": self.id,
            "music_video_id": self.music_video_id,
            "label": self.label,
            "reason": self.reason,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "cut_count": len(snap.get("cut_plan") or []),
            "clips_done": sum(1 for c in (snap.get("clips") or []) if c.get("status") == "done"),
            "stage": snap.get("stage"),
        }
        if include_snapshot:
            out["snapshot"] = snap
        return out


class Subject(db.Model):
    """A trainable LoRA subject — character, environment, or prop. Reusable across productions (Cast Library)."""
    __tablename__ = "subjects"

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(32), nullable=False, index=True)  # character | environment | prop
    name = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    ref_image_paths = db.Column(db.JSON, nullable=False, default=list)
    voice_id = db.Column(db.String(128), nullable=True)  # TTS voice ID
    # Rare token the LoRA is trained on AND must appear at inference (e.g.
    # "sage_harlow"). This is what locks identity — the display name is for
    # humans, the trigger is for the model. Falls back to name if unset.
    trigger_word = db.Column(db.String(64), nullable=True)
    lora_path = db.Column(db.String(512), nullable=True)
    lora_version = db.Column(db.Integer, nullable=False, default=0)
    training_status = db.Column(db.String(32), nullable=False, default="untrained", index=True)
    # Human-readable reason the last training run failed (OOM, GPU busy, worker
    # died, …). Surfaced on the Cast card so a 'failed' status isn't a dead end
    # with no explanation. Cleared when a new run starts / succeeds.
    training_error = db.Column(db.Text, nullable=True)
    # Link to the current/last unified progress job (process_id) for this training.
    # Enables reliable cancel on delete, resume awareness, and correlation with
    # the global job queue.
    current_training_job_id = db.Column(db.String(64), nullable=True)
    # Snapshot of the exact image paths (refs + approved samples) that were
    # actually fed into the last *successful* training run. This lets the UI
    # show "images used in training to date" vs the current pool, and detect
    # whether a catch-up/amend is needed.
    last_trained_image_paths = db.Column(db.JSON, nullable=False, default=list)
    last_trained_at = db.Column(db.DateTime, nullable=True)
    # Whether this Subject is an identity-locked cast member that REQUIRES a
    # trained LoRA before a production can leave the casting stage. Characters
    # default True; props/environments default False (they are generated inline
    # from their description, no LoRA). The screenwriter sets this explicitly
    # from script markup ([[pin]] / {{name:kind}}). NULL = legacy row predating
    # this column → callers fall back to kind-based default
    # (see script_markup.default_cast_required / effective_cast_required).
    cast_required = db.Column(db.Boolean, nullable=True)
    # Frozen identity paragraph written by BibleDesigner; stored so the API can
    # re-surface it without re-running the LLM, and so SubjectSample prompts can
    # be re-composed from it without another generation pass.
    bible = db.Column(db.Text, nullable=True)
    # Optional LoRA hyperparameters (resolution, rank, steps, learning_rate).
    training_settings_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=db.func.now())
    updated_at = db.Column(db.DateTime, nullable=False, default=db.func.now(), onupdate=db.func.now())

    def to_dict(self) -> dict:
        base_id = None
        base_name = None
        train_ready = None
        try:
            from backend.services.media_model_registry import get_profile, subject_base_model_id
            base_id = subject_base_model_id(self)
            prof = get_profile(base_id) or {}
            base_name = prof.get("name")
            train_ready = bool(prof.get("train_ready"))
        except Exception:
            pass
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "description": self.description,
            "ref_image_paths": self.ref_image_paths or [],
            "voice_id": self.voice_id,
            "trigger_word": self.trigger_word,
            "lora_path": self.lora_path,
            "lora_version": self.lora_version,
            "training_status": self.training_status,
            "current_training_job_id": self.current_training_job_id,
            "last_trained_image_paths": self.last_trained_image_paths or [],
            "last_trained_at": self.last_trained_at.isoformat() if self.last_trained_at else None,
            "cast_required": self.cast_required,
            "bible": self.bible,
            "training_settings_json": self.training_settings_json or {},
            "base_model_id": base_id,
            "base_model_name": base_name,
            "train_ready": train_ready,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class SubjectLora(db.Model):
    """One LoRA a Cast member holds for one base model (trained here or imported).

    A member can hold a LoRA per base (Z-Image Turbo, FLUX.1 Dev, ...). The
    current LoRA for a base is its highest ``version``; lower versions are kept
    as history. ``Subject.lora_path`` stays the member's default LoRA and is the
    only thing read by code that predates this table. Which row a render uses is
    decided in ``backend.services.cast_lora_selection``; write rows through its
    ``record_subject_lora`` so versions and the default stay consistent.
    """
    __tablename__ = "subject_loras"

    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(
        db.Integer,
        db.ForeignKey("subjects.id", name="fk_subject_lora_subject_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    base_model_id = db.Column(db.String(64), nullable=False)
    lora_path = db.Column(db.String(512), nullable=False)
    # Per (subject, base) counter, independent of the file name's _v<n>.
    version = db.Column(db.Integer, nullable=False, default=1)
    # Token this LoRA was trained on; NULL means the member's own trigger_word.
    trigger_word = db.Column(db.String(64), nullable=True)
    source = db.Column(db.String(16), nullable=False, default="trained")  # trained | imported
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    subject = db.relationship(
        "Subject", backref=db.backref("lora_versions", cascade="all, delete-orphan")
    )

    __table_args__ = (
        UniqueConstraint(
            "subject_id", "base_model_id", "version", name="uq_subject_lora_base_version"
        ),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "subject_id": self.subject_id,
            "base_model_id": self.base_model_id,
            "lora_path": self.lora_path,
            "version": self.version,
            "trigger_word": self.trigger_word,
            "source": self.source,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SubjectSample(db.Model):
    """One reference-sheet image for a Subject — output of the Character Generator.

    The Casting Director (BibleDesigner + ShotDesigner) plans N shots; each shot
    becomes a SubjectSample row.  FLUX generates the image; the user approves the
    set before it is sent to the LoRA trainer.  Rows are idempotent on re-plan:
    generate_character_sheet is re-runnable and replaces the existing set.
    """
    __tablename__ = "subject_samples"

    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(
        db.Integer,
        db.ForeignKey("subjects.id", name="fk_subject_sample_subject_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # 0-based position within the planned shot list (preserved for ordering and
    # idempotent re-plan: if the user re-plans, rows are deleted and re-inserted).
    index = db.Column(db.Integer, nullable=False)
    # Shot variation metadata (from ShotDesigner / angle taxonomy).
    angle = db.Column(db.String(128), nullable=True)
    # Whether `angle` was read from the finished image by the vision check:
    # 'verified', 'unverified' (check could not run; the planned label stands and
    # the training gate leaves the sample out of its framing tally), or NULL for
    # rows that were never checked.
    angle_state = db.Column(db.String(16), nullable=True)
    framing = db.Column(db.String(64), nullable=True)
    expression = db.Column(db.String(128), nullable=True)
    lighting = db.Column(db.String(128), nullable=True)
    scene = db.Column(db.String(255), nullable=True)
    # The composed image prompt (trigger + bible + variation); stored so the UI
    # can display it and the regen endpoint can override it without re-running LLM.
    image_prompt = db.Column(db.Text, nullable=True)
    # Seed used at generation time; stored so a regen can reproduce or vary.
    seed = db.Column(db.Integer, nullable=True)
    # Absolute path to the generated PNG on disk; NULL until generation completes.
    image_path = db.Column(db.String(512), nullable=True)
    # Lifecycle: pending → generating → done | failed
    status = db.Column(db.String(32), nullable=False, default="pending", index=True)
    # Human approval gate: the frontend lets the user mark each sample before
    # sending the approved set to the LoRA trainer.
    approved = db.Column(db.Boolean, nullable=False, default=False)
    # After a successful real LoRA train that used this sample, it is promoted into
    # the durable Training Data set (path appended to Subject.ref_image_paths) and
    # hidden from the Generate Character sheet. Until promotion, the sample is
    # visible on BOTH tabs so the user can see the pending training pool.
    promoted_to_training = db.Column(db.Boolean, nullable=False, default=False, index=True)
    promoted_at = db.Column(db.DateTime, nullable=True)
    # True when the ShotDesigner produced no variation for this slot (placeholder
    # from the top-up loop).  Placeholder samples are generated but flagged so the
    # UI can prompt the user to regen them.
    placeholder = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=db.func.now())
    updated_at = db.Column(db.DateTime, nullable=False, default=db.func.now(), onupdate=db.func.now())

    subject = db.relationship("Subject", backref=db.backref("samples", cascade="all, delete-orphan"))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "subject_id": self.subject_id,
            "index": self.index,
            "angle": self.angle,
            "angle_state": self.angle_state,
            "framing": self.framing,
            "expression": self.expression,
            "lighting": self.lighting,
            "scene": self.scene,
            "image_prompt": self.image_prompt,
            "seed": self.seed,
            "image_path": self.image_path,
            # Web-accessible URL for the generated PNG (served by cast_library_api's
            # sample-image route). NULL until generation writes image_path — the UI
            # shows a placeholder for pending/failed samples.
            "image_url": (
                f"/api/cast-library/subjects/{self.subject_id}/samples/{self.id}/image"
                if self.image_path else None
            ),
            "status": self.status,
            "approved": self.approved,
            "promoted_to_training": bool(self.promoted_to_training),
            "promoted_at": self.promoted_at.isoformat() if self.promoted_at else None,
            "placeholder": self.placeholder,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class ProductionSubject(db.Model):
    """Subjects a Production needs — populated by the Screenwriter task.
    Distinct from ProductionShotSubject, which is a per-shot LoRA stack."""
    __tablename__ = "production_subjects"

    id = db.Column(db.Integer, primary_key=True)
    production_id = db.Column(
        db.Integer,
        db.ForeignKey("productions.id", name="fk_production_subject_production_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    subject_id = db.Column(
        db.Integer,
        db.ForeignKey("subjects.id", name="fk_production_subject_subject_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # What this production's screenwriter said about the subject, and whether
    # its script makes the subject an identity-locked cast member. Kept here
    # rather than on the Subject, which the Cast Library shares across
    # productions: one film's script must not rewrite another film's character.
    # NULL cast_required (a row not written by the screenwriter) defers to the
    # Subject's own setting.
    script_description = db.Column(db.Text, nullable=True)
    cast_required = db.Column(db.Boolean, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=db.func.now())
    __table_args__ = (db.UniqueConstraint("production_id", "subject_id", name="uq_production_subject"),)

    production = db.relationship(
        "Production",
        backref=db.backref("production_subjects", cascade="all, delete-orphan"),
    )
    subject = db.relationship("Subject")


class ProductionShot(db.Model):
    """One shot in a production. Storyboard image, then I2V clip."""
    __tablename__ = "production_shots"

    id = db.Column(db.Integer, primary_key=True)
    production_id = db.Column(
        db.Integer,
        db.ForeignKey("productions.id", name="fk_production_shot_production_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    scene_number = db.Column(db.Integer, nullable=False)
    shot_number = db.Column(db.Integer, nullable=False)
    description = db.Column(db.Text, nullable=False)
    camera_angle = db.Column(db.String(128), nullable=True)
    scene_mood = db.Column(db.String(64), nullable=True)  # Mood for music/lighting
    duration_seconds = db.Column(db.Float, nullable=False, default=3.0)
    character_name = db.Column(db.String(255), nullable=True)  # Who is speaking
    dialogue_text = db.Column(db.Text, nullable=True)
    voice_subject_id = db.Column(
        db.Integer,
        db.ForeignKey("subjects.id", name="fk_production_shot_voice_subject_id", ondelete="SET NULL"),
        nullable=True,
    )
    storyboard_image_path = db.Column(db.String(512), nullable=True)
    video_clip_path = db.Column(db.String(512), nullable=True)
    approved = db.Column(db.Boolean, nullable=False, default=False)
    # Who set `approved`: 'person' (the storyboard approval) or 'curator' (a
    # pre-tick from the vision curator, advice only). NULL when nobody has.
    approved_by = db.Column(db.String(16), nullable=True)
    # The curator's advice on the current frame: {"verdict": "approve"|"flag",
    # "reason": str, "confidence": int}. NULL until it has judged this frame.
    curator_advice = db.Column(db.JSON, nullable=True)
    # Which voice spoke this shot's line in the last render, and every way it
    # differs from the one asked for (swarm.clients.build_voice_record). NULL
    # for a shot with no voiced line or not rendered yet.
    voice_record = db.Column(db.JSON, nullable=True)
    regen_count = db.Column(db.Integer, nullable=False, default=0)

    production = db.relationship(
        "Production",
        backref=db.backref("shots", cascade="all, delete-orphan"),
    )


class ProductionShotSubject(db.Model):
    """Join — which Subjects' LoRAs stack on this shot's generation."""
    __tablename__ = "production_shot_subjects"

    id = db.Column(db.Integer, primary_key=True)
    shot_id = db.Column(
        db.Integer,
        db.ForeignKey("production_shots.id", name="fk_pss_shot_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    subject_id = db.Column(
        db.Integer,
        db.ForeignKey("subjects.id", name="fk_pss_subject_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )

    shot = db.relationship(
        "ProductionShot",
        backref=db.backref("shot_subjects", cascade="all, delete-orphan"),
    )
    # The cast member itself. Without this, `pss.subject` (used to collect a
    # shot's LoRA paths and resolve its speaking voice) blows up — a latent bug
    # that never surfaced only because no real render ever populated a cast.
    subject = db.relationship("Subject")


class SwarmMessage(db.Model):
    """One agent invocation: input, output, timing, model. Observability table — SELECT to debug."""
    __tablename__ = "swarm_messages"

    id = db.Column(db.Integer, primary_key=True)
    production_id = db.Column(
        db.Integer,
        db.ForeignKey("productions.id", name="fk_swarm_message_production_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    agent_name = db.Column(db.String(64), nullable=False, index=True)
    input_json = db.Column(db.JSON, nullable=False)
    output_json = db.Column(db.JSON, nullable=True)
    latency_ms = db.Column(db.Integer, nullable=True)
    model = db.Column(db.String(128), nullable=True)
    tokens_in = db.Column(db.Integer, nullable=True)
    tokens_out = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(32), nullable=False, default="ok")  # ok | parse_error | timeout | error
    error_text = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=db.func.now(), index=True)

    production = db.relationship(
        "Production",
        backref=db.backref("swarm_messages", cascade="all, delete-orphan"),
    )


class GoogleIndexingConfig(db.Model):
    """Per-website configuration for Google Indexing API submission.

    The auto-drip on/off toggle lives here (not on the websites table) so that
    enabling the feature requires no ALTER to an existing table — db.create_all()
    creates this new table on startup.
    """

    __tablename__ = "google_indexing_config"
    id = db.Column(db.Integer, primary_key=True)
    website_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "websites.id", name="fk_gindex_cfg_website_id", ondelete="CASCADE"
        ),
        nullable=False,
        unique=True,
        index=True,
    )
    enabled = db.Column(db.Boolean, default=False, nullable=False)  # auto-drip on/off
    daily_cap = db.Column(db.Integer, default=190, nullable=False)
    notification_type = db.Column(db.String(20), default="URL_UPDATED", nullable=False)
    last_sitemap_sync = db.Column(db.DateTime, nullable=True)
    last_run_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime, default=lambda: datetime.now(), onupdate=lambda: datetime.now()
    )

    def to_dict(self):
        return {
            "website_id": self.website_id,
            "enabled": self.enabled,
            "daily_cap": self.daily_cap,
            "notification_type": self.notification_type,
            "last_sitemap_sync": (
                self.last_sitemap_sync.isoformat() if self.last_sitemap_sync else None
            ),
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
        }


class GoogleIndexingSubmission(db.Model):
    """One row per (website, url) submitted to the Google Indexing API.

    Doubles as the work queue (rows with status='pending') and the durable
    submission log (status='success'/'failed'). The unique (website_id, url)
    constraint makes re-syncing a sitemap idempotent — only genuinely new URLs
    get queued.
    """

    __tablename__ = "google_indexing_submissions"
    id = db.Column(db.Integer, primary_key=True)
    website_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "websites.id", name="fk_gindex_sub_website_id", ondelete="CASCADE"
        ),
        nullable=False,
        index=True,
    )
    url = db.Column(db.String(2048), nullable=False, index=True)
    notification_type = db.Column(db.String(20), default="URL_UPDATED", nullable=False)
    # pending | success | failed
    status = db.Column(db.String(20), default="pending", nullable=False, index=True)
    http_status = db.Column(db.Integer, nullable=True)
    error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    submitted_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.UniqueConstraint("website_id", "url", name="uq_gindex_website_url"),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "website_id": self.website_id,
            "url": self.url,
            "notification_type": self.notification_type,
            "status": self.status,
            "http_status": self.http_status,
            "error": self.error,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "submitted_at": (
                self.submitted_at.isoformat() if self.submitted_at else None
            ),
        }


class WebsitePage(db.Model):
    """One row per page discovered+fetched from a website's sitemap.

    The source of truth for the "Pages" tab. Decoupled from the Document/folder
    model — a crawled web page is not an uploaded file. The unique (website_id,
    url) constraint makes re-crawling idempotent: only genuinely new URLs are
    inserted, already-seen ones are skipped.
    """

    __tablename__ = "website_pages"
    id = db.Column(db.Integer, primary_key=True)
    website_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "websites.id", name="fk_website_page_site_id", ondelete="CASCADE"
        ),
        nullable=False,
        index=True,
    )
    url = db.Column(db.String(2048), nullable=False, index=True)
    title = db.Column(db.Text, nullable=True)
    content = db.Column(db.Text, nullable=True)  # parsed body text
    slug = db.Column(db.String(500), nullable=True, index=True)
    meta_description = db.Column(db.Text, nullable=True)
    meta_keywords = db.Column(db.Text, nullable=True)
    featured_image = db.Column(db.String(2048), nullable=True)
    og_metadata = db.Column(db.Text, nullable=True)  # JSON: all <meta> tags
    last_modified_sitemap = db.Column(db.DateTime, nullable=True)  # <lastmod>
    # crawled | error
    status = db.Column(db.String(50), default="crawled", nullable=False, index=True)
    error_message = db.Column(db.Text, nullable=True)
    crawled_at = db.Column(db.DateTime, default=lambda: datetime.now(), index=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now())
    updated_at = db.Column(
        db.DateTime, default=lambda: datetime.now(), onupdate=lambda: datetime.now()
    )

    __table_args__ = (
        db.UniqueConstraint("website_id", "url", name="uq_website_page_url"),
    )

    def to_dict(self, include_content: bool = True):
        og_data = {}
        if self.og_metadata:
            try:
                og_data = json.loads(self.og_metadata)
            except (json.JSONDecodeError, TypeError):
                og_data = {}
        out = {
            "id": self.id,
            "website_id": self.website_id,
            "url": self.url,
            "title": self.title,
            "slug": self.slug,
            "meta_description": self.meta_description,
            "meta_keywords": self.meta_keywords,
            "featured_image": self.featured_image,
            "og_metadata": og_data,
            "last_modified_sitemap": (
                self.last_modified_sitemap.isoformat()
                if self.last_modified_sitemap
                else None
            ),
            "status": self.status,
            "error_message": self.error_message,
            "crawled_at": self.crawled_at.isoformat() if self.crawled_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_content:
            out["content"] = self.content
        return out


class ChatPlan(db.Model):
    """One revision of a plan written in plan mode, and how its run went.

    A plan waits for the person (awaiting_approval) and then runs step by
    step (executing). A revision supersedes the one before it; a run ends
    done, or paused when a step failed, was stopped or the backend restarted.
    Approving is an atomic status change, so two tabs cannot run one plan twice.
    """
    __tablename__ = "chat_plans"
    id = db.Column(db.String(32), primary_key=True)
    session_id = db.Column(
        db.String(36),
        db.ForeignKey("llm_sessions.id", name="fk_chatplan_session_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id = db.Column(db.Integer, nullable=True)
    parent_id = db.Column(db.String(32), nullable=True)
    revision = db.Column(db.Integer, nullable=False, default=1)
    # awaiting_approval | superseded | rejected | executing | paused | done
    status = db.Column(db.String(24), nullable=False, default="awaiting_approval", index=True)
    # step_failed | stopped | interrupted, while status is paused
    paused_reason = db.Column(db.String(24), nullable=True)
    objective = db.Column(db.Text, nullable=False)
    goal = db.Column(db.Text, nullable=True)
    # [{index, title, action, kind, tools, done_when, route, status, summary, error, request_id}]
    steps = db.Column(db.JSON, nullable=False, default=list)
    checks = db.Column(db.JSON, nullable=False, default=list)
    risks = db.Column(db.JSON, nullable=False, default=list)
    questions = db.Column(db.JSON, nullable=False, default=list)
    warnings = db.Column(db.JSON, nullable=False, default=list)
    markdown = db.Column(db.Text, nullable=True)
    # Saved picture URLs the objective came with, so a step can use them after
    # the approval wait.
    attachments = db.Column(db.JSON, nullable=False, default=list)
    options = db.Column(db.JSON, nullable=False, default=dict)
    # ask | allow_plan_tools
    approval_mode = db.Column(db.String(24), nullable=True)
    granted_tools = db.Column(db.JSON, nullable=False, default=list)
    model = db.Column(db.String(160), nullable=True)
    wording_sha = db.Column(db.String(16), nullable=True)
    # schema | json | repair | list | user_edit
    compose_path = db.Column(db.String(16), nullable=True)
    research = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    approved_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "parent_id": self.parent_id,
            "revision": self.revision,
            "status": self.status,
            "paused_reason": self.paused_reason,
            "objective": self.objective,
            "goal": self.goal,
            "steps": list(self.steps or []),
            "checks": list(self.checks or []),
            "risks": list(self.risks or []),
            "questions": list(self.questions or []),
            "warnings": list(self.warnings or []),
            "markdown": self.markdown,
            "approval_mode": self.approval_mode,
            "granted_tools": list(self.granted_tools or []),
            "model": self.model,
            "wording_sha": self.wording_sha,
            "compose_path": self.compose_path,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "approved_at": self.approved_at.isoformat() if self.approved_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }


class SuspendedChatState(db.Model):
    """Holds ReACT loop state when blocked on HITL approval."""
    __tablename__ = "suspended_chat_state"
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.String(50), nullable=False, unique=True, index=True)
    request_id = db.Column(db.String(50), nullable=False)
    iteration = db.Column(db.Integer, nullable=False)
    history = db.Column(db.Text, nullable=False)
    ollama_messages = db.Column(db.Text, nullable=False)
    tool_jobs = db.Column(db.Text, nullable=False)
    message = db.Column(db.Text, nullable=False)
    options = db.Column(db.Text, nullable=True)
    rag_context = db.Column(db.Text, nullable=True)
    llm_response = db.Column(db.Text, nullable=True)
    step_info = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)





class InboundScan(db.Model):
    """One inbound-guard verdict on a change that tried to land in this checkout.

    Rows with a hold or block stay "open" until a person approves or rejects them.
    ``payload`` carries what is needed to land a held change that has no other
    home (a new file, a delete, a rename); a held edit to an existing file lives
    as a PendingFix and is linked by ``pending_fix_id`` instead.
    """
    __tablename__ = "inbound_scans"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=utcnow, index=True)
    source = db.Column(db.String(40), nullable=False)
    subject = db.Column(db.String(500), nullable=False)
    mode = db.Column(db.String(10), nullable=False)
    verdict = db.Column(db.String(10), nullable=False)
    top_severity = db.Column(db.String(10))
    digest = db.Column(db.String(40), nullable=False, index=True)
    findings = db.Column(db.Text, nullable=False, default="[]")
    providers = db.Column(db.Text)
    errors = db.Column(db.Text)
    files = db.Column(db.Integer, default=0)
    added_lines = db.Column(db.Integer, default=0)
    status = db.Column(db.String(12), nullable=False, default="open", index=True)  # open, clear, approved, rejected
    payload = db.Column(db.Text)
    pending_fix_id = db.Column(db.Integer, index=True)
    decided_by = db.Column(db.String(80))
    decided_at = db.Column(db.DateTime)  # local wall time (datetime.now()); created_at is naive UTC
    decision_note = db.Column(db.Text)

    def to_dict(self, include_payload: bool = False) -> dict:
        """The row for the API; every time carries an explicit offset."""
        out = {
            "id": self.id,
            "created_at": iso_utc(self.created_at),
            "source": self.source,
            "subject": self.subject,
            "mode": self.mode,
            "verdict": self.verdict,
            "top_severity": self.top_severity,
            "digest": self.digest,
            "findings": json.loads(self.findings or "[]"),
            "providers": json.loads(self.providers or "[]"),
            "errors": json.loads(self.errors or "[]"),
            "files": self.files,
            "added_lines": self.added_lines,
            "status": self.status,
            "pending_fix_id": self.pending_fix_id,
            "decided_by": self.decided_by,
            "decided_at": iso_local(self.decided_at),
            "decision_note": self.decision_note,
            "landable": bool(self.payload),
        }
        if include_payload:
            out["payload"] = json.loads(self.payload) if self.payload else None
        return out


class InboundBaseline(db.Model):
    """The last judged state of one watched file, so the source watch reads only what changed.

    ``accepted`` holds fingerprints of findings already reviewed or present when
    the watch started; a later change raises only findings outside that set.
    ``status``: clean, held (new findings waiting in the review list) or approved.
    """
    __tablename__ = "inbound_baselines"

    id = db.Column(db.Integer, primary_key=True)
    path = db.Column(db.String(1024), nullable=False, unique=True, index=True)
    sha256 = db.Column(db.String(64), nullable=False)
    size = db.Column(db.BigInteger)
    mtime = db.Column(db.Float)
    status = db.Column(db.String(10), nullable=False, default="clean")
    attribution = db.Column(db.String(20))  # seed, git, product, out-of-band, approved
    accepted = db.Column(db.Text, nullable=False, default="[]")
    scan_id = db.Column(db.Integer)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


# Pages that show these rows are told when they change (backend/utils/live_changes.py).
from backend.utils import live_changes as _live_changes  # noqa: E402

_live_changes.watch_model(SocialOutreachLog, "outreach")
_live_changes.watch_model(PublishRecord, "publishes")
_live_changes.watch_model(InboundScan, "inbound_scans")
_live_changes.watch_model(PendingFix, "pending_fixes")
