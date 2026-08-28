import os
import uuid
import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://pipeline:pipeline_secret@localhost:5432/pipeline_db")
os.environ.setdefault("RABBITMQ_URL", "amqp://rabbit:rabbit_secret@localhost:5672/pipeline")
os.environ.setdefault("WORKER_PREFETCH", "1")
os.environ.setdefault("MAX_RETRIES", "3")
os.environ.setdefault("HEARTBEAT_INTERVAL_S", "15")
os.environ.setdefault("JOB_TIMEOUT_S", "300")
os.environ.setdefault("CIRCUIT_BREAKER_THRESHOLD", "5")
os.environ.setdefault("CIRCUIT_BREAKER_RESET_TIMEOUT_S", "60")
os.environ.setdefault("LOG_LEVEL", "ERROR")
os.environ.setdefault("OPENAI_API_KEY", "sk-placeholder")
os.environ.setdefault("ANTHROPIC_API_KEY", "placeholder")


@pytest.fixture
def db_connection():
    import psycopg2
    import psycopg2.extras

    conn = psycopg2.connect(
        os.environ["DATABASE_URL"],
        cursor_factory=psycopg2.extras.RealDictCursor,
    )
    conn.autocommit = False
    yield conn
    conn.close()


@pytest.fixture
def setup_tables(db_connection):
    with db_connection.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id UUID PRIMARY KEY,
                correlation_id UUID NOT NULL UNIQUE,
                status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                version INTEGER NOT NULL DEFAULT 0,
                payload_ref TEXT,
                payload JSONB,
                schema_version INTEGER NOT NULL DEFAULT 1,
                priority SMALLINT NOT NULL DEFAULT 5,
                max_retries SMALLINT NOT NULL DEFAULT 3,
                retry_count SMALLINT NOT NULL DEFAULT 0,
                result JSONB,
                error_message TEXT,
                worker_id VARCHAR(100),
                heartbeat_at TIMESTAMPTZ,
                locked_until TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                completed_at TIMESTAMPTZ,
                metadata JSONB DEFAULT '{}'::JSONB
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS inbox (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID NOT NULL UNIQUE,
                job_id UUID NOT NULL,
                worker_id VARCHAR(100) NOT NULL,
                processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                expires_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days')
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS job_audit_log (
                id BIGSERIAL PRIMARY KEY,
                job_id UUID NOT NULL,
                from_status VARCHAR(20),
                to_status VARCHAR(20) NOT NULL,
                actor VARCHAR(100),
                reason TEXT,
                metadata JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
    db_connection.commit()
    yield
    with db_connection.cursor() as cur:
        # Tables shouldn't be dropped because subsequent tests (full pipeline) rely on them
        cur.execute("DELETE FROM job_audit_log")
        cur.execute("DELETE FROM inbox")
        cur.execute("DELETE FROM outbox")
        cur.execute("DELETE FROM jobs")
    db_connection.commit()


@pytest.fixture
def sample_job(setup_tables, db_connection):
    job_id = str(uuid.uuid4())
    correlation_id = str(uuid.uuid4())
    with db_connection.cursor() as cur:
        cur.execute(
            """INSERT INTO jobs (id, correlation_id, status, payload, priority, max_retries, metadata)
               VALUES (%s, %s, 'QUEUED', %s, 5, 3, %s)""",
            (job_id, correlation_id, '{"type": "TEXT_SUMMARIZATION", "text": "test"}', '{}'),
        )
    db_connection.commit()
    return job_id, correlation_id


@pytest.fixture
def mock_rabbit_channel(mocker):
    channel = mocker.MagicMock()
    channel.basic_ack = mocker.MagicMock()
    channel.basic_nack = mocker.MagicMock()
    channel.basic_publish = mocker.MagicMock()
    return channel


@pytest.fixture
def mock_properties():
    import pika

    props = pika.BasicProperties(
        delivery_mode=2,
        message_id=str(uuid.uuid4()),
        correlation_id=str(uuid.uuid4()),
        content_type="application/json",
        headers={"x-retry-count": "0", "x-correlation-id": str(uuid.uuid4())},
    )
    return props


@pytest.fixture
def sample_message_body():
    return {
        "jobId": str(uuid.uuid4()),
        "correlationId": str(uuid.uuid4()),
        "type": "TEXT_SUMMARIZATION",
        "payload": {"text": "The quick brown fox jumps over the lazy dog."},
        "schemaVersion": 1,
        "priority": 5,
        "maxRetries": 3,
    }
