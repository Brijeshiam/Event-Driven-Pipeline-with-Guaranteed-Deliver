-- ============================================================
-- Event-Driven Pipeline - PostgreSQL Schema
-- ============================================================

-- Enable UUID generation
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "pg_stat_statements";

-- ============================================================
-- JOBS TABLE (State Machine)
-- ============================================================
CREATE TABLE IF NOT EXISTS jobs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    correlation_id  UUID NOT NULL UNIQUE,
    status          VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING','QUEUED','PROCESSING','COMPLETED','FAILED','DEAD')),
    version         INTEGER NOT NULL DEFAULT 0,          -- Optimistic locking (CAS)
    payload_ref     TEXT,                                -- S3/MinIO key for large payloads
    payload         JSONB,                               -- Inline payload for small jobs
    schema_version  INTEGER NOT NULL DEFAULT 1,
    priority        SMALLINT NOT NULL DEFAULT 5 CHECK (priority BETWEEN 1 AND 10),
    max_retries     SMALLINT NOT NULL DEFAULT 3,
    retry_count     SMALLINT NOT NULL DEFAULT 0,
    result          JSONB,
    error_message   TEXT,
    worker_id       VARCHAR(100),                        -- Which worker picked it up
    heartbeat_at    TIMESTAMPTZ,                         -- Last heartbeat from worker
    locked_until    TIMESTAMPTZ,                         -- Lease expiry
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at    TIMESTAMPTZ,
    metadata        JSONB DEFAULT '{}'::JSONB
);

CREATE INDEX idx_jobs_status ON jobs(status);
CREATE INDEX idx_jobs_correlation_id ON jobs(correlation_id);
CREATE INDEX idx_jobs_created_at ON jobs(created_at DESC);
CREATE INDEX idx_jobs_heartbeat ON jobs(heartbeat_at) WHERE status = 'PROCESSING';
CREATE INDEX idx_jobs_worker ON jobs(worker_id) WHERE status = 'PROCESSING';

-- Auto-update updated_at
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER jobs_updated_at
    BEFORE UPDATE ON jobs
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- ============================================================
-- OUTBOX TABLE (Reliable Publishing - Transactional Outbox Pattern)
-- ============================================================
CREATE TABLE IF NOT EXISTS outbox (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id          UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    correlation_id  UUID NOT NULL,
    exchange        VARCHAR(100) NOT NULL DEFAULT 'jobs.exchange',
    routing_key     VARCHAR(100) NOT NULL DEFAULT 'job.created',
    payload         JSONB NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING','PROCESSING','PUBLISHED','FAILED')),
    attempts        SMALLINT NOT NULL DEFAULT 0,
    locked_by       VARCHAR(100),                        -- publisher instance ID (advisory lock)
    locked_until    TIMESTAMPTZ,
    published_at    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_outbox_status ON outbox(status, created_at ASC) WHERE status = 'PENDING';
CREATE INDEX idx_outbox_job_id ON outbox(job_id);

CREATE TRIGGER outbox_updated_at
    BEFORE UPDATE ON outbox
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- ============================================================
-- INBOX TABLE (Deduplication - Inbox Pattern)
-- ============================================================
CREATE TABLE IF NOT EXISTS inbox (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id      UUID NOT NULL UNIQUE,               -- RabbitMQ message ID / Job ID
    job_id          UUID NOT NULL,
    worker_id       VARCHAR(100) NOT NULL,
    processed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at      TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days')
);

CREATE INDEX idx_inbox_message_id ON inbox(message_id);
CREATE INDEX idx_inbox_expires_at ON inbox(expires_at);

-- Cleanup expired inbox entries (run periodically)
CREATE OR REPLACE FUNCTION cleanup_inbox()
RETURNS void AS $$
BEGIN
    DELETE FROM inbox WHERE expires_at < NOW();
END;
$$ LANGUAGE plpgsql;

-- ============================================================
-- AUDIT LOG TABLE
-- ============================================================
CREATE TABLE IF NOT EXISTS job_audit_log (
    id              BIGSERIAL PRIMARY KEY,
    job_id          UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    from_status     VARCHAR(20),
    to_status       VARCHAR(20) NOT NULL,
    actor           VARCHAR(100),                        -- service name / worker ID
    reason          TEXT,
    metadata        JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_audit_job_id ON job_audit_log(job_id, created_at DESC);

-- Auto-audit job state changes
CREATE OR REPLACE FUNCTION audit_job_status_change()
RETURNS TRIGGER AS $$
BEGIN
    IF OLD.status IS DISTINCT FROM NEW.status THEN
        INSERT INTO job_audit_log (job_id, from_status, to_status, actor)
        VALUES (NEW.id, OLD.status, NEW.status, NEW.worker_id);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER jobs_audit_trigger
    AFTER UPDATE ON jobs
    FOR EACH ROW EXECUTE FUNCTION audit_job_status_change();

-- ============================================================
-- VIEWS
-- ============================================================

-- Job queue depth by status (for Prometheus scraping)
CREATE VIEW v_job_queue_depth AS
SELECT
    status,
    COUNT(*) AS count,
    AVG(EXTRACT(EPOCH FROM (NOW() - created_at))) AS avg_wait_seconds
FROM jobs
GROUP BY status;

-- Pending outbox messages older than 30 seconds (alert trigger)
CREATE VIEW v_outbox_stuck AS
SELECT id, job_id, created_at, attempts
FROM outbox
WHERE status = 'PENDING'
  AND created_at < NOW() - INTERVAL '30 seconds';

-- Stale workers (heartbeat > 60s old)
CREATE VIEW v_stale_workers AS
SELECT id, worker_id, heartbeat_at, status
FROM jobs
WHERE status = 'PROCESSING'
  AND heartbeat_at < NOW() - INTERVAL '60 seconds';

-- ============================================================
-- SEED: Initial admin config
-- ============================================================
INSERT INTO jobs (id, correlation_id, status, payload, metadata)
VALUES (
    '00000000-0000-0000-0000-000000000001',
    '00000000-0000-0000-0000-000000000002',
    'COMPLETED',
    '{"type": "system_init", "description": "Schema initialization marker"}'::JSONB,
    '{"system": true}'::JSONB
) ON CONFLICT DO NOTHING;
