"""
animator.py
-----------
Generates animated particle traces that flow along graph edges,
representing message movement through the pipeline.

Particle system:
- Each edge spawns 2-3 particles with randomized start offsets
- Particles move along a 3-point Bezier curve (source → midpoint → target)
- Animation frames are pre-computed and packed into Plotly go.Frame objects
- Defaults: 30 particles total, 60 frames (~2s loop)

Four message flow paths are color-coded:
  Happy Path  (blue-teal):  submission → DB → publisher → RabbitMQ → queue → worker
  Retry Loop  (orange):     worker → retry exchange → retry queue → main queue
  Dead Letter (green):      queue → DLX exchange → DLQ
  Large Payload (turquoise): job-submission → MinIO
"""

import math
import random
from typing import Any

import plotly.graph_objects as go
import numpy as np


def _bezier_point(t: float, p0, p1, p2) -> tuple[float, float, float]:
    """Quadratic Bezier interpolation between p0 → p1 (mid) → p2."""
    u = 1 - t
    x = u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0]
    y = u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]
    z = u * u * p0[2] + 2 * u * t * p1[2] + t * t * p2[2]
    return x, y, z


def _midpoint_offset(p0, p1, offset_scale: float = 0.3) -> tuple[float, float, float]:
    """Midpoint between p0 and p1, perturbed slightly to curve the Bezier arc."""
    mx = (p0[0] + p1[0]) / 2 + (p1[1] - p0[1]) * offset_scale
    my = (p0[1] + p1[1]) / 2 + (p0[0] - p1[0]) * offset_scale
    mz = (p0[2] + p1[2]) / 2
    return mx, my, mz


def build_animation_frames(
    edge_traces: list[go.Scatter3d],
    positions: dict[str, tuple],
    edges: list[dict],
    n_frames: int = 60,
    n_particles: int = 30,
) -> list[go.Frame]:
    """
    Pre-compute all animation frames.
    Returns a list of go.Frame objects ready for fig.frames.
    """
    if not edges or not positions:
        return []

    # Assign particles to edges (round-robin across all edges)
    particles = []
    per_edge = max(1, n_particles // max(len(edges), 1))
    for edge in edges:
        src_id = edge.get("source", "")
        tgt_id = edge.get("target", "")
        if src_id not in positions or tgt_id not in positions:
            continue
        p0 = positions[src_id]
        p2 = positions[tgt_id]
        p1 = _midpoint_offset(p0, p2)
        for _ in range(min(per_edge, 3)):  # max 3 particles per edge
            particles.append({
                "p0": p0, "p1": p1, "p2": p2,
                "color": edge.get("color", "#ffffff"),
                "progress": random.uniform(0, 1),
                "speed":    random.uniform(0.012, 0.025),
            })

    if not particles:
        return []

    frames = []
    for frame_idx in range(n_frames):
        px, py, pz, colors = [], [], [], []
        for p in particles:
            p["progress"] = (p["progress"] + p["speed"]) % 1.0
            x, y, z = _bezier_point(p["progress"], p["p0"], p["p1"], p["p2"])
            px.append(x)
            py.append(y)
            pz.append(z)
            colors.append(p["color"])

        particle_trace = go.Scatter3d(
            x=px, y=py, z=pz,
            mode="markers",
            marker=dict(size=5, color=colors, opacity=0.9),
            hoverinfo="skip",
            showlegend=False,
            name="particles",
        )
        frames.append(go.Frame(
            data=edge_traces + [particle_trace],
            name=str(frame_idx),
        ))

    return frames
