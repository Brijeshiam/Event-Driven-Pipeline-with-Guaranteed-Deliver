'use strict';

const { Pool } = require('pg');
const { logger } = require('../utils/logger');

const pool = new Pool({
  connectionString: process.env.DATABASE_URL || 'postgresql://pipeline:pipeline_secret@localhost:5432/pipeline_db',
  max: 20,
  idleTimeoutMillis: 30000,
  connectionTimeoutMillis: 5000,
  ssl: process.env.NODE_ENV === 'production' ? { rejectUnauthorized: false } : false,
});

pool.on('error', (err) => {
  logger.error('Unexpected PostgreSQL pool error', { error: err.message });
});

pool.on('connect', () => {
  logger.debug('New PostgreSQL client connected');
});

/**
 * Test DB connectivity on startup
 */
async function testConnection() {
  const client = await pool.connect();
  try {
    const result = await client.query('SELECT NOW() as time, current_database() as db');
    logger.info('PostgreSQL connected', {
      db: result.rows[0].db,
      time: result.rows[0].time,
    });
  } finally {
    client.release();
  }
}

/**
 * Execute query with a client from the pool
 */
async function query(text, params) {
  const start = Date.now();
  const result = await pool.query(text, params);
  const duration = Date.now() - start;
  logger.debug('DB query executed', { text: text.substring(0, 80), duration, rows: result.rowCount });
  return result;
}

/**
 * Execute a function within a transaction. The function receives the client.
 * Auto-commits on success, rolls back on error.
 */
async function withTransaction(fn) {
  const client = await pool.connect();
  try {
    await client.query('BEGIN');
    const result = await fn(client);
    await client.query('COMMIT');
    return result;
  } catch (err) {
    await client.query('ROLLBACK');
    throw err;
  } finally {
    client.release();
  }
}

module.exports = { pool, query, withTransaction, testConnection };
