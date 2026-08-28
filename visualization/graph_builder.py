"""
graph_builder.py
----------------
Merges two topology layers into a networkx DiGraph:

  Layer B (permanent static fixture — always present):
    Postgres, Redis, MinIO, Prometheus, Grafana, Jaeger,
    Job Submission, Outbox Publisher, Job Worker, RabbitMQ core

  Layer A (RabbitMQ-discoverable — from live API or static baseline):
    Exchanges, queues, bindings, consume edges

Layer B is added first. Layer A objects are merged next.
networkx.DiGraph enforces node ID uniqueness: G.add_node(existing_id, **attrs)
updates attributes in place — never creates a duplicate.
"""

import networkx as nx

# ── Layer B: Static fixture nodes (always present, both live and static modes) ─
STATIC_NODES = {
    # ── RabbitMQ core ──────────────────────────────────────────────────────────
    "rabbitmq": {
        "label": "RabbitMQ", "type": "core", "layer": 0,
        "color": "#F4C96A", "size": 60,
        "desc": "The Sun — Message Broker",
    },
    # ── Application services ───────────────────────────────────────────────────
    "job-submission": {
        "label": "Job Submission", "type": "service", "layer": -1,
        "color": "#5B8CFF", "size": 40,
        "desc": "Primary Planet — REST API (Node.js)",
    },
    "outbox-publisher": {
        "label": "Outbox Publisher", "type": "service", "layer": -1,
        "color": "#7AE7FF", "size": 35,
        "desc": "Secondary Planet — Transactional Outbox",
    },
    "job-worker": {
        "label": "Job Worker", "type": "service", "layer": -1,
        "color": "#F87171", "size": 40,
        "desc": "Danger Planet — LangGraph Processor",
    },
    # ── Infrastructure ─────────────────────────────────────────────────────────
    "postgres": {
        "label": "PostgreSQL", "type": "infra", "layer": -2,
        "color": "#4ADE80", "size": 50,
        "desc": "Green Planet — Primary Database",
    },
    "redis": {
        "label": "Redis", "type": "infra", "layer": -2,
        "color": "#F87171", "size": 30,
        "desc": "Red Dwarf — Cache",
    },
    "minio": {
        "label": "MinIO", "type": "infra", "layer": -2,
        "color": "#7AE7FF", "size": 30,
        "desc": "Ice Planet — Object Storage",
    },
    # ── Observability ──────────────────────────────────────────────────────────
    "prometheus": {
        "label": "Prometheus", "type": "obs", "layer": -3,
        "color": "#A4B0C8", "size": 25,
        "desc": "Muted Nebula — Metrics Scraper",
    },
    "grafana": {
        "label": "Grafana", "type": "obs", "layer": -3,
        "color": "#F4C96A", "size": 25,
        "desc": "Golden Nebula — Visualization",
    },
    "jaeger": {
        "label": "Jaeger", "type": "obs", "layer": -3,
        "color": "#5B8CFF", "size": 25,
        "desc": "Blue Nebula — Distributed Tracing",
    },
}

# ── Layer B: Static baseline edges ────────────────────────────────────────────
# Used when: static mode, OR for infra/observability connections (not in RabbitMQ API)
STATIC_EDGES = [
    # Job submission pipeline
    {"source": "job-submission",   "target": "postgres",
     "label": "Atomic TX (jobs+outbox)", "style": "solid",  "color": "#A29BFE", "width": 3},
    {"source": "job-submission",   "target": "minio",
     "label": "Large Payload Offload",   "style": "dashed", "color": "#0984E3", "width": 2},
    # Outbox publisher flow
    {"source": "outbox-publisher", "target": "postgres",
     "label": "Poll Outbox (1s)",        "style": "solid",  "color": "#74B9FF", "width": 3},
    {"source": "outbox-publisher", "target": "rabbitmq",
     "label": "Publisher Confirms",      "style": "solid",  "color": "#FF4757", "width": 4},
    # RabbitMQ core connections
    {"source": "rabbitmq",         "target": "jobs.exchange",
     "label": "Direct Binding",          "style": "solid",  "color": "#FF4757", "width": 3},
    {"source": "rabbitmq",         "target": "outbox-publisher",
     "label": "Connection",              "style": "dashdot","color": "#FF4757", "width": 2},
    # Worker flows
    {"source": "job-worker",       "target": "postgres",
     "label": "Inbox / CAS / Heartbeat","style": "solid",  "color": "#00B894", "width": 3},
    {"source": "job-worker",       "target": "jobs.retry.exchange",
     "label": "Publish Retry",           "style": "dashed", "color": "#FFA502", "width": 2},
    {"source": "job-worker",       "target": "jobs.dlx.exchange",
     "label": "Publish DLQ",             "style": "dashed", "color": "#2ED573", "width": 2},
    # Retry / DLQ flows
    {"source": "jobs.retry.queue", "target": "jobs.main.queue",
     "label": "TTL 30s → Retry Loop",   "style": "dashed", "color": "#FECA57", "width": 3},
    {"source": "jobs.main.queue",  "target": "jobs.dlq",
     "label": "Max Retries → DLQ",      "style": "dashed", "color": "#7BED9F", "width": 3},
    # Observability (always static — not in RabbitMQ API)
    {"source": "prometheus",       "target": "grafana",
     "label": "Queries",                 "style": "solid",  "color": "#636E72", "width": 2},
]

# ── Layer A: Static fallback exchange/queue/binding nodes ─────────────────────
# Used only when live fetch fails; mirrors infrastructure/rabbitmq/definitions.json
STATIC_LAYER_A_NODES = {
    "jobs.exchange": {
        "label": "Jobs Exchange", "type": "exchange", "layer": 1,
        "color": "#45AAF2", "size": 35,
        "desc": "Blue Giant Star — Job Created Events (direct)",
    },
    "jobs.retry.exchange": {
        "label": "Retry Exchange", "type": "exchange", "layer": 1,
        "color": "#FFA502", "size": 30,
        "desc": "Yellow Pulsar — Retry Events",
    },
    "jobs.dlx.exchange": {
        "label": "DLX Exchange", "type": "exchange", "layer": 1,
        "color": "#2ED573", "size": 30,
        "desc": "White Dwarf — Dead Letter Events",
    },
    "jobs.main.queue": {
        "label": "Main Queue", "type": "queue", "layer": 2,
        "color": "#FF6B81", "size": 45,
        "desc": "Gas Giant — Primary Job Queue (quorum, DLX, prefetch=1)",
        "messages": 0, "consumers": 0,
    },
    "jobs.retry.queue": {
        "label": "Retry Queue", "type": "queue", "layer": 2,
        "color": "#FECA57", "size": 35,
        "desc": "Ice Planet — Retry Queue (TTL 30s → jobs.exchange)",
        "messages": 0, "consumers": 0,
    },
    "jobs.dlq": {
        "label": "Dead Letter Queue", "type": "queue", "layer": 2,
        "color": "#7BED9F", "size": 30,
        "desc": "Dark Planet — Failed Jobs Graveyard",
        "messages": 0, "consumers": 0,
    },
}

STATIC_LAYER_A_EDGES = [
    {"source": "jobs.exchange",       "target": "jobs.main.queue",
     "label": "routing: job.created",  "style": "solid",  "color": "#45AAF2", "width": 4},
    {"source": "jobs.retry.exchange",  "target": "jobs.retry.queue",
     "label": "routing: job.retry",    "style": "solid",  "color": "#FFA502", "width": 3},
    {"source": "jobs.dlx.exchange",    "target": "jobs.dlq",
     "label": "routing: jobs.failed",  "style": "solid",  "color": "#2ED573", "width": 3},
    {"source": "jobs.main.queue",      "target": "job-worker",
     "label": "Consume (prefetch=1)",  "style": "solid",  "color": "#FD79A8", "width": 4},
]


def build_graph(live_data: dict | None) -> nx.DiGraph:
    """
    Build the final merged DiGraph.

    live_data: output of topology_fetcher.build_live_graph_data()
               or None to use static baseline.

    Layer B (static fixtures) added first — these nodes always appear.
    Layer A (RabbitMQ objects) merged next — updates existing nodes in place.
    Dedup enforced by networkx: G.add_node(id) on an existing ID updates attrs, never duplicates.
    """
    G = nx.DiGraph()

    # ── Step 1: Add all Layer B static fixture nodes ───────────────────────────
    for node_id, attrs in STATIC_NODES.items():
        G.add_node(node_id, **attrs)

    # ── Step 2: Add static edges (infra + observability) ──────────────────────
    for e in STATIC_EDGES:
        # Only add if both endpoints exist (some RabbitMQ nodes may not be in baseline)
        G.add_edge(e["source"], e["target"],
                   label=e["label"], style=e["style"],
                   color=e["color"], width=e["width"])

    if live_data is not None:
        # ── Step 3a: Merge live Layer A nodes ─────────────────────────────────
        for node in live_data["nodes"]:
            node_id = node["id"]
            if G.has_node(node_id):
                # Enrich existing static node with live runtime data
                G.nodes[node_id].update(node)
            else:
                # Brand-new runtime node — assign type-based layer if missing
                layer_map = {"exchange": 1, "queue": 2, "connection": -1}
                node.setdefault("layer", layer_map.get(node.get("type", ""), -1))
                node.setdefault("size", 28)
                node.setdefault("color", _assign_color(node_id))
                G.add_node(node_id, **node)

        # ── Step 3b: Apply live enrichment to known static service nodes ───────
        for node_id, enrichment in live_data["live_enrichment"].items():
            if G.has_node(node_id):
                G.nodes[node_id].update(enrichment)

        # ── Step 3c: Add live edges ────────────────────────────────────────────
        for e in live_data["edges"]:
            if G.has_node(e["source"]) and G.has_node(e["target"]):
                G.add_edge(e["source"], e["target"],
                           label=e.get("label", ""),
                           style=e.get("style", "solid"),
                           color=e.get("color", "#ffffff"),
                           width=e.get("width", 2))
    else:
        # ── Step 3 (static fallback): Add baseline Layer A nodes and edges ─────
        for node_id, attrs in STATIC_LAYER_A_NODES.items():
            if G.has_node(node_id):
                G.nodes[node_id].update(attrs)
            else:
                G.add_node(node_id, **attrs)
        for e in STATIC_LAYER_A_EDGES:
            G.add_edge(e["source"], e["target"],
                       label=e["label"], style=e["style"],
                       color=e["color"], width=e["width"])

    # ── Step 4: Run NetworkX Algorithms ────────────────────────────────────────
    
    # 1. in_degree checks (Danger states)
    for node_id, attrs in G.nodes(data=True):
        if attrs.get("type") == "queue":
            in_deg = G.in_degree(node_id)
            if in_deg == 0:
                G.nodes[node_id]["danger"] = True
                G.nodes[node_id]["danger_reason"] = "Orphaned Queue (No Bindings)"
            
            # DLQ backlog check
            if "dlq" in node_id.lower() and attrs.get("messages", 0) > 0:
                G.nodes[node_id]["danger"] = True
                G.nodes[node_id]["danger_reason"] = f"DLQ Backlog: {attrs['messages']} messages"

    # 2. shortest_path (Message flow highlighting)
    try:
        paths = nx.shortest_path(G, source="job-submission", target="job-worker")
        G.graph["flow_paths"] = {"submission_to_worker": paths}
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        G.graph["flow_paths"] = {}

    # 3. weakly_connected_components sanity check (debug only)
    components = list(nx.weakly_connected_components(G))
    if len(components) > 1:
        import logging
        logging.getLogger(__name__).warning(f"Graph is fragmented into {len(components)} weakly connected components!")

    return G


def _assign_color(node_name: str) -> str:
    """Deterministic color from DYNAMIC_PALETTE (imported lazily to avoid circular)."""
    from topology_fetcher import assign_dynamic_color
    return assign_dynamic_color(node_name)
