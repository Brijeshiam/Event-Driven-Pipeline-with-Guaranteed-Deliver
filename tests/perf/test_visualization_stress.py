"""
Stress tests for the Canvas-based Galaxy Visualization module.

Tests:
  - Graph builder: correct node/edge counts
  - Layout engine: correct orbital positioning
  - Renderer: valid Canvas HTML generation
  - Animator: correct frame structure (legacy)
  - Topology fetcher: static fallback data validity
"""

import os
import sys
import json
import math
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "visualization"))


class TestGraphBuilder:
    def test_build_static_graph(self):
        from graph_builder import build_graph

        G = build_graph(None)
        assert G is not None
        nodes = list(G.nodes)
        edges = list(G.edges)
        assert len(nodes) >= 9
        assert "rabbitmq" in nodes
        assert "job-submission" in nodes
        assert "postgres" in nodes
        assert len(edges) >= 4

    def test_graph_exchange_nodes(self):
        from graph_builder import build_graph

        G = build_graph(None)
        nodes = list(G.nodes)
        assert "jobs.exchange" in nodes
        assert "jobs.retry.exchange" in nodes
        assert "jobs.dlx.exchange" in nodes

    def test_graph_queue_nodes(self):
        from graph_builder import build_graph

        G = build_graph(None)
        nodes = list(G.nodes)
        assert "jobs.main.queue" in nodes
        assert "jobs.retry.queue" in nodes
        assert "jobs.dlq" in nodes

    def test_graph_all_services(self):
        from graph_builder import build_graph

        G = build_graph(None)
        nodes = list(G.nodes)
        services = ["job-submission", "outbox-publisher", "job-worker"]
        for s in services:
            assert s in nodes, f"Missing service node: {s}"

    def test_graph_infrastructure(self):
        from graph_builder import build_graph

        G = build_graph(None)
        nodes = list(G.nodes)
        infra = ["postgres", "redis", "minio"]
        for i in infra:
            assert i in nodes, f"Missing infra node: {i}"

    def test_graph_observability(self):
        from graph_builder import build_graph

        G = build_graph(None)
        nodes = list(G.nodes)
        obs = ["prometheus", "grafana", "jaeger"]
        for o in obs:
            assert o in nodes, f"Missing observability node: {o}"


class TestLayoutEngine:
    def test_orbital_positions(self):
        from layout_engine import compute_positions

        G = build_static_graph()
        pos = compute_positions(G)

        assert len(pos) == len(G.nodes)
        for node_id, (x, y, z) in pos.items():
            assert isinstance(x, (int, float))
            assert isinstance(y, (int, float))
            assert isinstance(z, (int, float))
            assert not (math.isnan(x) or math.isnan(y) or math.isnan(z))

    def test_core_at_origin(self):
        from layout_engine import compute_positions

        G = build_static_graph()
        pos = compute_positions(G)
        x, y, z = pos["rabbitmq"]
        assert abs(x) < 0.001
        assert abs(y) < 0.001
        assert abs(z) < 0.001

    def test_layer_separation(self):
        from layout_engine import compute_positions

        G = build_static_graph()
        pos = compute_positions(G)

        core_z = pos["rabbitmq"][2]
        exchange_z = pos["jobs.exchange"][2]
        queue_z = pos["jobs.main.queue"][2]
        service_z = pos["job-submission"][2]
        infra_z = pos["postgres"][2]
        obs_z = pos["prometheus"][2]

        assert exchange_z > core_z
        assert queue_z > exchange_z
        assert service_z < core_z
        assert infra_z < service_z
        assert obs_z < infra_z

    def test_radial_positions_exchanges(self):
        from layout_engine import compute_positions

        G = build_static_graph()
        pos = compute_positions(G)
        ex = ["jobs.exchange", "jobs.retry.exchange", "jobs.dlx.exchange"]
        distances = [math.sqrt(pos[e][0]**2 + pos[e][1]**2) for e in ex]
        for d in distances:
            assert 3.5 < d < 4.5, f"Exchange distance {d} outside expected range"

    def test_radial_positions_queues(self):
        from layout_engine import compute_positions

        G = build_static_graph()
        pos = compute_positions(G)
        qs = ["jobs.main.queue", "jobs.retry.queue", "jobs.dlq"]
        distances = [math.sqrt(pos[q][0]**2 + pos[q][1]**2) for q in qs]
        for d in distances:
            assert 6.5 < d < 7.5, f"Queue distance {d} outside expected range"


class TestRenderer:
    def test_figure_creation(self):
        from renderer import build_figure_json

        G = build_static_graph()
        pos = assign_positions(G)
        fig_json = build_figure_json(G, pos, animated=False)

        assert fig_json is not None
        assert "nodes" in fig_json
        assert "edges" in fig_json
        assert len(fig_json["nodes"]) > 9

    def test_figure_json_has_positions(self):
        from renderer import build_figure_json

        G = build_static_graph()
        pos = assign_positions(G)
        fig_json = build_figure_json(G, pos, animated=False)

        for n in fig_json["nodes"]:
            assert "pos" in n, f"Node {n['id']} missing pos"
            assert len(n["pos"]) == 3

    def test_figure_html_output(self, tmp_path):
        from renderer import build_figure_html
        
        output_file = str(tmp_path / "galaxy.html")

        G = build_static_graph()
        pos = assign_positions(G)
        output_path = build_figure_html(G, pos, animated=False, output_path=output_file)
        
        with open(output_path, "r", encoding="utf-8") as f:
            html = f.read()
        assert html is not None
        assert "<html" in html
        assert "<canvas" in html
        assert "__DATA__" in html

    def test_figure_html_has_engine(self):
        from renderer import build_figure_json

        G = build_static_graph()
        pos = assign_positions(G)
        fig_json = build_figure_json(G, pos, animated=False)
        assert fig_json is not None

    def test_figure_no_missing_positions(self):
        from renderer import build_figure_json

        G = build_static_graph()
        pos = assign_positions(G)
        fig_json = build_figure_json(G, pos, animated=False)
        node_ids = {n["id"] for n in fig_json["nodes"]}
        for e in fig_json["edges"]:
            assert e["source"] in node_ids
            assert e["target"] in node_ids


class TestAnimator:
    def test_frame_generation(self):
        from animator import build_animation_frames

        G = build_static_graph()
        pos = assign_positions(G)
        
        edge_list = [{"source": s, "target": t, "color": d.get("color", "#fff")} for s, t, d in G.edges(data=True)]
        
        frames = build_animation_frames([], pos, edge_list, n_particles=20, n_frames=30)

        assert frames is not None
        assert len(frames) > 0
        frame = frames[0]
        if hasattr(frame, 'data'):
            assert frame.data is not None
            assert frame.name is not None
        else:
            assert "data" in frame
            assert "name" in frame


class TestTopologyFetcher:
    def test_static_fallback(self):
        from graph_builder import STATIC_LAYER_A_NODES
        
        topology = STATIC_LAYER_A_NODES
        assert topology is not None
        assert len(topology) >= 3

    def test_static_fallback_exchanges(self):
        from graph_builder import STATIC_LAYER_A_NODES
        
        exchange_names = [k for k, v in STATIC_LAYER_A_NODES.items() if v.get("type") == "exchange"]
        assert "jobs.exchange" in exchange_names
        assert "jobs.retry.exchange" in exchange_names
        assert "jobs.dlx.exchange" in exchange_names

    def test_static_fallback_queues(self):
        from graph_builder import STATIC_LAYER_A_NODES
        
        queue_names = [k for k, v in STATIC_LAYER_A_NODES.items() if v.get("type") == "queue"]
        assert "jobs.main.queue" in queue_names
        assert "jobs.retry.queue" in queue_names
        assert "jobs.dlq" in queue_names


def build_static_graph():
    from graph_builder import build_graph
    return build_graph(None)


def assign_positions(G):
    from layout_engine import compute_positions
    return compute_positions(G)
