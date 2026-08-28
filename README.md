# 🚀 Event-Driven Pipeline with Guaranteed Delivery

> A production-grade, event-driven AI job processing system built on the **Transactional Outbox Pattern** for zero-message-loss guaranteed delivery.

---

## Architecture Overview

```
[Web Client (React)] → [Kong API Gateway] → [Job Submission Service (Node.js)]
                                                      │
                                          ┌───────────▼────────────┐
                                          │  PostgreSQL (Atomic TX) │
                                          │  ├── jobs table          │
                                          │  └── outbox table        │
                                          └───────────┬────────────┘
                                                      │ poll & advisory lock
                                          ┌───────────▼────────────┐
                                          │   Outbox Publisher      │
                                          │   (Leader Election)     │
                                          └───────────┬────────────┘
                                                      │ Publisher Confirms
                                          ┌───────────▼────────────┐
                                          │  RabbitMQ (Quorum)      │
                                          │  ├── Main Queue          │
                                          │  ├── Retry Queue (TTL)   │
                                          │  └── Dead Letter Queue   │
                                          └───────────┬────────────┘
                                                      │ prefetch=1, manual ACK
                                          ┌───────────▼────────────┐
                                          │  Python Job Worker      │
                                          │  ├── Inbox Dedup         │
                                          │  ├── CAS Lock            │
                                          │  ├── Heartbeat           │
                                          │  ├── LangGraph AI        │
                                          │  └── Circuit Breaker     │
                                          └────────────────────────┘
```

---

## 🏗️ Layer Architecture

| Layer | Services | Tech |
|-------|----------|------|
| **Presentation** | Web Client, Replay Interface | React, Vite, Framer Motion |
| **Gateway** | API Gateway | Kong DB-less, Redis Rate Limiting |
| **Application** | Job Submission, Outbox Publisher | Node.js 20+, pg-pool, amqplib |
| **Messaging** | Main Queue, Retry Queue, DLQ | RabbitMQ 3.12+ Quorum Queues |
| **Processing** | Job Worker, AI Inference | Python 3.11+, LangGraph, PyBreaker |
| **Persistence** | Job DB, Object Storage | PostgreSQL 15+ HA, S3/MinIO |
| **Observability** | Monitoring, Logging, Tracing | Prometheus, Grafana, ELK, Jaeger |

---

## 🔒 Reliability Patterns

| Pattern | Where Implemented | Guarantee |
|---------|------------------|-----------|
| **Transactional Outbox** | `job-submission-service` | No message lost if broker is down |
| **Publisher Confirms** | `outbox-publisher` | Publisher knows message reached broker |
| **Advisory Lock (Leader Election)** | `outbox-publisher` | Only one publisher polls at a time |
| **Quorum Queues (Raft)** | RabbitMQ | Messages survive broker restarts |
| **Consumer Prefetch + Manual ACK** | `job-worker` | No message lost if worker crashes |
| **Inbox Deduplication** | `job-worker` | Exactly-once processing despite retries |
| **CAS Optimistic Locking** | `job-worker` | No two workers process the same job |
| **Heartbeat Lease Renewal** | `job-worker` | Dead worker's jobs get reclaimed |
| **Exponential Backoff Retry** | Retry Queue TTL | Transient failures self-heal |
| **Dead Letter Queue** | RabbitMQ DLX | Permanent failures isolated for review |
| **Circuit Breaker** | `job-worker` (PyBreaker) | AI API outages don't cascade |

---

## 🚀 Quick Start

### Prerequisites
- Docker Desktop
- Node.js 20+
- Python 3.11+

### 1. Clone & Configure
```bash
cp .env.example .env
# Edit .env — add your OPENAI_API_KEY and ANTHROPIC_API_KEY
```

### 2. Start Full Stack
```bash
docker-compose up -d
```

This starts: PostgreSQL, RabbitMQ, Redis, MinIO, Kong, Job Worker (x2), Outbox Publisher, Prometheus, Grafana, Jaeger, ELK Stack.

### 3. Run Frontends Locally (Dev)
```bash
# Terminal 1 — Web Client
cd frontend/web-client
npm run dev
# → http://localhost:3000

# Terminal 2 — Replay Interface
cd frontend/replay-interface
npm run dev
# → http://localhost:3002
```

### 4. Run Backend Services Locally (Dev)
```bash
# Terminal 3 — Job Submission Service
cd services/job-submission-service
npm run dev
# → http://localhost:3001

# Terminal 4 — Outbox Publisher
cd services/outbox-publisher
npm run dev

# Terminal 5 — Job Worker
cd services/job-worker
python src/main.py
```

---

## 📊 Service URLs

| Service | URL | Credentials |
|---------|-----|-------------|
| **Web Client** | http://localhost:3000 | — |
| **DLQ Replay Console** | http://localhost:3002 | — |
| **Job API (via Kong)** | http://localhost:8000/api/jobs | — |
| **RabbitMQ Management** | http://localhost:15672 | rabbit / rabbit_secret |
| **Grafana** | http://localhost:3003 | admin / grafana_secret |
| **Jaeger UI** | http://localhost:16686 | — |
| **Kibana** | http://localhost:5601 | — |
| **MinIO Console** | http://localhost:9001 | minio_admin / minio_secret123 |
| **Prometheus** | http://localhost:9090 | — |

---

## 📨 Submit a Job (cURL)

```bash
curl -X POST http://localhost:8000/api/jobs \
  -H "Content-Type: application/json" \
  -d '{
    "type": "TEXT_SUMMARIZATION",
    "payload": {
      "text": "The Transactional Outbox Pattern ensures that when a service writes to its local database, a corresponding message is atomically persisted in an outbox table. A separate publisher process polls this table and publishes to the message broker."
    },
    "priority": 8,
    "maxRetries": 3
  }'
```

### Check Status
```bash
curl http://localhost:8000/api/jobs/{jobId}/status
```

---

## 🗄️ Database Schema

```sql
jobs          — State machine (PENDING→QUEUED→PROCESSING→COMPLETED/FAILED/DEAD)
outbox        — Transactional outbox for reliable MQ publishing
inbox         — Deduplication table (7-day TTL)
job_audit_log — Immutable audit trail for all state transitions
```

---

## 🔁 Retry & DLQ Flow

```
Worker fails (transient) → NACK → Retry Queue (TTL 30s) → Main Queue → retry attempt N+1
Worker fails (max retries) → NACK → DLQ → Operator inspects → Manual Replay (original Job ID preserved)
Worker fails (permanent) → NACK → DLQ directly
```

---

## 🤖 Supported Job Types

| Type | AI Model | Description |
|------|----------|-------------|
| `TEXT_SUMMARIZATION` | GPT-4o-mini | Summarize long text |
| `CODE_REVIEW` | Claude-3-Haiku | Review code for bugs/security |
| `IMAGE_ANALYSIS` | GPT-4o Vision | Analyze and describe images |
| `DATA_EXTRACTION` | GPT-4o-mini | Extract structured data from text |
| `GENERIC_JOB` | — | Custom processing |

---

## 📁 Project Structure

```
├── services/
│   ├── job-submission-service/   # Node.js — REST API + Transactional Outbox
│   ├── outbox-publisher/         # Node.js — DB poller + RabbitMQ publisher
│   └── job-worker/               # Python — Consumer + LangGraph AI workflow
├── frontend/
│   ├── web-client/               # React — Job submission & status tracking
│   └── replay-interface/         # React — DLQ inspection & manual replay
├── infrastructure/
│   ├── postgres/init.sql         # Schema: jobs, outbox, inbox, audit
│   ├── rabbitmq/definitions.json # Queue topology: main, retry, DLQ
│   ├── kong/kong.yaml            # API Gateway DB-less config
│   ├── prometheus/               # Metrics scrape config
│   ├── grafana/                  # Dashboards & provisioning
│   └── logstash/                 # Log pipeline
├── docker-compose.yml            # Full local stack
├── .env.example                  # Environment variable template
└── README.md
```
