"""Prometheus metrics for Job Worker."""

import http.server
import threading
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST

jobs_processed_counter = Counter(
    "worker_jobs_processed_total",
    "Total jobs processed by worker",
    ["status"],
)

jobs_processing_duration = Histogram(
    "worker_job_processing_duration_seconds",
    "Duration of job processing",
    buckets=[1, 5, 10, 30, 60, 120, 300],
)

jobs_duplicates_counter = Counter(
    "worker_duplicate_messages_total",
    "Duplicate messages detected by inbox deduplication",
)

jobs_retry_counter = Counter(
    "worker_jobs_retried_total",
    "Jobs routed to retry queue",
    ["retry_count"],
)

jobs_dlq_counter = Counter(
    "worker_jobs_dlq_total",
    "Jobs routed to DLQ",
    ["reason"],
)

active_jobs_gauge = Gauge(
    "worker_active_jobs",
    "Number of jobs currently being processed",
)


def start_metrics_server(port: int = 8001):
    class MetricsHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/metrics":
                output = generate_latest()
                self.send_response(200)
                self.send_header("Content-Type", CONTENT_TYPE_LATEST)
                self.end_headers()
                self.wfile.write(output)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format, *args):
            pass  # Suppress access logs

    server = http.server.HTTPServer(("0.0.0.0", port), MetricsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"Metrics server started on port {port}")
