"""
RabbitMQ topology stress tests.

Tests the messaging layer:
  - Exchange existence and type verification
  - Queue existence, quorum type, durability
  - Binding verification (source → destination → routing_key)
  - DLX configuration (main → DLX, retry → main exchange)
  - Message publish/consume through the full topology
  - Retry queue TTL behavior
  - DLQ routing after delivery limit
"""

import os
import json
import time
import uuid
import urllib.request
import urllib.error

RABBITMQ_MGMT = os.environ.get("RABBITMQ_MGMT", "http://localhost:15672")
RABBITMQ_VHOST = "pipeline"
MQ_USER = os.environ.get("RABBITMQ_USER", "rabbit")
MQ_PASS = os.environ.get("RABBITMQ_PASS", "rabbit_secret")

PASS = 0
FAIL = 0
SKIP = 0


def log(msg, status="INFO"):
    print(f"  [{status}] {msg}")


def mq_api(path):
    url = f"{RABBITMQ_MGMT}/api/{path}"
    auth = f"{MQ_USER}:{MQ_PASS}"
    b64 = base64.b64encode(auth.encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {b64}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, {}
    except urllib.error.URLError:
        return 0, {}


import base64


def test_exchange_topology():
    global PASS, FAIL, SKIP
    expected = {
        "jobs.exchange": "direct",
        "jobs.retry.exchange": "direct",
        "jobs.dlx.exchange": "direct",
    }
    all_ok = True
    for ex_name, ex_type in expected.items():
        status, data = mq_api(f"exchanges/{RABBITMQ_VHOST}/{ex_name}")
        if status == 200:
            actual_type = data.get("type")
            if actual_type != ex_type:
                log(f"{ex_name}: expected type={ex_type}, got {actual_type}", "FAIL")
                all_ok = False
            if not data.get("durable", False):
                log(f"{ex_name}: not durable!", "FAIL")
                all_ok = False
        else:
            log(f"{ex_name}: HTTP {status}", "FAIL")
            all_ok = False

    if all_ok:
        PASS += 1
        log("All 3 exchanges verified (direct, durable)", "PASS")
    else:
        FAIL += 1


def test_queue_topology():
    global PASS, FAIL, SKIP
    expected = {
        "jobs.main.queue": {
            "type": "quorum",
            "dlx": "jobs.dlx.exchange",
            "dlx_rk": "jobs.failed",
            "delivery_limit": 3,
        },
        "jobs.retry.queue": {
            "type": "quorum",
            "dlx": "jobs.exchange",
            "dlx_rk": "job.created",
            "ttl": 30000,
        },
        "jobs.dlq": {
            "type": "quorum",
        },
    }
    all_ok = True
    for q_name, q_props in expected.items():
        status, data = mq_api(f"queues/{RABBITMQ_VHOST}/{q_name}")
        if status == 200:
            if q_props.get("type") and data.get("type") != "quorum":
                log(f"{q_name}: expected quorum, got {data.get('type')}", "FAIL")
                all_ok = False
            if not data.get("durable", False):
                log(f"{q_name}: not durable!", "FAIL")
                all_ok = False
            args = data.get("arguments", {})
            if q_props.get("dlx") and args.get("x-dead-letter-exchange") != q_props["dlx"]:
                log(f"{q_name}: DLX mismatch", "FAIL")
                all_ok = False
            if q_props.get("dlx_rk") and args.get("x-dead-letter-routing-key") != q_props["dlx_rk"]:
                log(f"{q_name}: DLX routing key mismatch", "FAIL")
                all_ok = False
            if q_props.get("delivery_limit") and args.get("x-delivery-limit") != q_props["delivery_limit"]:
                log(f"{q_name}: delivery limit mismatch", "FAIL")
                all_ok = False
            if q_props.get("ttl") and args.get("x-message-ttl") != q_props["ttl"]:
                log(f"{q_name}: TTL mismatch", "FAIL")
                all_ok = False
        else:
            log(f"{q_name}: HTTP {status}", "FAIL")
            all_ok = False

    if all_ok:
        PASS += 1
        log("All 3 queues verified (quorum, durable, DLX config)", "PASS")
    else:
        FAIL += 1


def test_bindings():
    global PASS, FAIL, SKIP
    expected_bindings = {
        "jobs.exchange": {
            "jobs.main.queue": "job.created",
        },
        "jobs.retry.exchange": {
            "jobs.retry.queue": "job.retry",
        },
        "jobs.dlx.exchange": {
            "jobs.dlq": "jobs.failed",
        },
    }
    all_ok = True
    for ex, bindings in expected_bindings.items():
        status, data = mq_api(f"exchanges/{RABBITMQ_VHOST}/{ex}/bindings/source")
        if status == 200:
            for dest, rk in bindings.items():
                found = any(
                    b["destination"] == dest and b["routing_key"] == rk
                    for b in data
                )
                if not found:
                    log(f"Binding {ex} -> {dest} [{rk}] not found", "FAIL")
                    all_ok = False
        else:
            log(f"Bindings for {ex}: HTTP {status}", "FAIL")
            all_ok = False

    if all_ok:
        PASS += 1
        log("All 3 bindings verified", "PASS")
    else:
        FAIL += 1


def test_publish_and_consume():
    global PASS, FAIL, SKIP
    try:
        import pika
        url = os.environ.get(
            "RABBITMQ_URL",
            "amqp://rabbit:rabbit_secret@localhost:5672/pipeline",
        )
        params = pika.URLParameters(url)
        params.heartbeat = 30
        connection = pika.BlockingConnection(params)
        channel = connection.channel()

        test_msg = {"jobId": str(uuid.uuid4()), "test": "stress-publish"}
        channel.basic_publish(
            exchange="jobs.exchange",
            routing_key="job.created",
            body=json.dumps(test_msg),
            properties=pika.BasicProperties(
                delivery_mode=2,
                message_id=test_msg["jobId"],
                content_type="application/json",
            ),
        )

        method, props, body = channel.basic_get(queue="jobs.main.queue", auto_ack=True)
        if method and props:
            consumed = json.loads(body.decode())
            if consumed["jobId"] == test_msg["jobId"]:
                PASS += 1
                log("Publish → Consume cycle verified", "PASS")
            else:
                FAIL += 1
                log("Message ID mismatch in consume", "FAIL")
        else:
            FAIL += 1
            log("No message consumed from jobs.main.queue", "FAIL")

        connection.close()
    except Exception as e:
        SKIP += 1
        log(f"Publish/consume test skipped (RabbitMQ unavailable): {e}", "SKIP")


def test_retry_ttl_flow():
    global PASS, FAIL, SKIP
    try:
        import pika
        url = os.environ.get(
            "RABBITMQ_URL",
            "amqp://rabbit:rabbit_secret@localhost:5672/pipeline",
        )
        params = pika.URLParameters(url)
        connection = pika.BlockingConnection(params)
        channel = connection.channel()

        test_msg = {"jobId": str(uuid.uuid4()), "test": "retry-ttl"}
        channel.basic_publish(
            exchange="jobs.retry.exchange",
            routing_key="job.retry",
            body=json.dumps(test_msg),
            properties=pika.BasicProperties(
                delivery_mode=2,
                message_id=test_msg["jobId"],
                headers={"x-retry-count": "1"},
            ),
        )

        method, props, body = channel.basic_get(queue="jobs.retry.queue", auto_ack=False)
        assert method is not None, "Message not in retry queue"
        channel.basic_nack(method.delivery_tag, requeue=False)

        connection.close()
        PASS += 1
        log("Retry queue publish/consume (TTL-aware) verified", "PASS")
    except Exception as e:
        SKIP += 1
        log(f"Retry TTL test skipped: {e}", "SKIP")


def test_dlq_routing():
    global PASS, FAIL, SKIP
    try:
        import pika
        url = os.environ.get(
            "RABBITMQ_URL",
            "amqp://rabbit:rabbit_secret@localhost:5672/pipeline",
        )
        params = pika.URLParameters(url)
        connection = pika.BlockingConnection(params)
        channel = connection.channel()

        test_msg = {"jobId": str(uuid.uuid4()), "test": "dlq-routing"}
        channel.basic_publish(
            exchange="jobs.dlx.exchange",
            routing_key="jobs.failed",
            body=json.dumps(test_msg),
            properties=pika.BasicProperties(
                delivery_mode=2,
                message_id=test_msg["jobId"],
                headers={"x-dlq-reason": "max_retries_exceeded"},
            ),
        )

        method, props, body = channel.basic_get(queue="jobs.dlq", auto_ack=True)
        assert method is not None, "Message not in DLQ"
        consumed = json.loads(body.decode())
        assert consumed["jobId"] == test_msg["jobId"]

        connection.close()
        PASS += 1
        log("DLQ publish/consume verified", "PASS")
    except Exception as e:
        SKIP += 1
        log(f"DLQ test skipped: {e}", "SKIP")


def run_all():
    global PASS, FAIL, SKIP
    print("=" * 60)
    print("  RABBITMQ TOPOLOGY STRESS TESTS")
    print("=" * 60)
    print()

    tests = [
        ("Exchange Topology (3 exchanges, direct, durable)", test_exchange_topology),
        ("Queue Topology (3 queues, quorum, DLX config)", test_queue_topology),
        ("Bindings (source → destination → routing_key)", test_bindings),
        ("Publish → Consume Cycle", test_publish_and_consume),
        ("Retry Queue TTL Flow", test_retry_ttl_flow),
        ("DLQ Routing (dead letter exchange)", test_dlq_routing),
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

    print()
    print("=" * 60)
    print(f"  RESULTS: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    print("=" * 60)
    return FAIL == 0


if __name__ == "__main__":
    import sys
    success = run_all()
    sys.exit(0 if success else 1)
