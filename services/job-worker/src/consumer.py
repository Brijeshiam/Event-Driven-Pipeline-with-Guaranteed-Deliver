"""
Job Consumer - Handles individual RabbitMQ message processing.
Implements the full reliability stack:
  - Inbox deduplication
  - CAS optimistic locking
  - Heartbeat lease renewal
  - LangGraph AI workflow execution
  - Circuit breaker
  - Manual ACK after DB commit
  - Retry routing & DLQ routing
"""

import json
import os
import threading
import time
import uuid
from typing import Any, Dict

import pika
import pika.channel
import pika.spec
import psycopg2
import psycopg2.extras

from circuit_breaker import call_with_circuit_breaker
from heartbeat import HeartbeatManager
from logger import get_logger
from metrics import (
    jobs_processed_counter,
    jobs_processing_duration,
    jobs_duplicates_counter,
    jobs_dlq_counter,
    jobs_retry_counter,
)
from workflow import run_ai_workflow

logger = get_logger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://pipeline:pipeline_secret@localhost:5432/pipeline_db")
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
JOB_TIMEOUT_S = int(os.getenv("JOB_TIMEOUT_S", "300"))
RETRY_EXCHANGE = "jobs.retry.exchange"
DLQ_EXCHANGE = "jobs.dlx.exchange"
RETRY_ROUTING_KEY = "job.retry"
DLQ_ROUTING_KEY = "jobs.failed"


def get_db_connection():
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
    conn.autocommit = False
    return conn


class JobConsumer:
    def __init__(self, channel: pika.channel.Channel, worker_id: str):
        self.channel = channel
        self.worker_id = worker_id

    def handle_message(
        self,
        ch: pika.channel.Channel,
        method: pika.spec.Basic.Deliver,
        properties: pika.spec.BasicProperties,
        body: bytes,
    ):
        """Main message handler — the core of the at-least-once delivery contract."""
        delivery_tag = method.delivery_tag
        start_time = time.time()

        try:
            message = json.loads(body.decode("utf-8"))
        except json.JSONDecodeError as e:
            logger.error("Invalid JSON message, sending to DLQ", error=str(e))
            self._route_to_dlq(ch, method, properties, body, reason="invalid_json")
            jobs_dlq_counter.labels(reason="invalid_json").inc()
            return

        job_id = message.get("jobId")
        correlation_id = message.get("correlationId") or str(uuid.uuid4())
        retry_count = int(properties.headers.get("x-retry-count", 0)) if properties.headers else 0

        logger.info(
            "Message received",
            job_id=job_id,
            correlation_id=correlation_id,
            retry_count=retry_count,
            worker_id=self.worker_id,
        )

        conn = None
        heartbeat_mgr = None

        try:
            conn = get_db_connection()

            # ── Step 1: Inbox Deduplication ──────────────────────────
            if self._is_duplicate(conn, job_id):
                logger.info("Duplicate message detected, ACKing without processing", job_id=job_id)
                jobs_duplicates_counter.inc()
                ch.basic_ack(delivery_tag=delivery_tag)
                return

            # ── Step 2: CAS Optimistic Locking (claim the job) ───────
            claimed = self._claim_job(conn, job_id)
            if not claimed:
                logger.warning("Job already claimed by another worker, NACKing", job_id=job_id)
                ch.basic_nack(delivery_tag=delivery_tag, requeue=False)
                return

            # ── Step 3: Start Heartbeat ───────────────────────────────
            heartbeat_mgr = HeartbeatManager(
                job_id=job_id,
                worker_id=self.worker_id,
                database_url=DATABASE_URL,
            )
            heartbeat_mgr.start()

            # ── Step 4: Register in Inbox (idempotency guard) ─────────
            self._register_inbox(conn, job_id)
            conn.commit()

            # ── Step 5: Execute AI Workflow ────────────────────────────
            logger.info("Starting AI workflow", job_id=job_id, correlation_id=correlation_id)
            result = call_with_circuit_breaker(
                run_ai_workflow,
                job_id=job_id,
                message=message,
                correlation_id=correlation_id,
            )

            # ── Step 6: Persist Result & Transition State ──────────────
            self._complete_job(conn, job_id, result)
            conn.commit()

            # ── Step 7: Manual ACK (AFTER DB commit) ──────────────────
            ch.basic_ack(delivery_tag=delivery_tag)

            duration = time.time() - start_time
            jobs_processed_counter.labels(status="success").inc()
            jobs_processing_duration.observe(duration)
            logger.info("Job completed successfully", job_id=job_id, duration_seconds=round(duration, 2))

        except Exception as e:
            logger.error("Job processing failed", job_id=job_id, error=str(e), exc_info=True)

            if conn:
                conn.rollback()

            # Determine retry or DLQ
            if retry_count < MAX_RETRIES:
                self._route_to_retry(ch, method, properties, body, retry_count)
                jobs_retry_counter.labels(retry_count=str(retry_count + 1)).inc()
                ch.basic_nack(delivery_tag=delivery_tag, requeue=False)
            else:
                logger.error("Max retries exceeded, routing to DLQ", job_id=job_id, retry_count=retry_count)
                self._mark_job_dead(job_id, str(e))
                self._route_to_dlq(ch, method, properties, body, reason="max_retries_exceeded")
                jobs_dlq_counter.labels(reason="max_retries_exceeded").inc()
                ch.basic_nack(delivery_tag=delivery_tag, requeue=False)

        finally:
            if heartbeat_mgr:
                heartbeat_mgr.stop()
            if conn:
                conn.close()

    # ─── DB Operations ───────────────────────────────────────────────────────

    def _is_duplicate(self, conn, job_id: str) -> bool:
        """Check inbox table for duplicate message IDs."""
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM inbox WHERE message_id = %s", (job_id,))
            return cur.fetchone() is not None

    def _register_inbox(self, conn, job_id: str):
        """Insert into inbox table to mark this job as being processed."""
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO inbox (message_id, job_id, worker_id)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (message_id) DO NOTHING""",
                (job_id, job_id, self.worker_id),
            )

    def _claim_job(self, conn, job_id: str) -> bool:
        """CAS: atomically transition PENDING/QUEUED → PROCESSING."""
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE jobs
                   SET status = 'PROCESSING',
                       worker_id = %s,
                       heartbeat_at = NOW(),
                       locked_until = NOW() + INTERVAL '60 seconds',
                       version = version + 1,
                       updated_at = NOW()
                   WHERE id = %s AND status IN ('PENDING', 'QUEUED')
                   RETURNING id""",
                (self.worker_id, job_id),
            )
            conn.commit()
            return cur.fetchone() is not None

    def _complete_job(self, conn, job_id: str, result: Dict[str, Any]):
        """Persist result and transition to COMPLETED."""
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE jobs
                   SET status = 'COMPLETED',
                       result = %s,
                       completed_at = NOW(),
                       updated_at = NOW(),
                       worker_id = %s,
                       version = version + 1
                   WHERE id = %s AND status = 'PROCESSING' AND worker_id = %s""",
                (json.dumps(result), self.worker_id, job_id, self.worker_id),
            )

    def _mark_job_dead(self, job_id: str, error_message: str):
        """Mark job as DEAD (permanent failure)."""
        try:
            conn = get_db_connection()
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE jobs
                       SET status = 'DEAD',
                           error_message = %s,
                           updated_at = NOW()
                       WHERE id = %s""",
                    (error_message[:500], job_id),
                )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.error("Failed to mark job as DEAD", job_id=job_id, error=str(e))

    # ─── Routing ─────────────────────────────────────────────────────────────

    def _route_to_retry(self, ch, method, properties, body, retry_count: int):
        """Route message to retry queue with incremented retry count."""
        headers = dict(properties.headers or {})
        headers["x-retry-count"] = str(retry_count + 1)
        headers["x-original-queue"] = method.routing_key
        headers["x-retry-at"] = str(time.time())

        retry_props = pika.BasicProperties(
            delivery_mode=2,
            headers=headers,
            message_id=properties.message_id,
            correlation_id=properties.correlation_id,
            content_type="application/json",
        )
        ch.basic_publish(
            exchange=RETRY_EXCHANGE,
            routing_key=RETRY_ROUTING_KEY,
            body=body,
            properties=retry_props,
        )
        logger.info("Message routed to retry queue", retry_count=retry_count + 1)

    def _route_to_dlq(self, ch, method, properties, body, reason: str):
        """Route message directly to DLQ."""
        headers = dict(properties.headers or {})
        headers["x-dlq-reason"] = reason
        headers["x-dlq-at"] = str(time.time())

        dlq_props = pika.BasicProperties(
            delivery_mode=2,
            headers=headers,
            message_id=properties.message_id,
            correlation_id=properties.correlation_id,
            content_type="application/json",
        )
        ch.basic_publish(
            exchange=DLQ_EXCHANGE,
            routing_key=DLQ_ROUTING_KEY,
            body=body,
            properties=dlq_props,
        )
        logger.info("Message routed to DLQ", reason=reason)
