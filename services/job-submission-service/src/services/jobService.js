'use strict';

const { v4: uuidv4 } = require('uuid');
const { withTransaction } = require('../db/pool');
const { uploadToS3, generatePresignedUrl } = require('./s3Service');
const { logger } = require('../utils/logger');
const { jobSubmittedCounter, jobSubmissionDuration } = require('../metrics');

const LARGE_PAYLOAD_THRESHOLD_BYTES = 64 * 1024; // 64KB

/**
 * Submit a new job with Transactional Outbox Pattern.
 * Atomically writes:
 *   1. jobs row (status=PENDING)
 *   2. outbox row (status=PENDING) - to be published by Outbox Publisher
 *
 * @param {Object} jobData - Validated job payload
 * @returns {Object} - Created job details
 */
async function submitJob(jobData) {
  const end = jobSubmissionDuration.startTimer();
  const jobId = uuidv4();
  const correlationId = jobData.correlationId || uuidv4();

  try {
    let payloadRef = null;
    let inlinePayload = jobData.payload;
    const payloadSize = Buffer.byteLength(JSON.stringify(jobData.payload || {}), 'utf8');

    // ── Store large payloads in S3/MinIO ─────────────────────────
    if (payloadSize > LARGE_PAYLOAD_THRESHOLD_BYTES) {
      const s3Key = `jobs/${jobId}/payload.json`;
      await uploadToS3(s3Key, JSON.stringify(jobData.payload));
      payloadRef = s3Key;
      inlinePayload = null; // Don't store large payload inline
      logger.info('Large payload offloaded to object storage', { jobId, s3Key, payloadSize });
    }

    // ── Atomic DB transaction: jobs + outbox ──────────────────────
    const result = await withTransaction(async (client) => {
      // 1. Insert job record
      const jobInsert = await client.query(
        `INSERT INTO jobs
           (id, correlation_id, status, payload, payload_ref, schema_version, priority, max_retries, metadata)
         VALUES ($1, $2, 'PENDING', $3, $4, $5, $6, $7, $8)
         RETURNING id, correlation_id, status, created_at`,
        [
          jobId,
          correlationId,
          inlinePayload ? JSON.stringify(inlinePayload) : null,
          payloadRef,
          jobData.schemaVersion || 1,
          jobData.priority || 5,
          jobData.maxRetries || 3,
          JSON.stringify({ source: jobData.source || 'api', type: jobData.type }),
        ]
      );

      // 2. Insert outbox record (Transactional Outbox Pattern)
      const outboxPayload = {
        jobId,
        correlationId,
        type: jobData.type || 'GENERIC_JOB',
        schemaVersion: jobData.schemaVersion || 1,
        payloadRef,
        priority: jobData.priority || 5,
        maxRetries: jobData.maxRetries || 3,
        submittedAt: new Date().toISOString(),
      };

      await client.query(
        `INSERT INTO outbox (id, job_id, correlation_id, exchange, routing_key, payload)
         VALUES ($1, $2, $3, $4, $5, $6)`,
        [
          uuidv4(),
          jobId,
          correlationId,
          'jobs.exchange',
          'job.created',
          JSON.stringify(outboxPayload),
        ]
      );

      logger.info('Job submitted (atomic transaction committed)', {
        jobId,
        correlationId,
        payloadRef,
      });

      return jobInsert.rows[0];
    });

    end({ status: 'success', type: jobData.type || 'unknown' });
    jobSubmittedCounter.inc({ type: jobData.type || 'unknown', status: 'success' });

    return {
      jobId: result.id,
      correlationId: result.correlation_id,
      status: result.status,
      createdAt: result.created_at,
    };
  } catch (err) {
    end({ status: 'error', type: jobData.type || 'unknown' });
    jobSubmittedCounter.inc({ type: jobData.type || 'unknown', status: 'error' });
    logger.error('Failed to submit job', { error: err.message, correlationId });
    throw err;
  }
}

/**
 * Get job status by job ID
 */
async function getJobStatus(jobId) {
  const { query } = require('../db/pool');
  const result = await query(
    `SELECT id, correlation_id, status, retry_count, error_message, result, created_at, updated_at, completed_at
     FROM jobs WHERE id = $1`,
    [jobId]
  );

  if (!result.rows.length) return null;

  const job = result.rows[0];

  // Generate presigned URL if result has a payload_ref
  if (job.payload_ref) {
    job.resultUrl = await generatePresignedUrl(job.payload_ref);
  }

  return job;
}

/**
 * Get paginated job list
 */
async function listJobs({ page = 1, limit = 20, status } = {}) {
  const { query } = require('../db/pool');
  const offset = (page - 1) * limit;
  const params = [limit, offset];
  const whereClause = status ? 'WHERE status = $3' : '';
  if (status) params.push(status);

  const result = await query(
    `SELECT id, correlation_id, status, priority, retry_count, created_at, updated_at
     FROM jobs ${whereClause}
     ORDER BY created_at DESC LIMIT $1 OFFSET $2`,
    params
  );

  const countResult = await query(
    `SELECT COUNT(*) as total FROM jobs ${whereClause}`,
    status ? [status] : []
  );

  return {
    jobs: result.rows,
    total: parseInt(countResult.rows[0].total),
    page,
    limit,
  };
}

module.exports = { submitJob, getJobStatus, listJobs };
