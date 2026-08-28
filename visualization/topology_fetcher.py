"""
topology_fetcher.py
-------------------
Fetches live RabbitMQ cluster topology from the Management HTTP API.

Design decisions (pinned):
- All-or-nothing fetch: if ANY endpoint fails, raises exception → caller falls back to static.
  Rationale: graph correctness over graph completeness.
- Product discriminator: uses client_properties.product to map live connections back
  to canonical static node IDs (confirmed from live API: Pika→job-worker, amqplib→outbox-publisher).
  NOTE: if a future service also uses pika, extend PRODUCT_TO_NODE or set
  client_properties.connection_name in that service's AMQP connect call.
- load_dotenv uses __file__-relative path so the script works from any CWD.
"""

import os
import sys
import hashlib
import logging
from collections import defaultdict
from pathlib import Path

import socket
import requests
from dotenv import load_dotenv

# Resolve .env relative to this file, not CWD
load_dotenv(Path(__file__).parent / ".env")

logger = logging.getLogger(__name__)

# ── Credentials (all required, no hardcoded defaults for sensitive values) ─────

def _require_env(key: str) -> str:
    val = os.environ.get(key)
    if not val:
        sys.exit(
            f"[ERROR] Missing required environment variable: {key}\n"
            f"        Copy visualization/.env.example → visualization/.env and fill in your credentials."
        )
    return val

RABBITMQ_HOST  = _require_env("RABBITMQ_HOST")
RABBITMQ_PORT  = int(_require_env("RABBITMQ_MGMT_PORT"))
RABBITMQ_USER  = _require_env("RABBITMQ_USER")
RABBITMQ_PASS  = _require_env("RABBITMQ_PASSWORD")
RABBITMQ_VHOST = os.environ.get("RABBITMQ_VHOST", "pipeline")  # non-sensitive

BASE_URL = f"http://{RABBITMQ_HOST}:{RABBITMQ_PORT}"

# ── Connection deduplication via Reverse DNS + Product fallback ───────────────
HOSTNAME_PREFIX_TO_NODE = {
    "pipeline-job-submission":   "job-submission",
    "pipeline-outbox-publisher": "outbox-publisher",
    "pipeline-job-worker":       "job-worker",
}

PRODUCT_TO_NODE = {
    "Pika Python Client Library": "job-worker",
    "amqplib":                    "outbox-publisher",
}

def resolve_canonical_id(peer_host: str, product: str) -> str:
    """
    Since peer_host is an IP, we use reverse DNS against Docker's embedded DNS
    to find the hostname, then map it to the canonical static fixture node.
    Falls back to client_properties.product if reverse DNS fails.
    """
    if peer_host:
        try:
            hostname = socket.gethostbyaddr(peer_host)[0]
            logger.debug(f"Reverse DNS: {peer_host} -> {hostname}")
            for prefix, node_id in HOSTNAME_PREFIX_TO_NODE.items():
                if hostname.startswith(prefix):
                    return node_id
        except socket.herror:
            pass
            
    return PRODUCT_TO_NODE.get(product)

# ── Dynamic palette for unknown nodes (no near-duplicates of baseline colors) ─
BASELINE_COLORS = {
    "#FF4757", "#45AAF2", "#FFA502", "#2ED573", "#FF6B81",
    "#FECA57", "#7BED9F", "#A29BFE", "#74B9FF", "#FD79A8",
    "#00B894", "#E17055", "#0984E3", "#636E72", "#FDCB6E", "#6C5CE7",
}
DYNAMIC_PALETTE = [
    "#A8E6CF", "#FFD3B6", "#B8C6DB", "#D4A5A5",
    "#9EC1CF", "#CC99C9", "#FDFFB6", "#C7B8EA",
]

def assign_dynamic_color(node_name: str) -> str:
    """Deterministic color from node name — identical across re-runs."""
    index = int(hashlib.md5(node_name.encode()).hexdigest(), 16) % len(DYNAMIC_PALETTE)
    return DYNAMIC_PALETTE[index]


def _get(path: str) -> list:
    """Single endpoint fetch. Raises on non-200 or network error."""
    url = f"{BASE_URL}{path}"
    try:
        resp = requests.get(url, auth=(RABBITMQ_USER, RABBITMQ_PASS), timeout=5)
    except requests.exceptions.ConnectionError:
        raise ConnectionError(
            f"[ERROR] Cannot connect to RabbitMQ Management API at {BASE_URL}\n"
            f"        Tip: Is Docker running? Try: docker-compose up -d rabbitmq"
        )
    if resp.status_code == 401:
        sys.exit(
            f"[ERROR] RabbitMQ Management API returned 401 Unauthorized\n"
            f"        URL: {url}\n"
            f"        Tip: Check RABBITMQ_USER and RABBITMQ_PASSWORD in visualization/.env"
        )
    if not resp.ok:
        raise RuntimeError(
            f"[ERROR] Failed to fetch {path} — HTTP {resp.status_code}\n"
            f"        Reason: {resp.text[:200]}"
        )
    return resp.json()


def fetch_live_topology() -> dict:
    """
    Fetch all 5 required endpoints atomically.
    If ANY endpoint fails, raises — caller falls back to static baseline.
    """
    vhost = RABBITMQ_VHOST
    endpoints = {
        "exchanges":   f"/api/exchanges/{vhost}",
        "queues":      f"/api/queues/{vhost}",
        "bindings":    f"/api/bindings/{vhost}",
        "connections": "/api/connections",
        "consumers":   f"/api/consumers/{vhost}",
    }
    results = {}
    for key, path in endpoints.items():
        results[key] = _get(path)  # raises if any endpoint fails
    return results  # only reached if ALL 5 succeeded


def build_live_graph_data(raw: dict) -> dict:
    """
    Translate raw API responses into graph-ready nodes and edges.
    Returns: { "nodes": [...], "edges": [...], "live_enrichment": {...} }
    """
    nodes = []
    edges = []
    live_enrichment = {}   # canonical_id → {live_connected, channels, peer_host}
    dynamic_nodes = []

    # ── Exchanges (Layer A: +1 orbit) ─────────────────────────────────────────
    for ex in raw["exchanges"]:
        name = ex.get("name", "")
        if not name:   # skip the default nameless exchange
            continue
        nodes.append({
            "id":    name,
            "label": name,
            "type":  "exchange",
            "layer": 1,
        })

    # ── Queues (Layer A: +2 orbit) ────────────────────────────────────────────
    for q in raw["queues"]:
        name = q["name"]
        nodes.append({
            "id":       name,
            "label":    name,
            "type":     "queue",
            "layer":    2,
            "messages": q.get("messages", 0),
            "consumers": q.get("consumers", 0),
        })

    # ── Bindings → edges ──────────────────────────────────────────────────────
    for b in raw["bindings"]:
        src = b.get("source", "")
        dst = b.get("destination", "")
        rk  = b.get("routing_key", "")
        if src and dst:
            edges.append({
                "source": src, "target": dst,
                "label":  f"routing: {rk}" if rk else "binding",
                "style":  "solid", "color": "#45AAF2", "width": 3,
            })

    # ── Connections → enrich known services or add dynamic nodes ──────────────
    # Build consumer join map: connection.name → [queue_name, ...]
    consumer_map = defaultdict(list)
    for c in raw["consumers"]:
        conn_name  = c.get("channel_details", {}).get("connection_name", "")
        queue_name = c.get("queue", {}).get("name", "")
        if conn_name and queue_name:
            consumer_map[conn_name].append(queue_name)

    for conn in raw["connections"]:
        product      = conn.get("client_properties", {}).get("product", "")
        peer_host    = conn.get("peer_host", "")
        conn_name    = conn.get("name", "")
        
        canonical_id = resolve_canonical_id(peer_host, product)

        if canonical_id:
            # Known service — enrich the static Layer B node, do NOT add a duplicate
            logger.info(f"Resolved {peer_host} → {canonical_id}")
            live_enrichment[canonical_id] = {
                "live_connected": True,
                "channels":  conn.get("channels", 0),
                "peer_host": peer_host,
            }
            # Add consume edges for this service
            for queue in consumer_map.get(conn_name, []):
                edges.append({
                    "source": canonical_id, "target": queue,
                    "label":  "Consuming",
                    "style":  "solid", "color": "#FD79A8", "width": 3,
                })
        else:
            # Truly unknown client — render as a new dynamic node
            app_name = conn.get("client_properties", {}).get("connection_name") or conn_name
            if app_name not in dynamic_nodes:
                dynamic_nodes.append(app_name)
                nodes.append({
                    "id":    app_name,
                    "label": app_name,
                    "type":  "connection",
                    "layer": -1,
                    "color": assign_dynamic_color(app_name),
                })
            for queue in consumer_map.get(conn_name, []):
                edges.append({
                    "source": app_name, "target": queue,
                    "label":  "Consuming",
                    "style":  "solid", "color": "#FD79A8", "width": 2,
                })

    return {"nodes": nodes, "edges": edges, "live_enrichment": live_enrichment}
