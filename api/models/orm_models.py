"""
ORM models for database tables.
This file contains SQLAlchemy ORM models extracted from the original docsynth_store.py.
"""
from sqlalchemy import Column, Integer, SmallInteger, String, DateTime, ForeignKey, Text, JSON, Float, Boolean, CheckConstraint, UniqueConstraint, TIMESTAMP, text, Enum, Index
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from pgvector.sqlalchemy import Vector
from datetime import datetime
from typing import List, Optional
import uuid
from sqlalchemy.dialects.postgresql import UUID, JSONB

Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True)
    email = Column(String, nullable=False, unique=True, index=True)
    # Identity is the email. This is the display name off the sign-in token
    # ("John Smith"), shown to humans and never used to look anybody up, so it
    # must not be unique: it was, and the second John Smith to sign up got a
    # 500 and no account. See migration 20260807_username_not_unique.
    username = Column(String, nullable=False)

    # argon2 hash of the account password, or NULL for an account with no
    # password set yet: a user created by invite who has not chosen one, or a
    # future SSO user who never will. Login refuses a NULL the same way it
    # refuses a wrong password, so a passwordless row is simply unusable for
    # password sign-in rather than a way in.
    password_hash = Column(String, nullable=True)

    # True for an account whose password somebody else chose: the owner created
    # from OWNER_PASSWORD in .env. Their first sign-in sends them to choose their
    # own before anything else, so the starting password does not stay in use.
    # Cleared whenever the person sets a password themselves.
    must_change_password = Column(Boolean, nullable=False, server_default=text("false"))

    # The language this person's answers and written documents come back in,
    # chosen in Settings > Language. NULL means "the same language as the
    # question". See language/answer_language.py.
    answer_language = Column(String, nullable=True)

    # Relationships
    chat_histories = relationship("ChatHistory", back_populates="user", cascade="all, delete-orphan")
    # No delete cascade, and passive_deletes so Postgres' ON DELETE SET NULL is
    # what happens. With the ORM cascade in place SQLAlchemy deleted the File
    # rows itself before the database ever saw the delete, so a document
    # uploaded into a company workspace still vanished when its uploader was
    # removed — the schema said one thing and the mapping did another.
    files = relationship("File", back_populates="user", passive_deletes=True)
    messages = relationship("Message", back_populates="user", cascade="all, delete-orphan")
    workspaces = relationship("Workspace", back_populates="user", cascade="all, delete-orphan")


class Organization(Base):
    """The tenant: the security boundary.

    Everything a company owns hangs off this. An invited colleague is a member
    of the organization rather than a separate account, so one install serves a
    whole team.
    """
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=datetime.utcnow)

    # passive_deletes lets Postgres' ON DELETE CASCADE do the work. Without it
    # SQLAlchemy tries to NULL the child foreign keys first, which fails against
    # the NOT NULL constraint on workspaces.organization_id and silently aborts
    # the whole delete.
    members = relationship(
        "OrganizationMember",
        back_populates="organization",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    workspaces = relationship(
        "Workspace",
        back_populates="organization",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class InstanceSettings(Base):
    """The install itself. Exactly one row (id = 1).

    A self-hosted install is one company, created on the first-run setup page
    (or from OWNER_EMAIL, OWNER_PASSWORD and COMPANY_NAME in .env); it becomes
    the home organization. Everyone after that
    joins it by invitation from Team; nobody signs themselves up. Syntext is
    self-hosted only: there is no hosted, many-companies version.
    """
    __tablename__ = "instance_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_instance_settings_single_row"),
    )

    id = Column(Integer, primary_key=True, default=1)
    # SET NULL so deleting the company does not take this row with it.
    home_organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True
    )
    # NULL until the owner is created. Claimed with a conditional UPDATE, so
    # worker processes starting together create the owner exactly once.
    setup_completed_at = Column(DateTime, nullable=True)
    # Generated on first start when INTERNAL_API_SECRET is not set, so a fresh
    # install needs no .env. The app and the worker read the same value.
    internal_secret = Column(String, nullable=True)
    # Guards the first-run setup page until the owner exists: printed by
    # start.sh and in the app's log, never shown to a visitor.
    setup_code = Column(String, nullable=True)
    # Entered on the setup page. MODEL_ACCESS_KEY in the environment wins.
    model_access_key = Column(String, nullable=True)
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=datetime.utcnow)


class OrganizationMember(Base):
    """Recorded membership of a user in an organization.

    This replaces guessing whether someone is a mere invitee by counting the
    workspaces they own. Membership is a fact stored here, with an explicit role.
    """
    __tablename__ = "organization_members"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_organization_member"),
        # Named as the migration created it: index=True would have generated
        # ix_organization_members_organization_id and proposed swapping them.
        Index("ix_organization_members_org_id", "organization_id"),
        # One person owns at most one company. Declared here, not only in the
        # migration, because autogenerate compares the database against these
        # models: undeclared, the next generated migration proposes dropping it,
        # and dropping it silently restores the race that gave one email two
        # companies from a single click.
        #
        # Partial on purpose. Owning one while belonging to several is the whole
        # membership model, so the rule constrains owners and says nothing about
        # anybody else.
        Index(
            "uq_one_owned_organization_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("role = 'owner'"),
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # owner: billing plus everything. admin: manage members, no billing.
    # member: use it.
    role = Column(String, nullable=False, default="staff")
    # How far that membership reaches. 'organization' sees every workspace in
    # the tenant; 'workspace' sees only the ones they were added to. Owners and
    # admins administer the tenant, so this does not narrow them.
    scope = Column(String, nullable=False, server_default=text("'workspace'"))
    joined_at = Column(DateTime, nullable=False, server_default=func.now())

    organization = relationship("Organization", back_populates="members")
    user = relationship("User")


class Workspace(Base):
    __tablename__ = "workspaces"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    # Retained as "who created it". Authorization comes from the organization,
    # not from this column.
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User", back_populates="workspaces")
    organization = relationship("Organization", back_populates="workspaces")
    files = relationship("File", back_populates="workspace", cascade="all, delete-orphan")
    members = relationship("WorkspaceMember", back_populates="workspace", cascade="all, delete-orphan")
    invites = relationship("WorkspaceInvite", back_populates="workspace", cascade="all, delete-orphan")


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member"),
        Index("ix_workspace_members_workspace_id", "workspace_id"),
        Index("ix_workspace_members_user_id", "user_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = Column(String, nullable=False, default="staff")  # "owner" | "staff"
    joined_at = Column(DateTime, default=datetime.utcnow)

    workspace = relationship("Workspace", back_populates="members")
    user = relationship("User")


class WorkspaceInvite(Base):
    __tablename__ = "workspace_invites"
    # Uniqueness on token is enforced by a named constraint plus a separate
    # non-unique index, which is what the migration built. Declaring
    # unique=True, index=True on the column instead collapses both into one
    # unique index, so autogenerate proposed dropping the constraint and
    # rebuilding the index.
    __table_args__ = (
        UniqueConstraint("token", name="workspace_invites_token_key"),
        Index("ix_workspace_invites_token", "token"),
        Index("ix_workspace_invites_workspace_id", "workspace_id"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    # NULL for an organization-wide invite, which names no single workspace.
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True)
    email = Column(String, nullable=False)
    token = Column(String, nullable=False)
    # "expired" is set by time or by re-inviting the same address. "revoked" is
    # somebody withdrawing the offer on purpose. Both are dead to
    # get_invite_by_token, which admits nothing but "pending"; they read
    # differently to a person looking at why an invite went nowhere.
    status = Column(String, nullable=False, default="pending")  # "pending" | "accepted" | "expired" | "revoked"
    # What they will be once they accept, decided by whoever invited them.
    # Every invite used to produce an organization-wide staff member, so the
    # owner had to correct the role and reach afterwards, on another screen,
    # once the person was already in.
    role = Column(String, nullable=False, default="staff")  # "staff" | "admin"
    scope = Column(String, nullable=False, default="organization")  # "organization" | "workspace"
    # The workspaces a 'workspace'-scoped invite grants. A list, because access
    # is a set: three of five workspaces is a normal thing to want, and the
    # single workspace_id above cannot say it.
    workspace_ids = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)

    workspace = relationship("Workspace", back_populates="invites")

class File(Base):
    __tablename__ = "files"
    
    id = Column(Integer, primary_key=True, autoincrement=True, unique=True)
    file_name = Column(String)
    file_url = Column(String)
    created_at = Column(DateTime, default=func.now())
    # Who uploaded it, cleared when that account goes. A document belongs to
    # the workspace, not to the person who happened to add it: cascading here
    # meant offboarding somebody destroyed the company's own documents.
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    file_type = Column(String, nullable=True)  # 'pdf', 'youtube', etc.
    # Using direct PostgreSQL enum type with string literal
    processing_status = Column(
        String,  # Using String instead of Enum type to avoid case sensitivity issues
        default="uploaded",
        nullable=False,
        index=True
    )
    file_size_bytes = Column(Integer, nullable=True)  # Size of the original source file in bytes
    # ISO 639-1 code of the language the document is written in, detected from
    # its text at ingest (language/languages.detect_language). NULL: not detected
    # yet, or too little prose to tell.
    language = Column(String(8), nullable=True)

    # The document that replaced this one. Set on the OLD file, pointing
    # forward. Retrieval has already joined `files` for every candidate chunk,
    # so forward-pointing makes "is this still current?" a column test folded
    # into the existing WHERE; backward-pointing would be a NOT EXISTS subquery
    # per candidate on the hot path for the same answer.
    #
    # SET NULL rather than CASCADE: deleting the replacement should bring the
    # older document back into answers, not leave it hidden with nothing
    # pointing at it.
    superseded_by_id = Column(
        Integer,
        ForeignKey("files.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Relationships
    chunks = relationship("Chunk", back_populates="file", cascade="all, delete-orphan")
    segments = relationship("Segment", back_populates="file", cascade="all, delete-orphan")
    user = relationship("User", back_populates="files")
    workspace = relationship("Workspace", back_populates="files")

class Segment(Base):
    __tablename__ = "segments"
    
    id = Column(Integer, primary_key=True, autoincrement=True, unique=True)
    page_number = Column(Integer)  # This represents the page number within the file
    # The page as extracted. This is what a citation opens, so it is the whole
    # page and not the chunks rejoined, which would repeat their overlap.
    #
    # A segment holds no context sentence and no tsvector of its own any more.
    # Both moved to the chunk, which is the unit all three arms of hybrid_search
    # actually rank. See migration 20260815_drop_unread.
    content = Column(String)
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"))
    meta_data = Column(JSON, nullable=True) 
    
    # Relationship to file
    file = relationship("File", back_populates="segments")
    
    # Relationship to chunks
    chunks = relationship("Chunk", back_populates="segment", cascade="all, delete-orphan")
    
    def __repr__(self):
        return f"<Segment(id={self.id}, file_id={self.file_id}, page_number={self.page_number}, content={self.content[:50]}...)>"

class Chunk(Base):
    __tablename__ = "chunks"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"))
    segment_id = Column(Integer, ForeignKey("segments.id", ondelete="CASCADE"))  # Link to the segment
    
    # Vector embedding for each chunk
    embedding = Column(Vector(1024), nullable=True)  # Example size (e.g., 1536 for OpenAI embeddings)

    # The retrieval unit's own text. A chunk is a slice of a page; the page's
    # full text stays on the segment, because a citation names a page and a page
    # is what a reader opens.
    content = Column(Text, nullable=True)

    # sha256 of the text that was embedded, which is `content`. Lets the same
    # text be embedded once and reused, so a re-uploaded document is not billed
    # twice. See migration 20260811_chunk_content_hash.
    #
    # That migration describes the hash as covering a context sentence in front
    # of the passage. It no longer does: the contextualiser was measured and
    # removed on 2026-08-15, so the hash is over the chunk's text alone.
    #
    # Declared without index=True: the migration creates idx_chunks_content_hash
    # under that name, and declaring one here too makes autogenerate propose
    # dropping the live index and adding an identical one called ix_*.
    content_hash = Column(String(64), nullable=True)
    # Which model produced `embedding`. NULL means the vector predates this
    # column, which means Voyage, which means stale: a vector only means
    # anything beside other vectors from the same model, and mixing them errors
    # nowhere. Written down so staleness is a column comparison rather than an
    # inference call per workspace that somebody has to remember to make.
    embedding_model = Column(String, nullable=True, index=True)

    # Relationship to file
    file = relationship("File", back_populates="chunks")
    
    # Relationship to segment
    segment = relationship("Segment", back_populates="chunks")
    
    def __repr__(self):
        return f"<Chunk(id={self.id}, file_id={self.file_id}, segment_id={self.segment_id}, embedding={self.embedding[:50]}...)>"

class ChatHistory(Base):
    __tablename__ = "chat_histories"
    # Declared here as well as in the migration, or autogenerate sees an index
    # the model does not know about and proposes dropping it.
    __table_args__ = (
        Index("ix_chat_histories_user_workspace", "user_id", "workspace_id"),
    )

    id = Column(Integer, primary_key=True)
    title = Column(String, default="Untitled")
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    # A conversation belongs to the workspace whose documents it was answered
    # from. Without this, switching workspace changed the documents but not the
    # thread list, and continuing an old thread silently answered from a
    # different set of files.
    # No index=True: the composite ix_chat_histories_user_workspace created by
    # the migration already serves the (user_id, workspace_id) filter this is
    # read by, and declaring one here just makes the model disagree with the
    # schema.
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)

    # Relationships
    user = relationship("User", back_populates="chat_histories")
    messages = relationship("Message", back_populates="chat_history", cascade="all, delete-orphan")

class Message(Base):
    __tablename__ = "messages"
    
    id = Column(Integer, primary_key=True)
    content = Column(Text)
    sender = Column(String)
    timestamp = Column(DateTime, default=datetime.utcnow)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"))
    chat_history_id = Column(Integer, ForeignKey("chat_histories.id", ondelete="CASCADE"))
    
    # Relationships
    user = relationship("User", back_populates="messages")
    chat_history = relationship("ChatHistory", back_populates="messages")
    feedback = relationship(
        "MessageFeedback", back_populates="message", cascade="all, delete-orphan"
    )


class GeneratedDocument(Base):
    """A draft SyntextAI wrote, which cannot answer questions until approved.

    Deliberately NOT a `files` row with a flag. If a generated draft could be
    retrieved, the model's own output becomes its own source of truth: it writes
    a plausible SOP with one wrong figure, that gets ingested, and afterwards it
    cites itself with a page reference indistinguishable from a real one. A
    boolean is something a future query forgets to check. Retrieval joins
    `files`; it does not join this table and cannot, so a draft is unretrievable
    by construction.

    Approving one does not move a row. It writes the bytes to storage and
    creates an ordinary `files` row queued for ingestion, the same path an
    upload takes.
    """
    __tablename__ = "generated_documents"

    id = Column(Integer, primary_key=True)
    workspace_id = Column(
        Integer, ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # A draft belongs to the workspace, not to whoever asked for it. Cascading
    # here would mean offboarding somebody destroyed the company's drafts.
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    title = Column(String, nullable=False)
    # Kept so a draft can be regenerated, and so the customer can see what
    # produced it.
    prompt = Column(Text, nullable=False)
    content = Column(Text, nullable=False)
    # The pages this drew on: file name, page number, file id.
    sources = Column(JSONB, nullable=True)
    # 'draft' or 'ingested'. Drives what the UI offers. Retrieval never reads
    # it, because retrieval cannot see this table.
    status = Column(String, nullable=False, default="draft")
    ingested_file_id = Column(
        Integer, ForeignKey("files.id", ondelete="SET NULL"), nullable=True
    )
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class MessageFeedback(Base):
    """What a customer thought of one answer.

    Separate from messages because messages is read in full on every
    conversation load, and this carries a reason and a comment that have no
    business widening that read. See migration 20260808_message_feedback.
    """
    __tablename__ = "message_feedback"
    __table_args__ = (
        CheckConstraint("rating IN (-1, 1)", name="ck_message_feedback_rating"),
        # One rating per person per message: pressing the other thumb replaces
        # rather than accumulating, and a double click cannot leave two rows
        # that disagree.
        UniqueConstraint("message_id", "user_id", name="uq_message_feedback_message_user"),
        Index("idx_message_feedback_rating_created", "rating", "created_at"),
        Index("idx_message_feedback_user_id", "user_id"),
    )

    id = Column(Integer, primary_key=True)
    message_id = Column(
        Integer, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    rating = Column(SmallInteger, nullable=False)
    reason = Column(String(32), nullable=True)
    comment = Column(Text, nullable=True)
    # No agent_run_id here on purpose. The run that produced the rated answer is
    # reachable through agent_runs.message_id, so holding a copy would duplicate
    # a fact rather than add one, and two copies are what drift.
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    message = relationship("Message", back_populates="feedback")


class AgentRun(Base):
    __tablename__ = "agent_runs"
    # Named to match what the migration actually created. Declaring these as
    # index=True on the columns instead produced ix_agent_runs_* in the model
    # against idx_agent_runs_* in the database, so autogenerate proposed
    # dropping four live indexes and recreating identical ones under new names.
    #
    # idx_agent_runs_queue is the one that matters: the worker's poll filters
    # and orders on exactly these four columns and runs continuously, so losing
    # it turns every poll into a sequential scan. It was invisible to the model
    # entirely, which meant autogenerate wanted it gone with no replacement.
    __table_args__ = (
        Index("idx_agent_runs_queue", "status", "priority", "run_after", "created_at"),
        Index("idx_agent_runs_user_id", "user_id"),
        Index("idx_agent_runs_file_id", "file_id"),
        Index("idx_agent_runs_chat_history_id", "chat_history_id"),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        nullable=False,
        server_default=text("gen_random_uuid()"),
    )

    run_type = Column(String, nullable=False)
    agent_name = Column(String, nullable=False)
    agent_version = Column(String, nullable=True)

    status = Column(String, nullable=False, default="queued")
    priority = Column(Integer, nullable=False, default=100)

    payload = Column(JSONB, nullable=False)
    result = Column(JSONB, nullable=True)

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True)
    file_id = Column(Integer, ForeignKey("files.id", ondelete="CASCADE"), nullable=True)
    chat_history_id = Column(Integer, ForeignKey("chat_histories.id", ondelete="CASCADE"), nullable=True)
    # The answer this run produced, so a rating on that message can be read
    # next to what was retrieved. Nullable and never backfilled: runs from
    # before 20260808_message_feedback have no message to point at.
    message_id = Column(Integer, ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)

    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=3)
    last_error = Column(Text, nullable=True)

    locked_by = Column(String, nullable=True)
    locked_at = Column(DateTime(timezone=True), nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    run_after = Column(DateTime(timezone=True), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    def to_dict(self):
        return {
            "id": str(self.id),
            "run_type": self.run_type,
            "agent_name": self.agent_name,
            "agent_version": self.agent_version,
            "status": self.status,
            "priority": self.priority,
            "payload": self.payload,
            "result": self.result,
            "user_id": self.user_id,
            "workspace_id": self.workspace_id,
            "file_id": self.file_id,
            "chat_history_id": self.chat_history_id,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "last_error": self.last_error,
            "locked_by": self.locked_by,
            "locked_at": self.locked_at,
            "lease_expires_at": self.lease_expires_at,
            "run_after": self.run_after,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class OrganizationEvent(Base):
    """What happened to a team, as opposed to what it looks like now.

    organization_members and workspace_invites hold current state only. A
    removal left no trace at all, and an invite's history was its status column
    being overwritten in place, so "who removed this person, and when" had no
    answer anywhere.

    Written in the same transaction as the act it records. An event that can be
    committed without the change, or the change without the event, is worse than
    no event: invites marked accepted while creating no membership is exactly
    that failure and it stranded two of the first four people invited.
    """

    __tablename__ = "organization_events"
    __table_args__ = (
        # The only query this serves: one organization, newest first.
        Index("ix_organization_events_org_created", "organization_id", text("created_at DESC")),
    )

    id = Column(Integer, primary_key=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    # SET NULL, not CASCADE. The event stays true after the person who did it is
    # gone, and deleting an account must not quietly delete the record of what
    # that account did.
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    subject_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # Always recorded, even when subject_user_id is set: an invite names an
    # address before any account exists, and the address is what a reader
    # recognises a year later.
    subject_email = Column(String, nullable=True)
    event_type = Column(String, nullable=False)
    detail = Column(JSONB, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class WorkspaceApiKey(Base):
    """A credential a program can hold, when the only one we had needs a browser.

    A Firebase ID token exists because a person signed in and dies about an hour
    later, so nothing without a human at a keyboard can hold one. This is the
    second kind of credential: issued to an integration, alive until revoked.

    What it deliberately does not carry is permission. There is no role column
    and no frozen workspace list. It names its creator and one workspace, and
    authorization looks up what that person may do *now*, on every request, then
    narrows the result to this workspace. So a key made by an admin who is
    removed from the workspace tomorrow stops working tomorrow, with nothing to
    revoke and nobody to remember. Copying the role onto the row instead would
    have made the credential outlive the access it was cut from.

    scopes holds the vocabulary an OAuth grant will use later. One list of
    names, not two to reconcile once MCP arrives.
    """

    __tablename__ = "workspace_api_keys"
    __table_args__ = (
        # Authentication reads exactly one row by prefix on every request.
        # Unique because the prefix is what identifies the row, and a duplicate
        # would make that lookup ambiguous at the moment it must not be.
        Index("ix_workspace_api_keys_prefix", "prefix", unique=True),
        Index("ix_workspace_api_keys_workspace_id", "workspace_id"),
    )

    id = Column(Integer, primary_key=True)
    # A ceiling, not a grant: it narrows what the creator can already see and
    # never widens it.
    workspace_id = Column(
        Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    # CASCADE, unlike OrganizationEvent.actor_user_id. An event is a record of
    # the past and stays true once the person is gone; this is live authority
    # borrowed from an account, so it must not outlive it.
    created_by_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # What a person calls it in Settings: "Claude desktop", "reporting script".
    # The only way to tell two rows apart when choosing which to revoke, since
    # the secret itself is shown once and never again.
    name = Column(String, nullable=False)
    # The non-secret half, stored in the clear so a lookup is one indexed row
    # rather than a scan hashing every row, and so Settings has something to
    # display beside the revoke button.
    prefix = Column(String, nullable=False)
    # SHA-256 of the whole token. A fast hash on purpose: this is 256 bits of
    # randomness, not a password, so there is no dictionary to slow down, and
    # this runs on every request.
    token_hash = Column(String, nullable=False)
    scopes = Column(JSONB, nullable=False, server_default=text("'[\"knowledge:read\"]'::jsonb"))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    # Read in Settings. The column that makes an owner willing to revoke: nobody
    # deletes a credential when they cannot tell whether anything still uses it.
    last_used_at = Column(DateTime, nullable=True)
    # Withdrawn on purpose, as distinct from expires_at running out. Both
    # refuse; they read differently to somebody asking why an integration
    # stopped working.
    revoked_at = Column(DateTime, nullable=True)
    # NULL means no expiry, and that is the default. Forced rotation nobody
    # asked for mostly produces integrations that break silently on a Tuesday.
    expires_at = Column(DateTime, nullable=True)

    workspace = relationship("Workspace")
    created_by = relationship("User")


class OAuthClient(Base):
    """An application that may ask for access. Not a credential in itself.

    Written by the client through dynamic registration, because that is how MCP
    clients arrive: nobody pre-registers Claude with every server it might one
    day connect to. Registering grants nothing at all until a person approves a
    specific workspace on the consent screen.

    client_name is chosen by the client and verified by nobody, which is why the
    consent screen shows the redirect host beside it. "Claude" is a claim; the
    host a code would be sent to is a fact.
    """

    __tablename__ = "oauth_clients"
    __table_args__ = (Index("ix_oauth_clients_client_id", "client_id", unique=True),)

    id = Column(Integer, primary_key=True)
    client_id = Column(String, nullable=False)
    # NULL for a public client, which a desktop app is: it cannot keep a secret
    # on somebody's laptop, so PKCE does that job instead.
    client_secret_hash = Column(String, nullable=True)
    client_name = Column(String, nullable=False)
    redirect_uris = Column(JSONB, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class OAuthAuthorizationCode(Base):
    """A few seconds between the consent screen and a token. Used once.

    The PKCE challenge is stored; the verifier never is. That is the whole point
    of PKCE: a code intercepted on its way back through a redirect is useless
    without a verifier that never left the client that started the flow.
    """

    __tablename__ = "oauth_authorization_codes"
    __table_args__ = (Index("ix_oauth_codes_hash", "code_hash", unique=True),)

    id = Column(Integer, primary_key=True)
    code_hash = Column(String, nullable=False)
    client_id = Column(String, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    workspace_id = Column(
        Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    scopes = Column(JSONB, nullable=False)
    code_challenge = Column(String, nullable=False)
    code_challenge_method = Column(String(16), nullable=False)
    # The token request has to present the same one. A code redeemed against a
    # different redirect_uri is a redirect that was tampered with.
    redirect_uri = Column(String, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    # A code presented twice is not merely refused. It means somebody else may
    # have held it, so the tokens it already produced are withdrawn too.
    consumed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class OAuthToken(Base):
    """A granted connection: one app, one person, one workspace.

    Deliberately the same shape as WorkspaceApiKey. It carries a user, a
    workspace and scopes, and nothing about permission, so the live lookup in
    core/auth decides what the holder may do exactly as it does for a key. Two
    kinds of credential, one authorization path.

    This is the row somebody revokes in Settings, which is why the refresh token
    has no expiry of its own: the grant is the thing that ends, not the string.
    """

    __tablename__ = "oauth_tokens"
    __table_args__ = (
        Index("ix_oauth_tokens_access_prefix", "access_prefix", unique=True),
        Index("ix_oauth_tokens_refresh_prefix", "refresh_prefix"),
        Index("ix_oauth_tokens_workspace_id", "workspace_id"),
    )

    id = Column(Integer, primary_key=True)
    client_id = Column(String, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    workspace_id = Column(
        Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    scopes = Column(JSONB, nullable=False)
    access_prefix = Column(String, nullable=False)
    access_hash = Column(String, nullable=False)
    access_expires_at = Column(DateTime, nullable=False)
    refresh_prefix = Column(String, nullable=True)
    refresh_hash = Column(String, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    workspace = relationship("Workspace")
    user = relationship("User")


class UserSession(Base):
    """A signed-in browser session.

    The session token itself is never stored. It is 256 bits of randomness held
    only in the user's httpOnly cookie; what lives here is its SHA-256 hash, so a
    leaked database row cannot be turned back into a working session. Resolving a
    request hashes the cookie and looks for the row, exactly as an API key is
    resolved.

    A row is deleted on logout and ignored once expires_at has passed. Rows are
    keyed to the user with ON DELETE CASCADE, so deleting an account takes its
    sessions with it.
    """

    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("ix_user_sessions_token_hash", "token_hash", unique=True),
        Index("ix_user_sessions_user_id", "user_id"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    expires_at = Column(DateTime, nullable=False)
    last_used_at = Column(DateTime, nullable=True)

    user = relationship("User")


class PasswordResetToken(Base):
    """A one-time, expiring token that lets someone set a new password.

    Stored as a hash, like a session, so the row cannot be used to forge a reset
    link. used_at is stamped the first time it is spent and checked on every
    use, so a link works exactly once. A request for a non-existent email makes
    no row and still returns the same response, so this table can never be used
    to tell which emails are registered.
    """

    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        Index("ix_password_reset_tokens_token_hash", "token_hash", unique=True),
        Index("ix_password_reset_tokens_user_id", "user_id"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)

    user = relationship("User")
