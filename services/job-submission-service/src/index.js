'use strict';

require('dotenv').config();
require('express-async-errors');

const express = require('express');
const helmet = require('helmet');
const cors = require('cors');
const compression = require('compression');

const { logger } = require('./utils/logger');
const { initTracing } = require('./tracing');
const { initMetrics, metricsMiddleware } = require('./metrics');
const { pool, testConnection } = require('./db/pool');
const jobRoutes = require('./routes/jobs');
const healthRoutes = require('./routes/health');
const { errorHandler } = require('./middleware/errorHandler');

// ─── Tracing (must be first) ──────────────────────────────────────────────
initTracing();

const app = express();
const PORT = process.env.PORT || 3001;

// ─── Security & Utility Middleware ───────────────────────────────────────
app.use(helmet());
app.use(cors({ origin: '*', methods: ['GET', 'POST', 'OPTIONS'] }));
app.use(compression());
app.use(express.json({ limit: '10mb' }));
app.use(express.urlencoded({ extended: true }));

// ─── Request logging middleware ──────────────────────────────────────────
app.use((req, res, next) => {
  const correlationId = req.headers['x-correlation-id'] || 'unknown';
  req.correlationId = correlationId;
  logger.info('Incoming request', {
    method: req.method,
    path: req.path,
    correlationId,
    ip: req.ip,
  });
  next();
});

// ─── Prometheus metrics scrape ────────────────────────────────────────────
app.use(metricsMiddleware());

// ─── Routes ──────────────────────────────────────────────────────────────
app.use('/health', healthRoutes);
app.use('/api/jobs', jobRoutes);

// ─── Global Error Handler ────────────────────────────────────────────────
app.use(errorHandler);

// ─── Start Server ────────────────────────────────────────────────────────
async function bootstrap() {
  try {
    await testConnection();
    logger.info('PostgreSQL connection pool ready');

    initMetrics();
    logger.info('Prometheus metrics initialized');

    app.listen(PORT, () => {
      logger.info(`Job Submission Service running on port ${PORT}`);
    });
  } catch (err) {
    logger.error('Failed to start service', { error: err.message });
    process.exit(1);
  }
}

bootstrap();

// ─── Graceful Shutdown ────────────────────────────────────────────────────
process.on('SIGTERM', async () => {
  logger.info('SIGTERM received, shutting down gracefully');
  await pool.end();
  process.exit(0);
});
