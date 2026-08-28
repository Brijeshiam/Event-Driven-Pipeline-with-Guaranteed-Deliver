'use strict';

const client = require('prom-client');
const http = require('http');

const register = new client.Registry();
client.collectDefaultMetrics({ register });

const metrics = {
  messagesPublished: new client.Counter({
    name: 'outbox_messages_published_total',
    help: 'Total outbox messages published to RabbitMQ',
    labelNames: ['status'],
    registers: [register],
  }),
  pollDuration: new client.Histogram({
    name: 'outbox_poll_duration_seconds',
    help: 'Duration of outbox poll cycles',
    buckets: [0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1],
    registers: [register],
  }),
  leadershipGauge: new client.Gauge({
    name: 'outbox_publisher_is_leader',
    help: '1 if this instance is the active publisher leader',
    registers: [register],
  }),
};

function startMetricsServer(port = 3004) {
  http.createServer(async (req, res) => {
    if (req.url === '/metrics') {
      res.setHeader('Content-Type', register.contentType);
      res.end(await register.metrics());
    } else {
      res.writeHead(404);
      res.end();
    }
  }).listen(port, () => {
    console.log(`Metrics server listening on port ${port}`);
  });
}

module.exports = { metrics, register, startMetricsServer };
