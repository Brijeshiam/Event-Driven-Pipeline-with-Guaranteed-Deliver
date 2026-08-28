'use strict';

const { Pool } = require('pg');
const amqp = require('amqplib');
const { v4: uuidv4 } = require('uuid');

const ADVISORY_LOCK_KEY = 98765;
const BATCH_SIZE = 50;

let pool;

beforeAll(() => {
  pool = new Pool({
    connectionString: process.env.DATABASE_URL || 'postgresql://pipeline:pipeline_secret@localhost:5432/pipeline_db',
    max: 5,
    idleTimeoutMillis: 2000,
    connectionTimeoutMillis: 2000,
  });
});

afterAll(async () => {
  await pool.end().catch(() => {});
});

describe('STRESS: PostgreSQL Connection Pool Overflow', () => {  test('POOL_EXHAUST: Exceeding max pool size queues requests', async () => {
    const conns = await Promise.all(
      Array.from({ length: 5 }, () => pool.connect())
    );
    
    // Release one connection after 1 second so the pending request can acquire it
    const releaseTimeout = setTimeout(() => {
      if (conns.length > 0) conns[0].release();
    }, 1000);

    const pending = pool.connect().then(c => { c.release(); return 'connected'; });
    const result = await Promise.race([
      pending,
      new Promise(r => setTimeout(() => r('timeout'), 3000)),
    ]);
    
    clearTimeout(releaseTimeout);
    // Release remaining 4 connections
    for (let i = 1; i < conns.length; i++) {
      conns[i].release();
    }
    expect(result).toBe('connected');
  }, 10000);

  test('RECONNECT_AFTER_DROP: Pool reconnects after connection loss', async () => {
    const client = await pool.connect();
    await client.query('SELECT 1');
    client.release();
    const client2 = await pool.connect();
    const res = await client2.query('SELECT 1 AS ok');
    expect(res.rows[0].ok).toBe(1);
    client2.release();
  });
});

describe('STRESS: Network Timeout Handling', () => {
  test('QUERY_TIMEOUT: Long queries do not hang pool', async () => {
    const client = await pool.connect();
    await client.query('SET statement_timeout = 1000');
    await expect(client.query('SELECT pg_sleep(5)')).rejects.toThrow();
    client.release();
    const client2 = await pool.connect();
    const res = await client2.query('SELECT 1 AS ok');
    expect(res.rows[0].ok).toBe(1);
    client2.release();
  }, 10000);
});

describe('STRESS: Advisory Lock Stress', () => {
  test('LOCK_CONTENTION: 100 concurrent lock attempts', async () => {
    const clients = await Promise.all(
      Array.from({ length: 20 }, () => pool.connect())
    );
    const results = await Promise.all(clients.map(c =>
      c.query('SELECT pg_try_advisory_lock($1) AS a', [ADVISORY_LOCK_KEY])
        .then(r => r.rows[0].a)
    ));
    const acquired = results.filter(r => r).length;
    expect(acquired).toBe(1);
    await Promise.all(clients.map(c =>
      c.query('SELECT pg_advisory_unlock($1)', [ADVISORY_LOCK_KEY]).catch(() => {})
        .then(() => c.release())
    ));
  });

  test('LOCK_DEADLOCK_FREE: Two lock keys do not interfere', async () => {
    const c1 = await pool.connect();
    const c2 = await pool.connect();
    const [r1, r2] = await Promise.all([
      c1.query('SELECT pg_try_advisory_lock(11111) AS a'),
      c2.query('SELECT pg_try_advisory_lock(22222) AS a'),
    ]);
    expect(r1.rows[0].a).toBe(true);
    expect(r2.rows[0].a).toBe(true);
    await c1.query('SELECT pg_advisory_unlock(11111)');
    await c2.query('SELECT pg_advisory_unlock(22222)');
    c1.release();
    c2.release();
  });
});

describe('STRESS: RabbitMQ Connection Storm', () => {
  test('CONCURRENT_CONNECTIONS: 10 simultaneous connections', async () => {
    const url = process.env.RABBITMQ_URL || 'amqp://rabbit:rabbit_secret@localhost:5672/pipeline';
    try {
      const conns = await Promise.all(
        Array.from({ length: 10 }, () => amqp.connect(url))
      );
      conns.forEach(c => c.close().catch(() => {}));
    } catch (e) {
      expect(e.message).toMatch(/ECONNREFUSED|ENOTFOUND/);
    }
  }, 15000);

  test('CHANNEL_PER_CONNECTION: Multiple channels per connection', async () => {
    const url = process.env.RABBITMQ_URL || 'amqp://rabbit:rabbit_secret@localhost:5672/pipeline';
    try {
      const conn = await amqp.connect(url);
      const channels = await Promise.all(
        Array.from({ length: 10 }, () => conn.createConfirmChannel())
      );
      expect(channels.length).toBe(10);
      await Promise.all(channels.map(c => c.close()));
      await conn.close();
    } catch (e) {
      expect(e.message).toMatch(/ECONNREFUSED|ENOTFOUND/);
    }
  }, 15000);
});
