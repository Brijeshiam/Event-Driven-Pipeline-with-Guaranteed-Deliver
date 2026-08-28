'use strict';

const express = require('express');
const { v4: uuidv4 } = require('uuid');
const { validateJobSubmit } = require('../validators/jobValidator');
const { submitJob, getJobStatus, listJobs } = require('../services/jobService');
const { logger } = require('../utils/logger');

const router = express.Router();

/**
 * POST /api/jobs - Submit a new job
 */
router.post('/', async (req, res, next) => {
  try {
    const correlationId = req.headers['x-correlation-id'] || uuidv4();
    const jobData = validateJobSubmit({ ...req.body, correlationId });

    logger.info('Processing job submission', { correlationId, type: jobData.type });

    const result = await submitJob(jobData);

    res.status(202).json({
      success: true,
      message: 'Job accepted for processing',
      data: {
        jobId: result.jobId,
        correlationId: result.correlationId,
        status: result.status,
        createdAt: result.createdAt,
      },
      links: {
        status: `/api/jobs/${result.jobId}/status`,
      },
    });
  } catch (err) {
    next(err);
  }
});

/**
 * GET /api/jobs/:jobId/status - Get job status
 */
router.get('/:jobId/status', async (req, res, next) => {
  try {
    const { jobId } = req.params;
    const job = await getJobStatus(jobId);

    if (!job) {
      return res.status(404).json({
        success: false,
        message: `Job ${jobId} not found`,
      });
    }

    res.json({ success: true, data: job });
  } catch (err) {
    next(err);
  }
});

/**
 * GET /api/jobs - List jobs with pagination
 */
router.get('/', async (req, res, next) => {
  try {
    const { page, limit, status } = req.query;
    const result = await listJobs({
      page: parseInt(page) || 1,
      limit: Math.min(parseInt(limit) || 20, 100),
      status,
    });

    res.json({
      success: true,
      data: result.jobs,
      pagination: {
        page: result.page,
        limit: result.limit,
        total: result.total,
        totalPages: Math.ceil(result.total / result.limit),
      },
    });
  } catch (err) {
    next(err);
  }
});

module.exports = router;
