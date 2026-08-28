"""
Heartbeat Manager - Renews the worker's lease on a job in PostgreSQL.
Prevents the job from being reclaimed by another worker while processing.
"""

import threading
import time
import psycopg2
import psycopg2.extras

from logger import get_logger

logger = get_logger(__name__)

HEARTBEAT_INTERVAL = int(__import__("os").getenv("HEARTBEAT_INTERVAL_S", "15"))
LEASE_DURATION_S = 60  # Locked until = now + 60s, renewed every 15s


class HeartbeatManager:
    """
    Sends periodic heartbeats to PostgreSQL to maintain the worker lease.
    Runs in a background daemon thread.
    """

    def __init__(self, job_id: str, worker_id: str, database_url: str):
        self.job_id = job_id
        self.worker_id = worker_id
        self.database_url = database_url
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._heartbeat_loop, daemon=True)

    def start(self):
        self._thread.start()
        logger.debug("Heartbeat started", job_id=self.job_id, worker_id=self.worker_id)

    def stop(self):
        self._stop_event.set()
        self._thread.join(timeout=5)
        logger.debug("Heartbeat stopped", job_id=self.job_id)

    def _heartbeat_loop(self):
        while not self._stop_event.is_set():
            try:
                self._send_heartbeat()
            except Exception as e:
                logger.warning("Heartbeat failed", job_id=self.job_id, error=str(e))
            self._stop_event.wait(HEARTBEAT_INTERVAL)

    def _send_heartbeat(self):
        conn = psycopg2.connect(self.database_url, cursor_factory=psycopg2.extras.RealDictCursor)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE jobs
                       SET heartbeat_at = NOW(),
                           locked_until = NOW() + make_interval(secs => %s)
                       WHERE id = %s AND worker_id = %s AND status = 'PROCESSING'
                       RETURNING id""",
                    (LEASE_DURATION_S, self.job_id, self.worker_id),
                )
                result = cur.fetchone()
                if not result:
                    logger.warning(
                        "Heartbeat found no matching job — may have been reclaimed",
                        job_id=self.job_id,
                        worker_id=self.worker_id,
                    )
            conn.commit()
        finally:
            conn.close()
