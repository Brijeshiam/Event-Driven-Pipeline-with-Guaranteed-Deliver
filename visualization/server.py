"""
server.py
---------
Pure JSON API for the Realistic Solar System pipeline visualization.
Exposes GET /api/topology to return live NetworkX graph data.
"""

import logging
import os
import sys
import time
from collections import deque
from pathlib import Path

from flask import Flask, jsonify, request
from flask_cors import CORS
import networkx as nx

sys.path.insert(0, str(Path(__file__).parent))

from topology_fetcher import fetch_live_topology, build_live_graph_data
from graph_builder    import build_graph

app = Flask(__name__)
# Lock CORS to Next.js dev server explicitly
CORS(app, resources={r"/api/*": {"origins": "http://localhost:3005"}})

logger = logging.getLogger(__name__)

TOPOLOGY_MODE = "auto"

# ── Polling History for Rate Calculation ──────────────────────────────────────
# Keep the last 20 polls in memory. Format:
# [ { "timestamp": t, "messages": { "queue_name": msg_count } }, ... ]
POLL_HISTORY = deque(maxlen=20)

@app.route("/api/topology")
def topology():
    """
    Fetch fresh topology and return nx.node_link_data(G).
    Computes message rates (msg/sec) across queues.
    """
    live_data = None
    mode      = "static"

    if TOPOLOGY_MODE != "static":
        try:
            raw       = fetch_live_topology()
            live_data = build_live_graph_data(raw)
            mode      = "live"
        except Exception as e:
            logger.warning(f"Live fetch failed, falling back to static: {e}")
            live_data = None
            mode      = "static"

    G = build_graph(live_data)

    # ── Calculate Rates & Update History ──────────────────────────────────────
    now = time.time()
    current_messages = {}
    for node_id, attrs in G.nodes(data=True):
        if attrs.get("type") == "queue":
            current_messages[node_id] = attrs.get("messages", 0)

    if POLL_HISTORY and mode == "live":
        last_poll = POLL_HISTORY[-1]
        dt = now - last_poll["timestamp"]
        if dt > 0:
            for node_id, attrs in G.nodes(data=True):
                if attrs.get("type") == "queue":
                    curr_val = current_messages.get(node_id, 0)
                    prev_val = last_poll["messages"].get(node_id, 0)
                    # Simple rate: max(0, diff / dt) - doesn't account for acks perfectly,
                    # but provides a rough delta of queue depth changes.
                    diff = curr_val - prev_val
                    rate = round(diff / dt, 2)
                    G.nodes[node_id]["rate"] = rate
    else:
        for node_id, attrs in G.nodes(data=True):
            if attrs.get("type") == "queue":
                G.nodes[node_id]["rate"] = 0.0

    if mode == "live":
        POLL_HISTORY.append({
            "timestamp": now,
            "messages": current_messages
        })

    # Convert graph to JSON dict
    graph_data = nx.node_link_data(G)
    
    # Send recent history for "Recent Activity" charting
    history_out = [
        {"time": p["timestamp"], "queues": p["messages"]} 
        for p in POLL_HISTORY
    ]

    return jsonify({
        "mode": mode,
        "graph": graph_data,
        "history": history_out,
        "timestamp": now
    })


def run(port: int = 8050, topology_mode: str = "auto", **kwargs):
    """Start the pure JSON API server."""
    global TOPOLOGY_MODE
    TOPOLOGY_MODE = topology_mode

    print(f"\n  [GALAXY API] Server running at http://localhost:{port}")
    print(f"               Topology: {topology_mode}")
    print(f"               CORS locked to: http://localhost:3005\n")

    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
