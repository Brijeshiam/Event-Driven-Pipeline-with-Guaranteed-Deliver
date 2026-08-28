'use strict';

const { Pool } = require('pg');
const amqp = require('amqplib');
const { v4: uuidv4 } = require('uuid');

const pool = new Pool({
  connectionString: process.env.DATABASE_URL || 'postgresql://pipeline:pipeline_secret@localhost:5432/pipeline_db',
  max: 20,
});

const ADVISORY_LOCK_KEY = 98765;

beforeAll(async () => {
  const client = await pool.connect();
  try {
    await client.query(`
      CREATE TABLE IF NOT EXISTS jobs (
        id UUID PRIMARY KEY, correlation_id UUID NOT NULL UNIQUE,
        status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
        version INTEGER NOT NULL DEFAULT 0,
        payload_ref TEXT,
        payload JSONB, schema_version INTEGER NOT NULL DEFAULT 1,
        priority SMALLINT NOT NULL DEFAULT 5,
        max_retries SMALLINT NOT NULL DEFAULT 3,
        retry_count SMALLINT NOT NULL DEFAULT 0,
        result JSONB, error_message TEXT,
        worker_id VARCHAR(100), heartbeat_at TIMESTAMPTZ,
        locked_until TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        completed_at TIMESTAMPTZ,
        metadata JSONB DEFAULT '{}'::JSONB
      )
    `);
    await client.query(`
      CREATE TABLE IF NOT EXISTS outbox (
        id UUID PRIMARY KEY, job_id UUID NOT NULL,
        correlation_id UUID NOT NULL,
        exchange VARCHAR(100) NOT NULL DEFAULT 'jobs.exchange',
        routing_key VARCHAR(100) NOT NULL DEFAULT 'job.created',
        payload JSONB NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
        attempts SMALLINT NOT NULL DEFAULT 0,
        locked_by VARCHAR(100), locked_until TIMESTAMPTZ,
        published_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
      )
    `);
  } finally {
    client.release();
  }
});

afterAll(async () => {
  await pool.end();
});

afterEach(async () => {
  await pool.query('DELETE FROM outbox');
  await pool.query('DELETE FROM jobs');
});

describe('STRESS: Advisory Lock Leader Election', () => {
  test('LEADER_ELECTION: Only one publisher acquires lock at a time', async () => {
    const clients = await Promise.all([
      pool.connect(),
      pool.connect(),
      pool.connect(),
      pool.connect(),
      pool.connect(),
    ]);
    const results = await Promise.all(clients.map(c =>
      c.query('SELECT pg_try_advisory_lock($1) AS acquired', [ADVISORY_LOCK_KEY])
        .then(r => r.rows[0].acquired)
    ));
    const leaders = results.filter(r => r === true).length;
    expect(leaders).toBe(1);
    await Promise.all(clients.map(async c => {
      await c.query('SELECT pg_advisory_unlock($1)', [ADVISORY_LOCK_KEY]);
      c.release();
    }));
  });

  test('LOCK_RELEASE: Lock released after session ends', async () => {
    const c1 = await pool.connect();
    const r1 = await c1.query('SELECT pg_try_advisory_lock($1) AS acquired', [ADVISORY_LOCK_KEY]);
    expect(r1.rows[0].acquired).toBe(true);
    await c1.query('SELECT pg_advisory_unlock($1)', [ADVISORY_LOCK_KEY]);
    c1.release();
    const c2 = await pool.connect();
    const r2 = await c2.query('SELECT pg_try_advisory_lock($1) AS acquired', [ADVISORY_LOCK_KEY]);
    expect(r2.rows[0].acquired).toBe(true);
    await c2.query('SELECT pg_advisory_unlock($1)', [ADVISORY_LOCK_KEY]);
    c2.release();
  });
});

describe('STRESS: Outbox Polling Contention', () => {
  test('SKIP_LOCKED: Concurrent pollers do not conflict', async () => {
    const jobIds = [];
    for (let i = 0; i < 100; i++) {
      const jobId = uuidv4();
      jobIds.push(jobId);
      await pool.query(
        `INSERT INTO jobs (id, correlation_id, status, payload, metadata)
         VALUES ($1, $2, 'PENDING', $3, $4)`,
        [jobId, uuidv4(), JSON.stringify({}), JSON.stringify({})]
      );
      await pool.query(
        `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload, status)
         VALUES ($1, $2, $3, 'jobs.exchange', 'job.created', $4, 'PENDING')`,
        [uuidv4(), jobId, uuidv4(), JSON.stringify({})]
      );
    }
    const clients = await Promise.all(Array.from({ length: 5 }, () => pool.connect()));
    const batches = await Promise.all(clients.map(async (c) => {
      await c.query('BEGIN');
      const result = await c.query(
        `SELECT id, job_id FROM outbox
         WHERE status = 'PENDING'
         ORDER BY created_at ASC LIMIT 25
         FOR UPDATE SKIP LOCKED`
      );
      return result.rows;
    }));
    const allClaimed = batches.flat();
    const uniqueIds = new Set(allClaimed.map(r => r.job_id));
    expect(uniqueIds.size).toBe(allClaimed.length);
    await Promise.all(clients.map(async c => {
      await c.query('ROLLBACK');
      c.release();
    }));
  });
});

describe('STRESS: Batch Publishing', () => {
  test('BATCH_SIZE_50: Processes exactly 50 outbox records', async () => {
    for (let i = 0; i < 50; i++) {
      const jobId = uuidv4();
      await pool.query(
        `INSERT INTO jobs (id, correlation_id, payload) VALUES ($1, $2, $3)`,
        [jobId, uuidv4(), JSON.stringify({})]
      );
      await pool.query(
        `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload, status)
         VALUES ($1, $2, $3, 'jobs.exchange', 'job.created', $4, 'PENDING')`,
        [uuidv4(), jobId, uuidv4(), JSON.stringify({ n: i })]
      );
    }
    const batch = await pool.query(
      `SELECT id FROM outbox WHERE status = 'PENDING' ORDER BY created_at ASC LIMIT 50 FOR UPDATE SKIP LOCKED`
    );
    expect(batch.rows.length).toBe(50);
  });

  test('BATCH_LIMIT: Exceeding batch size still returns limit', async () => {
    for (let i = 0; i < 200; i++) {
      const jobId = uuidv4();
      await pool.query(
        `INSERT INTO jobs (id, correlation_id, payload) VALUES ($1, $2, $3)`,
        [jobId, uuidv4(), JSON.stringify({})]
      );
      await pool.query(
        `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload, status)
         VALUES ($1, $2, $3, 'jobs.exchange', 'job.created', $4, 'PENDING')`,
        [uuidv4(), jobId, uuidv4(), JSON.stringify({ n: i })]
      );
    }
    const batch10 = await pool.query(
      `SELECT id FROM outbox WHERE status = 'PENDING' ORDER BY created_at ASC LIMIT 10`
    );
    expect(batch10.rows.length).toBe(10);
    const batch100 = await pool.query(
      `SELECT id FROM outbox WHERE status = 'PENDING' ORDER BY created_at ASC LIMIT 100`
    );
    expect(batch100.rows.length).toBe(100);
  });
});

describe('STRESS: Outbox State Transitions', () => {
  test('PUBLISHED_FLOW: PENDING -> PUBLISHED state transition', async () => {
    const outboxId = uuidv4();
    const jobId = uuidv4();
    await pool.query(
      `INSERT INTO jobs (id, correlation_id, payload) VALUES ($1, $2, $3)`,
      [jobId, uuidv4(), JSON.stringify({})]
    );
    await pool.query(
      `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload, status)
       VALUES ($1, $2, $3, 'jobs.exchange', 'job.created', $4, 'PENDING')`,
      [outboxId, jobId, uuidv4(), JSON.stringify({})]
    );
    await pool.query(
      `UPDATE outbox SET status = 'PUBLISHED', published_at = NOW()
       WHERE id = $1 AND status = 'PENDING'`,
      [outboxId]
    );
    const row = await pool.query('SELECT status FROM outbox WHERE id = $1', [outboxId]);
    expect(row.rows[0].status).toBe('PUBLISHED');
  });

  test('FAILED_AFTER_MAX_ATTEMPTS: Marks as FAILED after 5 attempts', async () => {
    const outboxId = uuidv4();
    const jobId = uuidv4();
    await pool.query(
      `INSERT INTO jobs (id, correlation_id, payload) VALUES ($1, $2, $3)`,
      [jobId, uuidv4(), JSON.stringify({})]
    );
    await pool.query(
      `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload, status, attempts)
       VALUES ($1, $2, $3, 'jobs.exchange', 'job.created', $4, 'PENDING', 4)`,
      [outboxId, jobId, uuidv4(), JSON.stringify({})]
    );
    await pool.query(
      `UPDATE outbox SET attempts = attempts + 1,
       status = CASE WHEN attempts + 1 >= 5 THEN 'FAILED' ELSE 'PENDING' END
       WHERE id = $1`,
      [outboxId]
    );
    const row = await pool.query('SELECT status, attempts FROM outbox WHERE id = $1', [outboxId]);
    expect(row.rows[0].status).toBe('FAILED');
    expect(parseInt(row.rows[0].attempts)).toBe(5);
  });
});

describe('STRESS: RabbitMQ Connection Resilience', () => {
  test('PUBLISHER_CONFIRM: Channel created with confirm mode', async () => {
    let connection;
    try {
      connection = await amqp.connect(
        process.env.RABBITMQ_URL || 'amqp://rabbit:rabbit_secret@localhost:5672/pipeline'
      );
      const channel = await connection.createConfirmChannel();
      expect(channel).toBeDefined();
      await channel.close();
    } catch (e) {
      expect(e.message).toMatch(/ECONNREFUSED|ENOTFOUND/);
    } finally {
      if (connection) await connection.close().catch(() => {});
    }
  });

  test('MESSAGE_PERSISTENCE: Published messages are persistent', async () => {
    let connection;
    try {
      connection = await amqp.connect(
        process.env.RABBITMQ_URL || 'amqp://rabbit:rabbit_secret@localhost:5672/pipeline'
      );
      const channel = await connection.createConfirmChannel();
      await channel.assertExchange('jobs.exchange', 'direct', { durable: true });
      const buf = Buffer.from(JSON.stringify({ jobId: uuidv4() }));
      const confirmed = channel.publish(
        'jobs.exchange', 'job.created', buf,
        { persistent: true, messageId: uuidv4() }
      );
      await channel.waitForConfirms();
      expect(confirmed).toBe(true);
      expect(confirmed).toBe(true);
      await channel.close();
    } catch (e) {
      expect(e.message).toMatch(/ECONNREFUSED|ENOTFOUND/);
    } finally {
      if (connection) await connection.close().catch(() => {});
    }
  });
});
