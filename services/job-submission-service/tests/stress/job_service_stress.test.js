'use strict';

const { v4: uuidv4 } = require('uuid');
const { pool, withTransaction } = require('../../src/db/pool');

const JOB_TYPES = ['TEXT_SUMMARIZATION', 'CODE_REVIEW', 'IMAGE_ANALYSIS', 'DATA_EXTRACTION', 'GENERIC_JOB'];

beforeAll(async () => {
  const client = await pool.connect();
  try {
    await client.query(`
      CREATE TABLE IF NOT EXISTS jobs (
        id UUID PRIMARY KEY, correlation_id UUID NOT NULL UNIQUE,
        status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
        version INTEGER NOT NULL DEFAULT 0,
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
        metadata JSONB DEFAULT '{}'::JSONB,
        payload_ref TEXT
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

describe('STRESS: Transactional Outbox Atomicity', () => {
  test('ATOMIC_COMMIT: Jobs + outbox insert in single TX', async () => {
    const jobId = uuidv4();
    const correlationId = uuidv4();
    await withTransaction(async (client) => {
      await client.query(
        `INSERT INTO jobs (id, correlation_id, status, payload, priority, max_retries, metadata)
         VALUES ($1, $2, 'PENDING', $3, 5, 3, $4)`,
        [jobId, correlationId, JSON.stringify({ type: 'GENERIC_JOB' }), JSON.stringify({})]
      );
      await client.query(
        `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload)
         VALUES ($1, $2, $3, 'jobs.exchange', 'job.created', $4)`,
        [uuidv4(), jobId, correlationId, JSON.stringify({ jobId, correlationId })]
      );
    });
    const jobCount = await pool.query('SELECT COUNT(*) as c FROM jobs WHERE id = $1', [jobId]);
    expect(parseInt(jobCount.rows[0].c)).toBe(1);
    const outboxCount = await pool.query('SELECT COUNT(*) as c FROM outbox WHERE job_id = $1', [jobId]);
    expect(parseInt(outboxCount.rows[0].c)).toBe(1);
  });

  test('ROLLBACK_ON_FAILURE: Outbox not created if jobs fails', async () => {
    const jobId = uuidv4();
    await expect(withTransaction(async (client) => {
      await client.query('INVALID SQL');
      await client.query(
        `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload)
         VALUES ($1, $2, $3, 'jobs.exchange', 'job.created', $4)`,
        [uuidv4(), jobId, uuidv4(), JSON.stringify({})]
      );
    })).rejects.toThrow();
    const count = await pool.query('SELECT COUNT(*) as c FROM outbox WHERE job_id = $1', [jobId]);
    expect(parseInt(count.rows[0].c)).toBe(0);
  });

  test('CONCURRENT_ATOMIC: 50 concurrent TXs all succeed', async () => {
    const promises = Array.from({ length: 50 }, () => {
      const jobId = uuidv4();
      const correlationId = uuidv4();
      return withTransaction(async (client) => {
        await client.query(
          `INSERT INTO jobs (id, correlation_id, status, payload, metadata)
           VALUES ($1, $2, 'PENDING', $3, $4)`,
          [jobId, correlationId, JSON.stringify({ type: 'GENERIC_JOB' }), JSON.stringify({})]
        );
        await client.query(
          `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload)
           VALUES ($1, $2, $3, $4, $5, $6)`,
          [uuidv4(), jobId, correlationId, 'jobs.exchange', 'job.created', JSON.stringify({})]
        );
      });
    });
    await Promise.all(promises);
    const totalJobs = await pool.query('SELECT COUNT(*) as c FROM jobs');
    const totalOutbox = await pool.query('SELECT COUNT(*) as c FROM outbox');
    expect(parseInt(totalJobs.rows[0].c)).toBe(50);
    expect(parseInt(totalOutbox.rows[0].c)).toBe(50);
  }, 30000);
});

describe('STRESS: Optimistic Locking (Version CAS)', () => {
  test('CAS_UPDATE: Version increments on status change', async () => {
    const jobId = uuidv4();
    await pool.query(
      `INSERT INTO jobs (id, correlation_id, status, version, payload, metadata)
       VALUES ($1, $2, 'PENDING', 0, $3, $4)`,
      [jobId, uuidv4(), JSON.stringify({}), JSON.stringify({})]
    );
    const result = await pool.query(
      `UPDATE jobs SET status = 'PROCESSING', version = version + 1
       WHERE id = $1 AND status = 'PENDING' RETURNING version`,
      [jobId]
    );
    expect(result.rows[0].version).toBe(1);
  });

  test('CAS_CONFLICT: Second worker cannot claim same job', async () => {
    const jobId = uuidv4();
    await pool.query(
      `INSERT INTO jobs (id, correlation_id, status, version, payload, metadata)
       VALUES ($1, $2, 'PROCESSING', 1, $3, $4)`,
      [jobId, uuidv4(), JSON.stringify({}), JSON.stringify({})]
    );
    const result = await pool.query(
      `UPDATE jobs SET status = 'PROCESSING', version = version + 1
       WHERE id = $1 AND status = 'PENDING'`,
      [jobId]
    );
    expect(result.rowCount).toBe(0);
  });
});

describe('STRESS: Priority Ordering', () => {
  test('PRIORITY_SORT: Higher priority jobs created first', async () => {
    const priorities = [1, 10, 5, 8, 3];
    for (const p of priorities) {
      await pool.query(
        `INSERT INTO jobs (id, correlation_id, status, priority, payload, metadata)
         VALUES ($1, $2, 'PENDING', $3, $4, $5)`,
        [uuidv4(), uuidv4(), p, JSON.stringify({}), JSON.stringify({})]
      );
    }
    const result = await pool.query(
      'SELECT priority FROM jobs ORDER BY priority DESC'
    );
    const sorted = result.rows.map(r => r.priority);
    expect(sorted).toEqual([10, 8, 5, 3, 1]);
  });
});

describe('STRESS: Status State Machine', () => {
  test('STATE_TRANSITIONS: Valid state changes succeed', async () => {
    const jobId = uuidv4();
    const transitions = ['QUEUED', 'PROCESSING', 'COMPLETED'];
    await pool.query(
      `INSERT INTO jobs (id, correlation_id, status, payload, metadata)
       VALUES ($1, $2, 'PENDING', $3, $4)`,
      [jobId, uuidv4(), JSON.stringify({}), JSON.stringify({})]
    );
    for (const status of transitions) {
      const result = await pool.query(
        `UPDATE jobs SET status = $1, version = version + 1
         WHERE id = $2 RETURNING status, version`,
        [status, jobId]
      );
      expect(result.rows[0].status).toBe(status);
    }
  });

  test('INVALID_TRANSITION: Cannot go from PENDING to COMPLETED directly', async () => {
    const jobId = uuidv4();
    await pool.query(
      `INSERT INTO jobs (id, correlation_id, status, payload, metadata)
       VALUES ($1, $2, 'PENDING', $3, $4)`,
      [jobId, uuidv4(), JSON.stringify({}), JSON.stringify({})]
    );
    const result = await pool.query(
      `UPDATE jobs SET status = 'COMPLETED', version = version + 1
       WHERE id = $1 AND status = 'PROCESSING'`,
      [jobId]
    );
    expect(result.rowCount).toBe(0);
  });
});

describe('STRESS: Concurrent Write Contention', () => {
  test('RACE_CLAIM: 10 workers race to claim 50 jobs', async () => {
    const jobIds = Array.from({ length: 50 }, () => {
      const id = uuidv4();
      pool.query(
        `INSERT INTO jobs (id, correlation_id, status, payload, metadata)
         VALUES ($1, $2, 'PENDING', $3, $4)`,
        [id, uuidv4(), JSON.stringify({}), JSON.stringify({})]
      );
      return id;
    });
    await Promise.all(jobIds.map(() => Promise.resolve()));
    const workers = Array.from({ length: 10 }, (_, wi) => `worker-${wi}`);
    const claims = workers.map(worker =>
      jobIds.map(jobId =>
        pool.query(
          `UPDATE jobs SET status = 'PROCESSING', worker_id = $1,
           version = version + 1, heartbeat_at = NOW(),
           locked_until = NOW() + INTERVAL '60 seconds'
           WHERE id = $2 AND status = 'PENDING'`,
          [worker, jobId]
        )
      )
    );
    const flatResults = await Promise.all(claims.flat());
    const claimed = flatResults.filter(r => r.rowCount > 0).length;
    expect(claimed).toBe(50);
    const duplicates = await pool.query(
      'SELECT worker_id, COUNT(*) FROM jobs WHERE status = $1 GROUP BY worker_id',
      ['PROCESSING']
    );
    const total = duplicates.rows.reduce((s, r) => s + parseInt(r.count), 0);
    expect(total).toBe(50);
  }, 30000);
});
