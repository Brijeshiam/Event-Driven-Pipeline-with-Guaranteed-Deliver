"""
Job Worker - Main Entry Point
Connects to RabbitMQ, consumes messages with manual ACK,
implements Inbox deduplication, CAS optimistic locking,
heartbeat lease renewal, circuit breaker, and LangGraph AI workflow.
"""

import os
import signal
import threading
import time
import uuid

import pika
import pika.exceptions
from dotenv import load_dotenv

from consumer import JobConsumer
from logger import get_logger
from metrics import start_metrics_server

load_dotenv()

logger = get_logger(__name__)

RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://rabbit:rabbit_secret@localhost:5672/pipeline")
WORKER_PREFETCH = int(os.getenv("WORKER_PREFETCH", "1"))
MAIN_QUEUE = "jobs.main.queue"
WORKER_ID = f"worker-{uuid.uuid4().hex[:8]}"

shutdown_event = threading.Event()


def connect_with_retry(url: str, retries: int = 10) -> pika.BlockingConnection:
    """Connect to RabbitMQ with exponential backoff."""
    for attempt in range(retries):
        try:
            params = pika.URLParameters(url)
            params.heartbeat = 600
            params.blocked_connection_timeout = 300
            connection = pika.BlockingConnection(params)
            logger.info("RabbitMQ connected", worker_id=WORKER_ID, attempt=attempt + 1)
            return connection
        except pika.exceptions.AMQPConnectionError as e:
            wait = min(2 ** attempt, 30)
            logger.warning(
                "RabbitMQ connection failed, retrying",
                attempt=attempt + 1,
                wait_seconds=wait,
                error=str(e),
            )
            time.sleep(wait)
    raise RuntimeError("Could not connect to RabbitMQ after retries")


def run_worker():
    """Main worker loop with auto-reconnect."""
    logger.info("Job Worker starting", worker_id=WORKER_ID)

    # Start Prometheus metrics HTTP server
    start_metrics_server(port=int(os.getenv("METRICS_PORT", "8001")))

    while not shutdown_event.is_set():
        connection = None
        try:
            connection = connect_with_retry(RABBITMQ_URL)
            channel = connection.channel()

            # Quality of Service: only consume 1 message at a time (manual ACK)
            channel.basic_qos(prefetch_count=WORKER_PREFETCH)

            consumer = JobConsumer(channel=channel, worker_id=WORKER_ID)

            channel.basic_consume(
                queue=MAIN_QUEUE,
                on_message_callback=consumer.handle_message,
                auto_ack=False,  # Manual ACK — critical for at-least-once delivery
            )

            logger.info(
                "Consuming from queue",
                queue=MAIN_QUEUE,
                worker_id=WORKER_ID,
                prefetch=WORKER_PREFETCH,
            )

            # Process messages until shutdown or connection drops
            while not shutdown_event.is_set():
                connection.process_data_events(time_limit=1)

        except pika.exceptions.AMQPConnectionError as e:
            logger.error("AMQP connection lost, reconnecting", error=str(e))
            time.sleep(5)
        except KeyboardInterrupt:
            shutdown_event.set()
        except Exception as e:
            logger.error("Unexpected worker error", error=str(e), exc_info=True)
            time.sleep(5)
        finally:
            if connection and not connection.is_closed:
                try:
                    connection.close()
                except Exception:
                    pass

    logger.info("Job Worker shutting down gracefully", worker_id=WORKER_ID)


def handle_signal(signum, frame):
    logger.info("Shutdown signal received", signal=signum)
    shutdown_event.set()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)
    run_worker()
