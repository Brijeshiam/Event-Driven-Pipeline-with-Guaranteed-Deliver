'use strict';

const request = require('supertest');
const { v4: uuidv4 } = require('uuid');

const express = require('express');
const helmet = require('helmet');
const cors = require('cors');
const compression = require('compression');

const { pool } = require('../../src/db/pool');
const jobRoutes = require('../../src/routes/jobs');
const healthRoutes = require('../../src/routes/health');
const { errorHandler } = require('../../src/middleware/errorHandler');

const app = express();
app.use(helmet());
app.use(cors());
app.use(compression());
app.use(express.json({ limit: '10mb' }));
app.use(express.urlencoded({ extended: true }));
app.use((req, res, next) => {
  req.correlationId = req.headers['x-correlation-id'] || uuidv4();
  next();
});
app.use('/health', healthRoutes);
app.use('/api/jobs', jobRoutes);
app.use(errorHandler);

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

describe('STRESS: API Throughput', () => {
  test('CONCURRENT_100: Submit 100 jobs concurrently', async () => {
    const promises = Array.from({ length: 100 }, (_, i) =>
      request(app)
        .post('/api/jobs')
        .send({
          type: JOB_TYPES[i % JOB_TYPES.length],
          payload: { text: `Stress test payload #${i}` },
          priority: (i % 10) + 1,
        })
        .set('X-Correlation-Id', uuidv4())
    );
    const responses = await Promise.all(promises);
    const accepted = responses.filter(r => r.status === 202);
    expect(accepted.length).toBe(100);
    for (const r of accepted) {
      expect(r.body.success).toBe(true);
      expect(r.body.data.jobId).toBeDefined();
      expect(r.body.data.status).toBe('PENDING');
    }
  }, 60000);

  test('CONCURRENT_500: Submit 500 jobs with mixed priorities', async () => {
    const promises = Array.from({ length: 500 }, (_, i) =>
      request(app)
        .post('/api/jobs')
        .send({
          type: JOB_TYPES[Math.floor(Math.random() * JOB_TYPES.length)],
          payload: { index: i, data: 'x'.repeat(100) },
          priority: Math.floor(Math.random() * 10) + 1,
        })
        .set('X-Correlation-Id', uuidv4())
    );
    const responses = await Promise.all(promises);
    const accepted = responses.filter(r => r.status === 202);
    expect(accepted.length).toBe(500);
    const totalCount = await pool.query('SELECT COUNT(*) as c FROM jobs');
    expect(parseInt(totalCount.rows[0].c)).toBe(500);
    const outboxCount = await pool.query('SELECT COUNT(*) as c FROM outbox');
    expect(parseInt(outboxCount.rows[0].c)).toBe(500);
  }, 120000);

  test('OUTBOX_COUNT: Each job creates exactly 1 outbox record', async () => {
    const ids = [];
    for (let i = 0; i < 50; i++) {
      const res = await request(app)
        .post('/api/jobs')
        .send({ type: 'GENERIC_JOB', payload: { n: i } });
      ids.push(res.body.data.jobId);
    }
    for (const jobId of ids) {
      const outbox = await pool.query(
        'SELECT * FROM outbox WHERE job_id = $1', [jobId]
      );
      expect(outbox.rows.length).toBe(1);
      expect(outbox.rows[0].status).toBe('PENDING');
      expect(outbox.rows[0].exchange).toBe('jobs.exchange');
      expect(outbox.rows[0].routing_key).toBe('job.created');
    }
  });
});

describe('STRESS: Payload Size Limits', () => {
  const LARGE_TEXT = 'x'.repeat(70 * 1024);

  test('LARGE_PAYLOAD_70KB: Accepts payload near 64KB threshold', async () => {
    const res = await request(app)
      .post('/api/jobs')
      .send({ type: 'TEXT_SUMMARIZATION', payload: { text: LARGE_TEXT } });
    expect(res.status).toBe(202);
    const job = await pool.query('SELECT payload, payload_ref FROM jobs WHERE id = $1', [res.body.data.jobId]);
    expect(job.rows[0].payload).toBeNull();
    expect(job.rows[0].payload_ref).toMatch(/^jobs\//);
  });

  test('MAX_PAYLOAD_10MB: Accepts 9MB payload (under limit)', async () => {
    const hugePayload = { data: 'x'.repeat(9 * 1024 * 1024) };
    const res = await request(app)
      .post('/api/jobs')
      .send({
        type: 'CODE_REVIEW',
        payload: { code: hugePayload.data, language: 'python' },
      });
    expect(res.status).toBe(202);
  }, 30000);

  test('TINY_PAYLOAD: Small payload stored inline', async () => {
    const res = await request(app)
      .post('/api/jobs')
      .send({ type: 'DATA_EXTRACTION', payload: { text: 'hello' } });
    expect(res.status).toBe(202);
    const job = await pool.query(
      'SELECT payload, payload_ref FROM jobs WHERE id = $1', [res.body.data.jobId]
    );
    expect(job.rows[0].payload).toEqual({ text: 'hello' });
    expect(job.rows[0].payload_ref).toBeNull();
  });
});

describe('STRESS: Validation Edge Cases', () => {
  test('INVALID_TYPE: Rejects unknown job type', async () => {
    const res = await request(app)
      .post('/api/jobs')
      .send({ type: 'UNKNOWN_TYPE', payload: {} });
    expect(res.status).toBe(400);
    expect(res.body.success).toBe(false);
    expect(res.body.error.details).toBeDefined();
  });

  test('EMPTY_PAYLOAD: Rejects missing payload', async () => {
    const res = await request(app)
      .post('/api/jobs')
      .send({ type: 'GENERIC_JOB' });
    expect(res.status).toBe(400);
  });

  test('INVALID_PRIORITY: Rejects priority out of range', async () => {
    const res1 = await request(app)
      .post('/api/jobs')
      .send({ type: 'GENERIC_JOB', payload: {}, priority: 0 });
    expect(res1.status).toBe(400);
    const res2 = await request(app)
      .post('/api/jobs')
      .send({ type: 'GENERIC_JOB', payload: {}, priority: 11 });
    expect(res2.status).toBe(400);
  });

  test('NEGATIVE_RETRIES: Rejects negative maxRetries', async () => {
    const res = await request(app)
      .post('/api/jobs')
      .send({ type: 'GENERIC_JOB', payload: {}, maxRetries: -1 });
    expect(res.status).toBe(400);
  });
});

describe('STRESS: Status Query', () => {
  test('GET_AFTER_SUBMIT: Returns correct status after creation', async () => {
    const create = await request(app)
      .post('/api/jobs')
      .send({ type: 'GENERIC_JOB', payload: { test: true } });
    const jobId = create.body.data.jobId;
    const get = await request(app).get(`/api/jobs/${jobId}/status`);
    expect(get.status).toBe(200);
    expect(get.body.data.status).toBe('PENDING');
    expect(get.body.data.id).toBe(jobId);
  });

  test('LIST_PAGINATION: Returns paginated results', async () => {
    for (let i = 0; i < 25; i++) {
      await request(app)
        .post('/api/jobs')
        .send({ type: 'GENERIC_JOB', payload: { n: i } });
    }
    const page1 = await request(app).get('/api/jobs?page=1&limit=10');
    expect(page1.status).toBe(200);
    expect(page1.body.data.length).toBe(10);
    expect(page1.body.pagination.total).toBe(25);
    expect(page1.body.pagination.totalPages).toBe(3);
  });

  test('NOT_FOUND: Returns 404 for missing job', async () => {
    const res = await request(app).get(`/api/jobs/${uuidv4()}/status`);
    expect(res.status).toBe(404);
  });

  test('CONCURRENT_STATUS: 200 simultaneous status queries', async () => {
    const create = await request(app)
      .post('/api/jobs')
      .send({ type: 'GENERIC_JOB', payload: { x: 1 } });
    const jobId = create.body.data.jobId;
    const promises = Array.from({ length: 200 }, () =>
      request(app).get(`/api/jobs/${jobId}/status`)
    );
    const responses = await Promise.all(promises);
    const ok = responses.filter(r => r.status === 200);
    expect(ok.length).toBe(200);
  }, 30000);
});

describe('STRESS: Correlation ID Propagation', () => {
  test('CORRELATION_ID: Echoes provided correlation ID', async () => {
    const cid = uuidv4();
    const res = await request(app)
      .post('/api/jobs')
      .set('X-Correlation-Id', cid)
      .send({ type: 'GENERIC_JOB', payload: {} });
    expect(res.body.data.correlationId).toBe(cid);
  });

  test('CORRELATION_ID_UNIQUE: Auto-generates unique IDs', async () => {
    const ids = new Set();
    const promises = Array.from({ length: 50 }, () =>
      request(app).post('/api/jobs').send({ type: 'GENERIC_JOB', payload: {} })
        .then(r => r.body.data.correlationId)
    );
    const results = await Promise.all(promises);
    results.forEach(id => ids.add(id));
    expect(ids.size).toBe(50);
  });
});
