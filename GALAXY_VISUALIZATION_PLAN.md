# 3D Galaxy Visualization — Implementation Plan

## Project Analysis Summary

Your project is an **Event-Driven Pipeline with Guaranteed Delivery** built on the **Transactional Outbox Pattern**. It contains **15+ components** connected through a complex event-driven architecture:

```
[Web Client:3000] → [Job Submission:3001] ──→ [PostgreSQL:5432]
                         │                          │
                    Atomic TX (jobs+outbox)    Polls every 1s
                         │                          │
                         └──→ [Outbox Publisher:3004]──→ [RabbitMQ Core:5672]
                                                              │
                                                     ┌────────┴────────┐
                                                     │  jobs.exchange  │
                                                     │  (direct)       │
                                                     │  job.created    │
                                                     └───────┬────────┘
                                                             │
                                                    ┌────────▼────────┐
                                                    │ jobs.main.queue  │──→ [Job Worker:8001]──→ [PostgreSQL]
                                                    │ (quorum, DLX)    │        │                    │
                                                    └────────┬────────┘    Inbox/CAS/Heartbeat     │
                                                             │ retry (3x)                          │
                                                    ┌────────▼────────┐                            │
                                                    │ jobs.retry.queue│ ◄──┐                       │
                                                    │ (TTL 30s → main)│    │                       │
                                                    └─────────────────┘    │                       │
                                                             │            │                       │
                                                    ┌────────▼────────┐    │                       │
                                                    │   jobs.dlq      │    │                       │
                                                    │ (dead letters)  │    │                       │
                                                    └─────────────────┘    │                       │
                                                             │            │                       │
                                                    [Replay Interface:3002] ┘                       │
                                                                                                    │
              [MinIO:9000] ◄── Large payloads ──── [Job Submission]                                │
              [Redis:6379] ◄── (configured) ────── [Job Submission]                                │
                OpenAI/Anthropic API ◄───────────── [Job Worker]                                   │
              [Prometheus:9090] ◄── metrics from ALL services ──────────────────────────────────────┘
              [Grafana:3003]   ◄── queries Prometheus
              [Jaeger:16686]   ◄── traces from Job Submission
```

---

## RabbitMQ Topology (Cluster Core)

The RabbitMQ setup forms the **galactic core** with 3 exchanges, 3 queues, and 6 bindings:

```
                    ┌─────────────────────────┐
                    │    jobs.exchange         │ (direct)
                    │    The Exchange Star     │
                    └────────────┬────────────┘
                                 │ routing_key: 'job.created'
                                 ▼
                    ┌─────────────────────────┐ ──→ Max retries exceeded
                    │  jobs.main.queue         │ ──────────────────┐
                    │  The Main Planet         │ (quorum, DLX)     │
                    └────────────┬────────────┘                   │
                                 │ prefetch=1, manual ACK         │
                                 ▼                                ▼
                    ┌─────────────────────────┐     ┌─────────────────────────┐
                    │    Job Worker            │     │    jobs.dlq             │
                    │    AI Forge Planet      │     │    Death Planet         │
                    └────────────┬────────────┘     └─────────────────────────┘
                                 │ on failure (< 3)              ▲
                                 ▼                               │
                    ┌─────────────────────────┐                 │
                    │  jobs.retry.exchange     │                 │
                    │  The Pulsar             │                 │
                    └────────────┬────────────┘                 │
                                 │ routing_key: 'job.retry'      │
                                 ▼                               │
                    ┌─────────────────────────┐                 │
                    │  jobs.retry.queue        │─────────────────┘
                    │  The Ice Planet         │ TTL 30s → redirect to main
                    │  (TTL 30s → jobs.exchange)│
                    └─────────────────────────┘
```

---

## Galaxy Concept — Astrophysical Mapping

| Pipeline Component | Galaxy Metaphor | Color | Size | Z-Layer |
|---|---|---|---|---|
| **RabbitMQ** | Galactic Core / Black Hole | `#FF4757` (red) | 60 | 0 |
| **jobs.exchange** | Inner Star (Blue Giant) | `#45AAF2` (teal) | 35 | +1 |
| **jobs.retry.exchange** | Inner Star (Yellow Pulsar) | `#FFA502` (orange) | 30 | +1 |
| **jobs.dlx.exchange** | Inner Star (White Dwarf) | `#2ED573` (green) | 30 | +1 |
| **jobs.main.queue** | Gas Giant Planet | `#FF6B81` (coral) | 45 | +2 |
| **jobs.retry.queue** | Ice Planet | `#FECA57` (gold) | 35 | +2 |
| **jobs.dlq** | Dark Graveyard Planet | `#7BED9F` (mint) | 30 | +2 |
| **Job Submission** | Outer City Planet | `#A29BFE` (lavender) | 40 | -1 |
| **Outbox Publisher** | Factory Moon | `#74B9FF` (blue) | 35 | -1 |
| **Job Worker** | AI Forge Planet | `#FD79A8` (pink) | 40 | -1 |
| **PostgreSQL** | Distant Blue Sun | `#00B894` (green) | 50 | -2 |
| **Redis** | Orange Dwarf Star | `#E17055` (orange) | 30 | -2 |
| **MinIO** | Turquoise Storage Star | `#0984E3` (blue) | 30 | -2 |
| **Prometheus** | Observation Nebula | `#636E72` (gray) | 25 | -3 |
| **Grafana** | Nebula Dashboard | `#FDCB6E` (gold) | 25 | -3 |
| **Jaeger** | Trace Nebula | `#6C5CE7` (purple) | 25 | -3 |

---

## Edge Definitions (Message Flows)

| Source | Target | Label | Style | Color | Width |
|---|---|---|---|---|---|
| `job-submission` | `postgres` | Atomic TX (jobs + outbox) | solid | `#A29BFE` | 3 |
| `job-submission` | `minio` | Payload Offload (>64KB) | dash | `#0984E3` | 2 |
| `outbox-publisher` | `postgres` | Poll outbox (1s interval) | solid | `#74B9FF` | 3 |
| `outbox-publisher` | `rabbitmq` | Publisher Confirms | solid | `#FF4757` | 4 |
| `rabbitmq` | `jobs.exchange` | Direct Binding | solid | `#FF4757` | 3 |
| `jobs.exchange` | `jobs.main.queue` | routing: `job.created` | solid | `#45AAF2` | 4 |
| `jobs.retry.exchange` | `jobs.retry.queue` | routing: `job.retry` | solid | `#FFA502` | 3 |
| `jobs.dlx.exchange` | `jobs.dlq` | routing: `jobs.failed` | solid | `#2ED573` | 3 |
| `jobs.main.queue` | `job-worker` | Consume (prefetch=1) | solid | `#FD79A8` | 4 |
| `job-worker` | `postgres` | Inbox / CAS / Heartbeat | solid | `#00B894` | 3 |
| `rabbitmq` | `outbox-publisher` | Connection | dashdot | `#FF4757` | 2 |
| `jobs.retry.queue` | `jobs.main.queue` | TTL 30s → Retry Loop | dash | `#FECA57` | 3 |
| `jobs.main.queue` | `jobs.dlq` | Max Retries (>3) → Death | dash | `#7BED9F` | 3 |
| `job-worker` | `jobs.retry.exchange` | Publish Retry | dash | `#FFA502` | 2 |
| `job-worker` | `jobs.dlx.exchange` | Publish DLQ | dash | `#2ED573` | 2 |

---

## File Structure

```
visualization/
├── requirements.txt              # plotly, networkx, numpy
├── galaxy_viz.py                 # Main entry point (CLI args)
├── graph_builder.py              # Build NetworkX DiGraph from topology
├── layout_engine.py              # 3D orbital coordinate system
├── renderer.py                   # Plotly interactive 3D rendering
└── animator.py                   # Particle system for message flow
```

---

## Implementation Details

### Phase 1: graph_builder.py (~60 lines)

```python
import networkx as nx

NODES = {
    'rabbitmq':           {'label': 'RabbitMQ',          'type': 'core',     'color': '#FF4757', 'size': 60, 'layer': 0,  'desc': 'Galactic Core — Message Broker'},
    'jobs.exchange':      {'label': 'Jobs Exchange',     'type': 'exchange', 'color': '#45AAF2', 'size': 35, 'layer': 1,  'desc': 'Inner Star — Job Created Events'},
    'jobs.retry.exchange':{'label': 'Retry Exchange',    'type': 'exchange', 'color': '#FFA502', 'size': 30, 'layer': 1,  'desc': 'Yellow Pulsar — Retry Events'},
    'jobs.dlx.exchange':  {'label': 'DLX Exchange',      'type': 'exchange', 'color': '#2ED573', 'size': 30, 'layer': 1,  'desc': 'White Dwarf — Dead Letter Events'},
    'jobs.main.queue':    {'label': 'Main Queue',        'type': 'queue',    'color': '#FF6B81', 'size': 45, 'layer': 2,  'desc': 'Gas Giant — Primary Job Queue'},
    'jobs.retry.queue':   {'label': 'Retry Queue',       'type': 'queue',    'color': '#FECA57', 'size': 35, 'layer': 2,  'desc': 'Ice Planet — Retry Queue (TTL 30s)'},
    'jobs.dlq':           {'label': 'Dead Letter Queue', 'type': 'queue',    'color': '#7BED9F', 'size': 30, 'layer': 2,  'desc': 'Dark Planet — Failed Jobs Graveyard'},
    'job-submission':     {'label': 'Job Submission',    'type': 'service',  'color': '#A29BFE', 'size': 40, 'layer': -1, 'desc': 'City Planet — REST API'},
    'outbox-publisher':   {'label': 'Outbox Publisher',  'type': 'service',  'color': '#74B9FF', 'size': 35, 'layer': -1, 'desc': 'Factory Moon — Outbox Poller'},
    'job-worker':         {'label': 'Job Worker',        'type': 'service',  'color': '#FD79A8', 'size': 40, 'layer': -1, 'desc': 'AI Forge — LangGraph Processor'},
    'postgres':           {'label': 'PostgreSQL',        'type': 'infra',    'color': '#00B894', 'size': 50, 'layer': -2, 'desc': 'Blue Sun — Primary Database'},
    'redis':              {'label': 'Redis',             'type': 'infra',    'color': '#E17055', 'size': 30, 'layer': -2, 'desc': 'Orange Dwarf — Cache'},
    'minio':              {'label': 'MinIO',             'type': 'infra',    'color': '#0984E3', 'size': 30, 'layer': -2, 'desc': 'Turquoise Star — Object Storage'},
    'prometheus':         {'label': 'Prometheus',        'type': 'obs',      'color': '#636E72', 'size': 25, 'layer': -3, 'desc': 'Observation Nebula — Metrics'},
    'grafana':            {'label': 'Grafana',           'type': 'obs',      'color': '#FDCB6E', 'size': 25, 'layer': -3, 'desc': 'Dashboard Nebula — Visualization'},
    'jaeger':             {'label': 'Jaeger',            'type': 'obs',      'color': '#6C5CE7', 'size': 25, 'layer': -3, 'desc': 'Trace Nebula — Distributed Tracing'},
}

EDGES = [
    ('job-submission', 'postgres',       'Atomic TX (jobs+outbox)', 'solid', '#A29BFE', 3),
    ('job-submission', 'minio',           'Large Payload Offload',  'dash',  '#0984E3', 2),
    ('outbox-publisher', 'postgres',      'Poll Outbox (1s)',       'solid', '#74B9FF', 3),
    ('outbox-publisher', 'rabbitmq',      'Publisher Confirms',     'solid', '#FF4757', 4),
    ('rabbitmq', 'jobs.exchange',         'Direct Binding',         'solid', '#FF4757', 3),
    ('rabbitmq', 'outbox-publisher',      'Connection',             'dashdot','#FF4757', 2),
    ('jobs.exchange', 'jobs.main.queue',  'routing: job.created',   'solid', '#45AAF2', 4),
    ('jobs.retry.exchange', 'jobs.retry.queue', 'routing: job.retry', 'solid', '#FFA502', 3),
    ('jobs.dlx.exchange', 'jobs.dlq',     'routing: jobs.failed',   'solid', '#2ED573', 3),
    ('jobs.main.queue', 'job-worker',     'Consume (prefetch=1)',   'solid', '#FD79A8', 4),
    ('job-worker', 'postgres',            'Inbox / CAS / Heartbeat','solid', '#00B894', 3),
    ('job-worker', 'jobs.retry.exchange', 'Publish Retry',          'dash',  '#FFA502', 2),
    ('job-worker', 'jobs.dlx.exchange',   'Publish DLQ',            'dash',  '#2ED573', 2),
    ('jobs.retry.queue', 'jobs.main.queue', 'TTL 30s → Retry Loop','dash',  '#FECA57', 3),
    ('jobs.main.queue', 'jobs.dlq',       'Max Retries → Death',    'dash',  '#7BED9F', 3),
]

def build_pipeline_graph():
    G = nx.DiGraph()
    for node_id, attrs in NODES.items():
        G.add_node(node_id, **attrs)
    for src, tgt, label, style, color, width in EDGES:
        G.add_edge(src, tgt, label=label, style=style, color=color, width=width)
    return G
```

### Phase 2: layout_engine.py (~50 lines)

**Orbital Positioning Algorithm:**

```
Z-Axis (vertical):
  +2: ── Queues (outer orbit)
  +1: ── Exchanges (inner orbit)
   0: ── RabbitMQ Core (galaxy center)
  -1: ── Application Services
  -2: ── Infrastructure
  -3: ── Observability

Radii by layer:
  Core:       r=0
  Exchanges:  r=4
  Queues:     r=7
  Services:   r=5
  Infra:      r=8
  Obs:        r=10

Angles: nodes within same layer evenly spaced at 360°/N
```

### Phase 3: renderer.py (~150 lines)

**Plotly Figure Construction:**

| Element | Technique |
|---|---|
| Background | `paper_bgcolor='#0A0A2E'`, `scene.bgcolor='#0A0A2E'` |
| Star Field | 2000 random points, white, varied opacity 0.1-0.6, size 1-3 |
| Edges | `go.Scatter3d` mode='lines', 3-point bezier curves |
| Nodes | `go.Scatter3d` mode='markers+text', hover tooltips |
| Core Glow | Extra `go.Scatter3d` with large transparent marker |
| Camera | Default: eye=(1.5, 1.5, 0.5) for angled galaxy view |
| Buttons | Play/Pause animation, Reset Camera |

### Phase 4: animator.py (~120 lines)

**Particle System:**

```python
class Particle:
    def __init__(self, edge_key, positions):
        self.edge = edge_key        # (src, tgt)
        self.progress = random(0,1) # 0=source, 1=target
        self.speed = random(0.005, 0.02)
        self.color = edge_metadata[edge_key]['color']
        self.size = random(4, 8)

    def update(self):
        self.progress = (self.progress + self.speed) % 1.0

    def get_position(self, pos_map):
        # Bezier interpolation through midpoint
        src = pos_map[self.edge[0]]
        tgt = pos_map[self.edge[1]]
        mid = midpoint_offset(src, tgt)
        t = self.progress
        x = (1-t)**2*src[0] + 2*(1-t)*t*mid[0] + t**2*tgt[0]
        y = (1-t)**2*src[1] + 2*(1-t)*t*mid[1] + t**2*tgt[1]
        z = (1-t)**2*src[2] + 2*(1-t)*t*mid[2] + t**2*tgt[2]
        return (x, y, z)
```

### Phase 5: galaxy_viz.py (~60 lines)

**CLI:**

```
python galaxy_viz.py --output galaxy.html --mode animated --particles 40
```

**Modes:**
- `static` — Still image, no particles
- `interactive` — Static + controls (default)
- `animated` — Particles flowing + Play/Pause

---

## Four Message Flow Paths Visualized

### 1. Happy Path (Blue-Teal particles)
```
Job Submission → PostgreSQL → Outbox Publisher → RabbitMQ → Main Queue → Job Worker → PostgreSQL
```
6 hops, fastest particles, most common path

### 2. Retry Loop (Orange-Yellow particles)
```
Job Worker (fail) → Retry Exchange → Retry Queue (TTL 30s) → Main Queue → Job Worker
```
Circular orbital motion, slower particles

### 3. Dead Letter Path (Green particles)
```
Main Queue (delivery > 3) → DLX Exchange → DLQ
```
One-way outward, particles fade out, farthest orbit

### 4. Large Payload (Turquoise particles)
```
Job Submission → MinIO
```
Side-stream, dashed line, less frequent

---

## Usage

```bash
cd visualization
pip install -r requirements.txt

# Interactive 3D galaxy (default)
python galaxy_viz.py

# With animated particles
python galaxy_viz.py --mode animated

# Custom output file
python galaxy_viz.py --output my_galaxy.html

# More particles
python galaxy_viz.py --mode animated --particles 60
```

---

## Output

Opening `galaxy.html` in a browser shows:

- **3D galaxy** with 16 celestial bodies + star field background
- **Color-coded layers**: Core (red), Exchanges (blue/orange/green), Queues (coral/gold/mint), Services (lavender/blue/pink), Infra (green/orange/blue), Obs (gray/gold/purple)
- **Edges** as curved energy beams with labels on hover
- **Animated particles** flowing along message routes (in animated mode)
- **RabbitMQ core** with glow/pulse effect at galactic center
- **Orbit controls** — drag to rotate, scroll to zoom
- **Play/Pause** button for animation control
