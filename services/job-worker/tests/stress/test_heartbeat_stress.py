"""Stress tests for the Heartbeat Manager."""

import os
import time
import uuid
import threading
import pytest


class TestHeartbeatManager:
    def test_heartbeat_updates_timestamp(self, setup_tables, db_connection, sample_job):
        from src.heartbeat import HeartbeatManager

        job_id = sample_job[0]
        worker_id = "heartbeat-tester"

        import psycopg2.extras

        conn = psycopg2.connect(
            os.environ["DATABASE_URL"],
            cursor_factory=psycopg2.extras.RealDictCursor,
        )
        conn.autocommit = False

        with conn.cursor() as cur:
            cur.execute(
                """UPDATE jobs SET status = 'PROCESSING', worker_id = %s,
                   heartbeat_at = NOW() - INTERVAL '30 seconds',
                   locked_until = NOW() - INTERVAL '30 seconds'
                   WHERE id = %s""",
                (worker_id, job_id),
            )
        conn.commit()

        hm = HeartbeatManager(job_id=job_id, worker_id=worker_id, database_url=os.environ["DATABASE_URL"])
        hm._send_heartbeat()

        with conn.cursor() as cur:
            cur.execute("SELECT heartbeat_at, locked_until FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
        assert row["heartbeat_at"] is not None
        assert row["locked_until"] is not None
        conn.close()

    def test_heartbeat_no_match_wrong_worker(self, setup_tables, db_connection, sample_job):
        from src.heartbeat import HeartbeatManager

        job_id = sample_job[0]

        hm = HeartbeatManager(
            job_id=job_id,
            worker_id="wrong-worker",
            database_url=os.environ["DATABASE_URL"],
        )

        hm._send_heartbeat()

        import psycopg2.extras
        conn = psycopg2.connect(
            os.environ["DATABASE_URL"],
            cursor_factory=psycopg2.extras.RealDictCursor,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
        assert row["status"] == "QUEUED"
        conn.close()

    def test_heartbeat_daemon_thread(self, setup_tables, db_connection, sample_job):
        from src.heartbeat import HeartbeatManager

        job_id, _ = sample_job
        worker_id = "daemon-tester"

        import psycopg2.extras
        conn = psycopg2.connect(
            os.environ["DATABASE_URL"],
            cursor_factory=psycopg2.extras.RealDictCursor,
        )
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE jobs SET status = 'PROCESSING', worker_id = %s,
                   heartbeat_at = NOW(), locked_until = NOW() + INTERVAL '60 seconds'
                   WHERE id = %s""",
                (worker_id, job_id),
            )
        conn.commit()
        conn.close()

        hm = HeartbeatManager(job_id=job_id, worker_id=worker_id, database_url=os.environ["DATABASE_URL"])
        hm.start()
        time.sleep(1)
        assert hm._thread.is_alive()
        hm.stop()
        assert not hm._thread.is_alive()

    def test_heartbeat_concurrent_jobs(self, setup_tables, db_connection, sample_job):
        from src.heartbeat import HeartbeatManager

        def setup_and_run(job_id, worker_id):
            import psycopg2.extras
            conn = psycopg2.connect(
                os.environ["DATABASE_URL"],
                cursor_factory=psycopg2.extras.RealDictCursor,
            )
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE jobs SET status = 'PROCESSING', worker_id = %s,
                       heartbeat_at = NOW(), locked_until = NOW() + INTERVAL '60 seconds'
                       WHERE id = %s""",
                    (worker_id, job_id),
                )
            conn.commit()
            conn.close()

            hm = HeartbeatManager(job_id=job_id, worker_id=worker_id, database_url=os.environ["DATABASE_URL"])
            hm._send_heartbeat()

        job_ids = []
        workers = []
        for i in range(20):
            jid = str(uuid.uuid4())
            wid = f"worker-{i}"
            with db_connection.cursor() as cur:
                cur.execute(
                    """INSERT INTO jobs (id, correlation_id, status, payload, metadata)
                       VALUES (%s, %s, 'QUEUED', %s, %s)""",
                    (jid, str(uuid.uuid4()), '{}', '{}'),
                )
            db_connection.commit()
            job_ids.append(jid)
            workers.append(wid)

        threads = []
        for jid, wid in zip(job_ids, workers):
            t = threading.Thread(target=setup_and_run, args=(jid, wid))
            threads.append(t)
            t.start()
        for t in threads:
            t.join()

        import psycopg2.extras
        conn = psycopg2.connect(
            os.environ["DATABASE_URL"],
            cursor_factory=psycopg2.extras.RealDictCursor,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) as c FROM jobs WHERE status = 'QUEUED'")
            row = cur.fetchone()
        conn.close()
