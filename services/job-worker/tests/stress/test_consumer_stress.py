"""Stress tests for the RabbitMQ consumer."""

import json
import os
import time
import uuid
import threading
import pytest
from unittest.mock import MagicMock, patch, call


class TestConsumerDeduplication:
    def test_duplicate_detection(self, setup_tables, db_connection):
        from src.consumer import JobConsumer

        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="test-worker")
        job_id = str(uuid.uuid4())

        with db_connection.cursor() as cur:
            cur.execute(
                "INSERT INTO inbox (message_id, job_id, worker_id) VALUES (%s, %s, %s)",
                (job_id, job_id, "test-worker"),
            )
        db_connection.commit()

        is_dup = consumer._is_duplicate(db_connection, job_id)
        assert is_dup is True

        is_dup = consumer._is_duplicate(db_connection, str(uuid.uuid4()))
        assert is_dup is False

    def test_deduplication_under_stress(self, setup_tables, db_connection):
        from src.consumer import JobConsumer

        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="stress-tester")
        inserted = []
        for i in range(100):
            mid = str(uuid.uuid4())
            inserted.append(mid)
            with db_connection.cursor() as cur:
                cur.execute(
                    "INSERT INTO inbox (message_id, job_id, worker_id) VALUES (%s, %s, %s)",
                    (mid, str(uuid.uuid4()), "stress-tester"),
                )
        db_connection.commit()

        for mid in inserted:
            assert consumer._is_duplicate(db_connection, mid) is True

        not_dup = [str(uuid.uuid4()) for _ in range(100)]
        for mid in not_dup:
            assert consumer._is_duplicate(db_connection, mid) is False


class TestConsumerCASLocking:
    def test_claim_job_success(self, setup_tables, db_connection, sample_job):
        from src.consumer import JobConsumer

        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="worker-a")
        job_id, _ = sample_job
        claimed = consumer._claim_job(db_connection, job_id)
        assert claimed is True
        with db_connection.cursor() as cur:
            cur.execute("SELECT status, worker_id FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
        assert row["status"] == "PROCESSING"
        assert row["worker_id"] == "worker-a"

    def test_claim_job_already_claimed(self, setup_tables, db_connection, sample_job):
        from src.consumer import JobConsumer

        channel = MagicMock()
        job_id, _ = sample_job
        consumer_a = JobConsumer(channel=channel, worker_id="worker-a")
        consumer_b = JobConsumer(channel=channel, worker_id="worker-b")
        consumer_a._claim_job(db_connection, job_id)
        claimed = consumer_b._claim_job(db_connection, job_id)
        assert claimed is False

    def test_concurrent_claim_race(self, setup_tables, db_connection):
        from src.consumer import JobConsumer

        channel = MagicMock()
        job_ids = []
        for i in range(50):
            jid = str(uuid.uuid4())
            job_ids.append(jid)
            with db_connection.cursor() as cur:
                cur.execute(
                    """INSERT INTO jobs (id, correlation_id, status, payload, metadata)
                       VALUES (%s, %s, 'QUEUED', %s, %s)""",
                    (jid, str(uuid.uuid4()), '{}', '{}'),
                )
        db_connection.commit()

        results = []
        lock = threading.Lock()

        def try_claim(worker_num):
            import psycopg2
            import psycopg2.extras

            conn = psycopg2.connect(
                os.environ["DATABASE_URL"],
                cursor_factory=psycopg2.extras.RealDictCursor,
            )
            conn.autocommit = False
            consumer = JobConsumer(channel=channel, worker_id=f"worker-{worker_num}")
            local_claimed = 0
            for jid in job_ids:
                if consumer._claim_job(conn, jid):
                    local_claimed += 1
            conn.close()
            with lock:
                results.append(local_claimed)

        threads = [threading.Thread(target=try_claim, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        total_claimed = sum(results)
        assert total_claimed == 50, f"Claimed {total_claimed}/50 — CAS race condition!"

    def test_cas_version_increment(self, setup_tables, db_connection, sample_job):
        from src.consumer import JobConsumer

        job_id, _ = sample_job
        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="worker-ver")
        consumer._claim_job(db_connection, job_id)
        with db_connection.cursor() as cur:
            cur.execute("SELECT version FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
        assert row["version"] == 1


class TestConsumerJobCompletion:
    def test_complete_job(self, setup_tables, db_connection, sample_job):
        from src.consumer import JobConsumer

        job_id, _ = sample_job
        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="worker-c")
        consumer._claim_job(db_connection, job_id)
        result = {"summary": "test output", "model": "mock"}
        consumer._complete_job(db_connection, job_id, result)
        db_connection.commit()

        with db_connection.cursor() as cur:
            cur.execute("SELECT status, result FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
        assert row["status"] == "COMPLETED"
        assert row["result"]["summary"] == "test output"

    def test_mark_job_dead(self, setup_tables, db_connection, sample_job):
        from src.consumer import JobConsumer

        job_id, _ = sample_job
        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="worker-d")
        consumer._claim_job(db_connection, job_id)
        with patch.object(consumer, "_route_to_dlq"):
            consumer._mark_job_dead(job_id, "Permanent failure")
        with db_connection.cursor() as cur:
            cur.execute("SELECT status, error_message FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
        assert row["status"] == "DEAD"
        assert "Permanent failure" in row["error_message"]


class TestConsumerRouting:
    def test_route_to_retry(self, setup_tables):
        import pika
        from src.consumer import JobConsumer

        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="router")
        method = MagicMock()
        method.routing_key = "job.created"
        props = pika.BasicProperties(
            headers={"x-retry-count": "0"},
            message_id=str(uuid.uuid4()),
        )
        body = json.dumps({"jobId": str(uuid.uuid4())}).encode()

        consumer._route_to_retry(channel, method, props, body, 0)
        call_args = channel.basic_publish.call_args
        assert call_args[1]["exchange"] == "jobs.retry.exchange"
        assert call_args[1]["routing_key"] == "job.retry"
        published_headers = call_args[1]["properties"].headers
        assert published_headers["x-retry-count"] == "1"

    def test_route_to_dlq(self, setup_tables):
        import pika
        from src.consumer import JobConsumer

        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="router")
        method = MagicMock()
        method.routing_key = "job.created"
        props = pika.BasicProperties(
            headers={"x-retry-count": "3"},
            message_id=str(uuid.uuid4()),
        )
        body = json.dumps({"jobId": str(uuid.uuid4())}).encode()

        consumer._route_to_dlq(channel, method, props, body, reason="max_retries_exceeded")
        call_args = channel.basic_publish.call_args
        assert call_args[1]["exchange"] == "jobs.dlx.exchange"
        assert call_args[1]["routing_key"] == "jobs.failed"
        assert call_args[1]["properties"].headers["x-dlq-reason"] == "max_retries_exceeded"


class TestConsumerFullCycle:
    def test_full_message_cycle(self, setup_tables, sample_job):
        from src.consumer import JobConsumer

        job_id, correlation_id = sample_job
        channel = MagicMock()
        consumer = JobConsumer(channel=channel, worker_id="cycle-tester")

        with db_connection:
            pass

        import psycopg2.extras
        import pika

        conn = psycopg2.connect(
            os.environ["DATABASE_URL"],
            cursor_factory=psycopg2.extras.RealDictCursor,
        )
        conn.autocommit = False

        assert not consumer._is_duplicate(conn, job_id)
        claimed = consumer._claim_job(conn, job_id)
        assert claimed
        consumer._register_inbox(conn, job_id)
        conn.commit()

        result = {"summary": "cycle complete", "model": "mock"}
        consumer._complete_job(conn, job_id, result)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT status, result FROM jobs WHERE id = %s", (job_id,))
            row = cur.fetchone()
        assert row["status"] == "COMPLETED"
        assert consumer._is_duplicate(conn, job_id)
        conn.close()
