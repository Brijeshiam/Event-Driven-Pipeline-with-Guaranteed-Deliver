import os
import sys
import pytest
import networkx as nx

# Ensure the visualization module is in sys.path so its internal imports work
sys.path.insert(0, os.path.abspath('visualization'))

from visualization.graph_builder import build_graph

def test_build_graph_static_baseline():
    """Test graph building using only the static baseline (live_data=None)."""
    G = build_graph(None)
    
    # 1. No duplicates check (NetworkX enforces this, but let's verify count logic)
    assert G.number_of_nodes() > 10, "Should have loaded static baseline nodes"
    
    # 2. Verify exact app-service nodes exist (dedup check proxy)
    assert G.has_node("job-worker")
    assert G.has_node("outbox-publisher")
    assert G.has_node("job-submission")
    
    # 3. Verify orphan flags correctly applied
    # Since STATIC_LAYER_A_EDGES binds jobs.main.queue, it shouldn't be orphaned.
    main_q = G.nodes.get("jobs.main.queue", {})
    assert not main_q.get("danger", False), "Main queue should not be flagged as orphaned"
    
    # 4. Verify weakly connected components sanity (though static might be fragmented if some edges are missing)
    components = list(nx.weakly_connected_components(G))
    assert len(components) <= 5, f"Expected small fragmentation, got {len(components)}"

def test_build_graph_with_live_data():
    """Test graph building with simulated live data enrichment."""
    simulated_live_data = {
        "nodes": [
            {"id": "jobs.main.queue", "type": "queue", "messages": 42},
            {"id": "new.discovered.queue", "type": "queue", "messages": 0},
            {"id": "jobs.dlq", "type": "queue", "messages": 5}
        ],
        "edges": [],
        "live_enrichment": {
            "job-worker": {"live_connected": True}
        }
    }
    
    G = build_graph(simulated_live_data)
    
    # 1. Update in-place check
    assert G.nodes["jobs.main.queue"]["messages"] == 42
    
    # 2. New node added
    assert G.has_node("new.discovered.queue")
    
    # 3. Orphan check on new node (has 0 bindings)
    assert G.nodes["new.discovered.queue"].get("danger", False) == True
    assert G.nodes["new.discovered.queue"].get("danger_reason") == "Orphaned Queue (No Bindings)"
    
    # 4. DLQ backlog check
    assert G.nodes["jobs.dlq"].get("danger", False) == True
    assert "DLQ Backlog" in G.nodes["jobs.dlq"].get("danger_reason", "")
    
    # 5. Live enrichment check
    assert G.nodes["job-worker"].get("live_connected") == True
