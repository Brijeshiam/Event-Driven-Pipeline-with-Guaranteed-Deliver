"""
layout_engine.py
----------------
Assigns 3D (x, y, z) orbital coordinates to each node.

Orbital model:
  Z-axis = layer * 2.5  (vertical separation between rings)
  X, Y   = polar coordinates with radius determined by layer type
  Nodes within the same layer are evenly spaced at 360 / N degrees

Radii by layer:
  Core  (0):  r = 0
  +1 Exchange ring: r = 4
  +2 Queue ring:    r = 7
  -1 Service band:  r = 5
  -2 Infra band:    r = 9
  -3 Obs band:      r = 12
"""

import math
from collections import defaultdict
import networkx as nx

LAYER_RADIUS = {
    0:  0,
    1:  20,
    2:  35,
    -1: 25,
    -2: 45,
    -3: 60,
}
LAYER_Z = {k: k * 12 for k in LAYER_RADIUS}


def compute_positions(G: nx.DiGraph) -> dict[str, tuple[float, float, float]]:
    """
    Returns { node_id: (x, y, z) } for every node in G.
    Nodes in the same layer are evenly spaced in a circle at that layer's radius.
    Re-spacing is automatic: adding new nodes adjusts the angles for all peers.
    """
    # Group nodes by layer
    by_layer: dict[int, list[str]] = defaultdict(list)
    for node_id, attrs in G.nodes(data=True):
        layer = attrs.get("layer", -1)
        by_layer[layer].append(node_id)

    positions = {}
    for layer, node_ids in by_layer.items():
        r = LAYER_RADIUS.get(layer, 10)
        z = LAYER_Z.get(layer, layer * 2.5)
        n = len(node_ids)

        if r == 0 or n == 1:
            # Core node or single node at this layer — place at origin of its ring
            for i, node_id in enumerate(node_ids):
                angle = (2 * math.pi * i / max(n, 1))
                positions[node_id] = (
                    round(r * math.cos(angle), 4),
                    round(r * math.sin(angle), 4),
                    round(z, 4),
                )
        else:
            for i, node_id in enumerate(node_ids):
                angle = 2 * math.pi * i / n
                positions[node_id] = (
                    round(r * math.cos(angle), 4),
                    round(r * math.sin(angle), 4),
                    round(z, 4),
                )

    return positions
