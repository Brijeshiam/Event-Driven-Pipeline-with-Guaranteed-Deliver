'use strict';

const client = require('prom-client');
const express = require('express');

const Registry = client.Registry;
const register = new Registry();
client.collectDefaultMetrics({ register });

// ── Custom Metrics ────────────────────────────────────────────────────────

const jobSubmittedCounter = new client.Counter({
  name: 'jobs_submitted_total',
  help: 'Total number of jobs submitted',
  labelNames: ['type', 'status'],
  registers: [register],
});

const jobSubmissionDuration = new client.Histogram({
  name: 'job_submission_duration_seconds',
  help: 'Duration of job submission operations',
  labelNames: ['status', 'type'],
  buckets: [0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5],
  registers: [register],
});

const activeConnections = new client.Gauge({
  name: 'db_active_connections',
  help: 'Number of active DB connections in pool',
  registers: [register],
});

const outboxPendingGauge = new client.Gauge({
  name: 'outbox_pending_messages',
  help: 'Number of pending outbox messages',
  registers: [register],
});

function initMetrics() {
  // These can be populated periodically by querying the DB
  // For now they're available for external setting
}

function metricsMiddleware() {
  const router = express.Router();
  router.get('/metrics', async (req, res) => {
    res.set('Content-Type', register.contentType);
    res.end(await register.metrics());
  });
  return router;
}

module.exports = {
  register,
  jobSubmittedCounter,
  jobSubmissionDuration,
  activeConnections,
  outboxPendingGauge,
  initMetrics,
  metricsMiddleware,
};
