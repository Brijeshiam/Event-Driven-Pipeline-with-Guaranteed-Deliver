"""
PostgreSQL stress tests for the event-driven pipeline schema.

Tests:
  - Concurrent job inserts and outbox writes (transactional outbox)
  - Advisory lock contention (leader election)
  - CAS optimistic locking (version column)
  - Inbox deduplication (unique constraint)
  - Trigger-based audit log
  - View performance (v_job_queue_depth, v_outbox_stuck, v_stale_workers)
  - Stale worker heartbeat detection
"""

import os
import time
import uuid
import threading
from concurrent.futures import ThreadPoolExecutor

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://pipeline:pipeline_secret@localhost:5432/pipeline_db",
)

PASS = 0
FAIL = 0
SKIP = 0


def log(msg, status="INFO"):
    print(f"  [{status}] {msg}")


def get_conn():
    import psycopg2
    import psycopg2.extras

    return psycopg2.connect(
        DATABASE_URL,
        cursor_factory=psycopg2.extras.RealDictCursor,
    )


def setup_schema():
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id UUID PRIMARY KEY, correlation_id UUID NOT NULL UNIQUE,
                status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                version INTEGER NOT NULL DEFAULT 0,
                payload_ref TEXT,
                payload JSONB, schema_version INTEGER NOT NULL DEFAULT 1,
                priority SMALLINT NOT NULL DEFAULT 5,
                max_retries SMALLINT NOT NULL DEFAULT 3,
                retry_count SMALLINT NOT NULL DEFAULT 0,
                result JSONB, error_message TEXT,
                worker_id VARCHAR(100), heartbeat_at TIMESTAMPTZ,
                locked_until TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                completed_at TIMESTAMPTZ,
                metadata JSONB DEFAULT '{}'::JSONB
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS outbox (
                id UUID PRIMARY KEY, job_id UUID NOT NULL,
                correlation_id UUID NOT NULL,
                exchange VARCHAR(100) NOT NULL DEFAULT 'jobs.exchange',
                routing_key VARCHAR(100) NOT NULL DEFAULT 'job.created',
                payload JSONB NOT NULL, status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                attempts SMALLINT NOT NULL DEFAULT 0,
                locked_by VARCHAR(100), locked_until TIMESTAMPTZ,
                published_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS inbox (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                message_id UUID NOT NULL UNIQUE, job_id UUID NOT NULL,
                worker_id VARCHAR(100) NOT NULL,
                processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                expires_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days')
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS job_audit_log (
                id BIGSERIAL PRIMARY KEY, job_id UUID NOT NULL,
                from_status VARCHAR(20), to_status VARCHAR(20) NOT NULL,
                actor VARCHAR(100), reason TEXT, metadata JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        cur.execute("""
            CREATE OR REPLACE VIEW v_job_queue_depth AS
            SELECT status, COUNT(*) AS count,
                AVG(EXTRACT(EPOCH FROM (NOW() - created_at))) AS avg_wait_seconds
            FROM jobs GROUP BY status
        """)
        cur.execute("""
            CREATE OR REPLACE VIEW v_outbox_stuck AS
            SELECT id, job_id, created_at, attempts
            FROM outbox WHERE status = 'PENDING' AND created_at < NOW() - INTERVAL '30 seconds'
        """)
        cur.execute("""
            CREATE OR REPLACE VIEW v_stale_workers AS
            SELECT id, worker_id, heartbeat_at, status
            FROM jobs WHERE status = 'PROCESSING' AND heartbeat_at < NOW() - INTERVAL '60 seconds'
        """)
        cur.execute("""
            CREATE OR REPLACE FUNCTION update_updated_at()
            RETURNS TRIGGER AS $$ BEGIN NEW.updated_at = NOW(); RETURN NEW; END; $$ LANGUAGE plpgsql
        """)
        cur.execute("""
            CREATE OR REPLACE FUNCTION audit_job_status_change()
            RETURNS TRIGGER AS $$
            BEGIN IF OLD.status IS DISTINCT FROM NEW.status THEN
                INSERT INTO job_audit_log (job_id, from_status, to_status, actor)
                VALUES (NEW.id, OLD.status, NEW.status, NEW.worker_id);
            END IF; RETURN NEW; END; $$ LANGUAGE plpgsql
        """)
        cur.execute("""
            SELECT 1 FROM information_schema.triggers
            WHERE trigger_name = 'jobs_audit_trigger'
        """)
        if cur.fetchone() is None:
            cur.execute("""
                CREATE TRIGGER jobs_audit_trigger
                AFTER UPDATE ON jobs FOR EACH ROW
                EXECUTE FUNCTION audit_job_status_change()
            """)
        cur.execute("""
            SELECT 1 FROM information_schema.triggers
            WHERE trigger_name = 'jobs_updated_at'
        """)
        if cur.fetchone() is None:
            cur.execute("""
                CREATE TRIGGER jobs_updated_at
                BEFORE UPDATE ON jobs FOR EACH ROW
                EXECUTE FUNCTION update_updated_at()
            """)
    conn.commit()
    conn.close()
    log("Schema setup complete", "INFO")


def teardown():
    conn = get_conn()
    with conn.cursor() as cur:
        # Tables shouldn't be dropped because subsequent tests (full pipeline) rely on them
        cur.execute("DELETE FROM job_audit_log")
        cur.execute("DELETE FROM inbox")
        cur.execute("DELETE FROM outbox")
        cur.execute("DELETE FROM jobs")
    conn.commit()
    conn.close()
    log("Schema teardown complete", "INFO")


def stress_concurrent_transactional_outbox():
    global PASS, FAIL

    def atomic_insert(pair_id):
        conn = get_conn()
        try:
            jid = str(uuid.uuid4())
            cid = str(uuid.uuid4())
            with conn.cursor() as cur:
                cur.execute("BEGIN")
                cur.execute(
                    """INSERT INTO jobs (id, correlation_id, status, payload, metadata)
                       VALUES (%s, %s, 'PENDING', %s, %s)""",
                    (jid, cid, '{"type": "GENERIC_JOB"}', '{}'),
                )
                cur.execute(
                    """INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload)
                       VALUES (%s, %s, %s, 'jobs.exchange', 'job.created', %s)""",
                    (str(uuid.uuid4()), jid, cid, '{}'),
                )
                cur.execute("COMMIT")
            conn.close()
            return True
        except Exception as e:
            conn.close()
            return False

    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(atomic_insert, range(500)))

    success_count = sum(results)
    if success_count == 500:
        PASS += 1
        log(f"Concurrent TX: 500/500 atomic inserts succeeded", "PASS")
    else:
        FAIL += 1
        log(f"Concurrent TX: {success_count}/500 succeeded", "FAIL")


def stress_advisory_lock():
    global PASS, FAIL

    def try_lock(worker_id):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_lock(98765) AS acquired")
                acquired = cur.fetchone()["acquired"]
                if acquired:
                    time.sleep(0.01)
                    cur.execute("SELECT pg_advisory_unlock(98765)")
            conn.close()
            return acquired
        except:
            conn.close()
            return False

    with ThreadPoolExecutor(max_workers=50) as ex:
        results = list(ex.map(try_lock, range(200)))

    acquired_per_attempt = sum(1 for r in results if r)
    if acquired_per_attempt >= 1:
        PASS += 1
        log(f"Advisory lock: {acquired_per_attempt}/200 acquired (expected >=1)", "PASS")
    else:
        FAIL += 1
        log(f"Advisory lock: 0/200 acquired", "FAIL")


def stress_cas_optimistic_locking():
    global PASS, FAIL
    jid = str(uuid.uuid4())
    cid = str(uuid.uuid4())
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO jobs (id, correlation_id, status, payload, metadata)
               VALUES (%s, %s, 'QUEUED', %s, %s)""",
            (jid, cid, '{}', '{}'),
        )
    conn.commit()
    conn.close()

    def try_claim(worker):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE jobs SET status = 'PROCESSING', worker_id = %s,
                       version = version + 1, heartbeat_at = NOW(),
                       locked_until = NOW() + INTERVAL '60 seconds'
                       WHERE id = %s AND status = 'QUEUED'
                       RETURNING id""",
                    (f"worker-{worker}", jid),
                )
                result = cur.fetchone()
            conn.commit()
            conn.close()
            return result is not None
        except:
            conn.close()
            return False

    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(try_claim, range(50)))

    claimed = sum(1 for r in results if r)
    if claimed == 1:
        PASS += 1
        log(f"CAS locking: 1/{len(results)} claimed (expected exactly 1)", "PASS")
    else:
        FAIL += 1
        log(f"CAS locking: {claimed}/{len(results)} claimed (expected 1)", "FAIL")


def stress_inbox_dedup():
    global PASS, FAIL
    jid = str(uuid.uuid4())
    mid = str(uuid.uuid4())
    conn = get_conn()
    for _ in range(10):
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO inbox (message_id, job_id, worker_id)
                   VALUES (%s, %s, %s) ON CONFLICT (message_id) DO NOTHING""",
                (mid, jid, "stress-tester"),
            )
        conn.commit()
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) as count FROM inbox WHERE message_id = %s", (mid,))
        count = cur.fetchone()["count"]
    conn.close()
    if count == 1:
        PASS += 1
        log(f"Inbox dedup: {count} row(s) after 10 inserts (expected 1)", "PASS")
    else:
        FAIL += 1
        log(f"Inbox dedup: {count} row(s) after 10 inserts (expected 1)", "FAIL")


def stress_audit_trigger():
    global PASS, FAIL
    jid = str(uuid.uuid4())
    cid = str(uuid.uuid4())
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO jobs (id, correlation_id, status, payload, metadata)
               VALUES (%s, %s, 'PENDING', %s, %s)""",
            (jid, cid, '{}', '{}'),
        )
    conn.commit()
    transitions = ["QUEUED", "PROCESSING", "COMPLETED"]
    for status in transitions:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE jobs SET status = %s, worker_id = %s WHERE id = %s",
                (status, "audit-tester", jid),
            )
        conn.commit()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) as count FROM job_audit_log WHERE job_id = %s",
            (jid,),
        )
        count = cur.fetchone()["count"]
    conn.close()
    if count == 3:
        PASS += 1
        log(f"Audit trigger: {count} entries for 3 transitions (expected 3)", "PASS")
    else:
        FAIL += 1
        log(f"Audit trigger: {count} entries (expected 3)", "FAIL")


def stress_views():
    global PASS, FAIL
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM v_job_queue_depth")
            cur.execute("SELECT * FROM v_outbox_stuck")
            cur.execute("SELECT * FROM v_stale_workers")
        PASS += 1
        log("All 3 views queried successfully", "PASS")
    except Exception as e:
        FAIL += 1
        log(f"Views query failed: {e}", "FAIL")
    finally:
        conn.close()


def stress_concurrent_outbox_poll():
    global PASS, FAIL
    for i in range(100):
        conn = get_conn()
        with conn.cursor() as cur:
            job_id = str(uuid.uuid4())
            corr_id = str(uuid.uuid4())
            cur.execute(
                """INSERT INTO jobs (id, correlation_id, status, payload)
                   VALUES (%s, %s, 'PENDING', %s)""",
                (job_id, corr_id, '{}'),
            )
            cur.execute(
                """INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload, status)
                   VALUES (%s, %s, %s, 'jobs.exchange', 'job.created', %s, 'PENDING')""",
                (str(uuid.uuid4()), job_id, corr_id, '{}'),
            )
        conn.commit()
        conn.close()

    def poll_batch(poller_id):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("BEGIN")
                cur.execute(
                    """SELECT id FROM outbox WHERE status = 'PENDING'
                       ORDER BY created_at ASC LIMIT 20 FOR UPDATE SKIP LOCKED"""
                )
                rows = cur.fetchall()
                ids = [r["id"] for r in rows]
                if ids:
                    cur.execute(
                        "UPDATE outbox SET status = 'PROCESSING' WHERE id = ANY(%s::uuid[])",
                        (ids,),
                    )
                cur.execute("COMMIT")
            conn.close()
            return len(ids)
        except Exception as e:
            print(f"poll_batch error: {e}")
            conn.close()
            return 0

    with ThreadPoolExecutor(max_workers=10) as ex:
        poll_counts = list(ex.map(poll_batch, range(10)))

    total_claimed = sum(poll_counts)
    if total_claimed == 100:
        PASS += 1
        log(f"SKIP LOCKED polling: {total_claimed}/100 claimed (expected 100)", "PASS")
    else:
        FAIL += 1
        log(f"SKIP LOCKED polling: {total_claimed}/100 claimed (expected 100)", "FAIL")


def stress_heartbeat_lease():
    global PASS, FAIL
    jid = str(uuid.uuid4())
    cid = str(uuid.uuid4())
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO jobs (id, correlation_id, status, worker_id, payload, metadata)
               VALUES (%s, %s, 'PROCESSING', %s, %s, %s)""",
            (jid, cid, "lease-worker", '{}', '{}'),
        )
    conn.commit()

    with conn.cursor() as cur:
        cur.execute(
            """UPDATE jobs SET heartbeat_at = NOW() - INTERVAL '90 seconds',
               locked_until = NOW() - INTERVAL '90 seconds'
               WHERE id = %s""",
            (jid,),
        )
    conn.commit()

    with conn.cursor() as cur:
        cur.execute("SELECT * FROM v_stale_workers")
        stale = cur.fetchall()
    conn.close()

    if any(row["id"] == jid for row in stale):
        PASS += 1
        log("Stale worker detected by v_stale_workers view", "PASS")
    else:
        FAIL += 1
        log("Stale worker not detected by view", "FAIL")


def run_all():
    global PASS, FAIL, SKIP
    print("=" * 60)
    print("  POSTGRESQL STRESS TESTS")
    print("=" * 60)
    print()

    setup_schema()

    tests = [
        ("Concurrent Transactional Outbox (500 inserts)", stress_concurrent_transactional_outbox),
        ("Advisory Lock Contention (200 attempts)", stress_advisory_lock),
        ("CAS Optimistic Locking (50 workers, 1 job)", stress_cas_optimistic_locking),
        ("Inbox Deduplication (10 inserts, 1 row)", stress_inbox_dedup),
        ("Audit Trigger (3 transitions, 3 entries)", stress_audit_trigger),
        ("Views (v_job_queue_depth, v_outbox_stuck, v_stale_workers)", stress_views),
        ("Concurrent Outbox Poll (SKIP LOCKED, 100 rows)", stress_concurrent_outbox_poll),
        ("Heartbeat Lease / Stale Worker Detection", stress_heartbeat_lease),
    ]

    for name, fn in tests:
        print(f"\n--- {name} ---")
        try:
            fn()
        except Exception as e:
            FAIL += 1
            log(f"Test crashed: {e}", "FAIL")
            import traceback
            traceback.print_exc()

    teardown()

    print()
    print("=" * 60)
    print(f"  RESULTS: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    print("=" * 60)
    return FAIL == 0


if __name__ == "__main__":
    import sys
    success = run_all()
    sys.exit(0 if success else 1)
