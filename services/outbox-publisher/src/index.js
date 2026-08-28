'use strict';

require('dotenv').config();

const { Pool } = require('pg');
const amqp = require('amqplib');
const { v4: uuidv4 } = require('uuid');
const { logger } = require('./logger');
const { metrics } = require('./metrics');

const INSTANCE_ID = uuidv4(); // Unique ID for this publisher instance (leader election)
const POLL_INTERVAL_MS = parseInt(process.env.POLL_INTERVAL_MS) || 1000;
const BATCH_SIZE = parseInt(process.env.BATCH_SIZE) || 50;
const ADVISORY_LOCK_KEY = 98765; // PostgreSQL advisory lock key for leader election

let channel = null;
let connection = null;
let isLeader = false;

const pool = new Pool({
  connectionString: process.env.DATABASE_URL,
  max: 10,
  idleTimeoutMillis: 30000,
});

// ─────────────────────────────────────────────────────────────────────────────
// RABBITMQ CONNECTION
// ─────────────────────────────────────────────────────────────────────────────

async function connectRabbitMQ(retries = 5) {
  for (let i = 0; i < retries; i++) {
    try {
      connection = await amqp.connect(process.env.RABBITMQ_URL);
      channel = await connection.createConfirmChannel(); // Publisher Confirms
      channel.on('error', (err) => {
        logger.error('RabbitMQ channel error', { error: err.message });
        channel = null;
      });
      connection.on('error', (err) => {
        logger.error('RabbitMQ connection error', { error: err.message });
        connection = null;
        channel = null;
      });
      logger.info('RabbitMQ connected (Publisher Confirms enabled)', { instanceId: INSTANCE_ID });
      return;
    } catch (err) {
      logger.warn(`RabbitMQ connection attempt ${i + 1} failed`, { error: err.message });
      await sleep(2000 * (i + 1));
    }
  }
  throw new Error('Failed to connect to RabbitMQ after retries');
}

// ─────────────────────────────────────────────────────────────────────────────
// LEADER ELECTION (PostgreSQL Advisory Locks)
// ─────────────────────────────────────────────────────────────────────────────

async function tryAcquireLeadership(client) {
  const result = await client.query(
    'SELECT pg_try_advisory_lock($1) AS acquired',
    [ADVISORY_LOCK_KEY]
  );
  return result.rows[0].acquired;
}

// ─────────────────────────────────────────────────────────────────────────────
// OUTBOX POLLER
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Poll for PENDING outbox messages, publish with Publisher Confirms, mark PUBLISHED.
 * Uses a per-batch advisory lock for safe concurrent polling.
 */
async function pollAndPublish() {
  if (!channel) {
    logger.warn('Channel not ready, skipping poll');
    return;
  }

  const client = await pool.connect();
  try {
    // Attempt to acquire advisory lock — only one publisher runs at a time
    const acquired = await tryAcquireLeadership(client);
    if (!acquired) {
      if (isLeader) {
        isLeader = false;
        logger.info('Lost leadership, standing by', { instanceId: INSTANCE_ID });
      }
      return;
    }

    if (!isLeader) {
      isLeader = true;
      logger.info('Acquired leadership — active publisher', { instanceId: INSTANCE_ID });
    }

    await client.query('BEGIN');

    // Fetch PENDING outbox rows with a row-level lock (SKIP LOCKED for concurrency safety)
    const result = await client.query(
      `SELECT id, job_id, correlation_id, exchange, routing_key, payload, attempts
       FROM outbox
       WHERE status = 'PENDING'
         AND (locked_until IS NULL OR locked_until < NOW())
       ORDER BY created_at ASC
       LIMIT $1
       FOR UPDATE SKIP LOCKED`,
      [BATCH_SIZE]
    );

    if (!result.rows.length) {
      await client.query('ROLLBACK');
      return;
    }

    logger.info(`Publishing batch of ${result.rows.length} outbox messages`);

    const publishedIds = [];
    const failedIds = [];

    for (const row of result.rows) {
      try {
        await publishWithConfirm(row);
        publishedIds.push(row.id);
        metrics.messagesPublished.inc({ status: 'success' });
      } catch (err) {
        logger.error('Failed to publish outbox message', {
          outboxId: row.id,
          jobId: row.job_id,
          error: err.message,
        });
        failedIds.push(row.id);
        metrics.messagesPublished.inc({ status: 'error' });
      }
    }

    // Mark published messages
    if (publishedIds.length > 0) {
      await client.query(
        `UPDATE outbox
         SET status = 'PUBLISHED', published_at = NOW(), locked_by = $1
         WHERE id = ANY($2::uuid[])`,
        [INSTANCE_ID, publishedIds]
      );

      // Update jobs status to QUEUED
      const jobIds = result.rows
        .filter((r) => publishedIds.includes(r.id))
        .map((r) => r.job_id);

      await client.query(
        `UPDATE jobs SET status = 'QUEUED', updated_at = NOW()
         WHERE id = ANY($1::uuid[]) AND status = 'PENDING'`,
        [jobIds]
      );
    }

    // Increment attempts on failed messages, mark for retry
    if (failedIds.length > 0) {
      await client.query(
        `UPDATE outbox
         SET attempts = attempts + 1,
             locked_until = NOW() + INTERVAL '30 seconds',
             status = CASE WHEN attempts >= 5 THEN 'FAILED' ELSE 'PENDING' END
         WHERE id = ANY($1::uuid[])`,
        [failedIds]
      );
    }

    await client.query('COMMIT');
    logger.info('Batch committed', {
      published: publishedIds.length,
      failed: failedIds.length,
    });
  } catch (err) {
    await client.query('ROLLBACK').catch(() => {});
    logger.error('Poll cycle error', { error: err.message, stack: err.stack });
  } finally {
    // Release advisory lock
    await client.query('SELECT pg_advisory_unlock($1)', [ADVISORY_LOCK_KEY]).catch(() => {});
    client.release();
  }
}

/**
 * Publish a single outbox message with Publisher Confirms
 */
async function publishWithConfirm(row) {
  return new Promise((resolve, reject) => {
    const messageBuffer = Buffer.from(JSON.stringify(row.payload));
    const options = {
      persistent: true,                          // Durable message
      messageId: row.job_id,                     // Job ID as idempotency key
      correlationId: row.correlation_id,
      contentType: 'application/json',
      timestamp: Math.floor(Date.now() / 1000),
      headers: {
        'x-correlation-id': row.correlation_id,
        'x-outbox-id': row.id,
        'x-retry-count': '0',
        'x-schema-version': String(row.payload?.schemaVersion || 1),
      },
    };

    const confirmed = channel.publish(
      row.exchange,
      row.routing_key,
      messageBuffer,
      options,
      (err) => {
        if (err) {
          reject(new Error(`Publisher Confirm NACK: ${err.message}`));
        } else {
          resolve();
        }
      }
    );

    if (!confirmed) {
      reject(new Error('Channel write buffer full — back-pressure triggered'));
    }
  });
}

// ─────────────────────────────────────────────────────────────────────────────
// MAIN
// ─────────────────────────────────────────────────────────────────────────────

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function main() {
  logger.info('Outbox Publisher starting', { instanceId: INSTANCE_ID });

  await connectRabbitMQ();

  // Start metrics server
  const { startMetricsServer } = require('./metrics');
  startMetricsServer(3004);

  logger.info('Starting poll loop', { intervalMs: POLL_INTERVAL_MS, batchSize: BATCH_SIZE });

  // Poll loop
  while (true) {
    try {
      await pollAndPublish();
    } catch (err) {
      logger.error('Unexpected poll error', { error: err.message });
      // Reconnect RabbitMQ if needed
      if (!channel) {
        await connectRabbitMQ().catch(() => {});
      }
    }
    await sleep(POLL_INTERVAL_MS);
  }
}

main().catch((err) => {
  logger.error('Fatal error in outbox publisher', { error: err.message });
  process.exit(1);
});

process.on('SIGTERM', async () => {
  logger.info('SIGTERM received, shutting down outbox publisher');
  if (connection) await connection.close().catch(() => {});
  await pool.end();
  process.exit(0);
});
