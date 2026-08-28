"""
galaxy_viz.py
-------------
Main entry point for the RabbitMQ Galaxy Visualization.

Default mode: starts a Flask server at http://localhost:8050 with a live
Refresh button that re-fetches topology without re-running this script.

Usage:
  python galaxy_viz.py                          # server mode (default)
  python galaxy_viz.py --topology static        # skip live fetch
  python galaxy_viz.py --topology live          # fail loudly if RabbitMQ down
  python galaxy_viz.py --no-server              # write galaxy.html, no server
  python galaxy_viz.py --port 9000              # custom port
  python galaxy_viz.py --particles 20 --stars 300  # performance tuning
"""

import argparse
import logging
import sys
import webbrowser
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)

THIS_DIR = Path(__file__).parent


def _build_galaxy_html(topology_mode: str, animated: bool,
                       n_particles: int, n_frames: int, n_stars: int,
                       server_mode: bool) -> str:
    """
    Build galaxy.html using the new renderer which produces a self-contained
    Canvas-based HTML file with zero external JS dependencies.
    """
    from topology_fetcher import fetch_live_topology, build_live_graph_data
    from graph_builder    import build_graph
    from layout_engine    import compute_positions
    from renderer         import _generate_html, _serialize_graph

    live_data = None
    mode      = "static"

    if topology_mode != "static":
        try:
            raw       = fetch_live_topology()
            live_data = build_live_graph_data(raw)
            mode      = "live"
            logger.info(f"Live topology fetched: "
                        f"{len(live_data['nodes'])} nodes, {len(live_data['edges'])} edges")
        except SystemExit:
            raise
        except Exception as e:
            if topology_mode == "live":
                logger.error(str(e))
                logger.error("--topology live requires RabbitMQ to be reachable. Exiting.")
                sys.exit(1)
            logger.warning(f"[WARN] RabbitMQ unreachable — using static baseline topology")
            logger.warning(f"       Reason: {e}")

    G         = build_graph(live_data)
    positions = compute_positions(G)
    graph_data = _serialize_graph(G, positions)

    output_path = str(THIS_DIR / "galaxy.html")
    html = _generate_html(graph_data, animated, server_mode=server_mode, mode=mode)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    logger.info(f"Galaxy written to {output_path} [{mode}]")
    return output_path


def main():
    parser = argparse.ArgumentParser(description="RabbitMQ Galaxy Visualization")
    parser.add_argument("--topology",   choices=["auto", "live", "static"], default="auto",
                        help="auto=live with static fallback, live=fail loudly, static=no fetch")
    parser.add_argument("--mode",       choices=["interactive", "animated"],  default="interactive",
                        help="animated adds particle message-flow streams")
    parser.add_argument("--no-server",  action="store_true",
                        help="write galaxy.html only, do not start the server")
    parser.add_argument("--port",       type=int, default=8050)
    parser.add_argument("--particles",  type=int, default=30)
    parser.add_argument("--frames",     type=int, default=60)
    parser.add_argument("--stars",      type=int, default=500)
    args = parser.parse_args()

    animated    = (args.mode == "animated")
    server_mode = not args.no_server

    output_path = _build_galaxy_html(
        topology_mode=args.topology,
        animated=animated,
        n_particles=args.particles,
        n_frames=args.frames,
        n_stars=args.stars,
        server_mode=server_mode,
    )

    if args.no_server:
        print(f"\n  [OK] Static galaxy written to: {output_path}")
        print(f"       Open it in your browser.\n")
        return

    webbrowser.open(f"http://localhost:{args.port}")

    import server
    server.run(
        port=args.port,
        topology_mode=args.topology,
        animated=animated,
        n_particles=args.particles,
        n_frames=args.frames,
        n_stars=args.stars,
    )


if __name__ == "__main__":
    main()
