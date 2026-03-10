-- Atlas PostgreSQL initialization script
-- Creates the schema for audit logs and pipeline state.

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- ── Audit Logs ──────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS audit_logs (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL,
    user_id         VARCHAR(128) NOT NULL,
    action          VARCHAR(32) NOT NULL,
    query           TEXT,
    question_type   VARCHAR(32),
    confidence      VARCHAR(16),
    model_used      VARCHAR(64),
    tokens_used     INTEGER,
    latency_ms      REAL,
    sources_accessed INTEGER,
    source_ids      TEXT[],
    metadata        JSONB DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_audit_tenant_time ON audit_logs (tenant_id, created_at DESC);
CREATE INDEX idx_audit_user ON audit_logs (user_id, created_at DESC);

-- ── Ingestion State ─────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS ingestion_state (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL,
    source_type     VARCHAR(32) NOT NULL,
    source_id       VARCHAR(256) NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'pending',
    last_synced_at  TIMESTAMPTZ,
    last_error      TEXT,
    cursor          TEXT,
    metadata        JSONB DEFAULT '{}',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, source_type, source_id)
);

CREATE INDEX idx_ingestion_tenant ON ingestion_state (tenant_id, source_type);
CREATE INDEX idx_ingestion_status ON ingestion_state (status);

-- ── Users ───────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS users (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       VARCHAR(64) NOT NULL,
    user_id         VARCHAR(128) NOT NULL,
    email           VARCHAR(256),
    name            VARCHAR(256),
    github_username VARCHAR(128),
    slack_user_id   VARCHAR(64),
    jira_account_id VARCHAR(128),
    roles           TEXT[] DEFAULT '{}',
    is_active       BOOLEAN DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, user_id)
);

-- ── Tenants ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS tenants (
    id              VARCHAR(64) PRIMARY KEY,
    name            VARCHAR(256) NOT NULL,
    config          JSONB DEFAULT '{}',
    is_active       BOOLEAN DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Seed default tenant
INSERT INTO tenants (id, name) VALUES ('default', 'Default Tenant')
ON CONFLICT (id) DO NOTHING;
