'use strict';

const { logger } = require('../utils/logger');

// eslint-disable-next-line no-unused-vars
function errorHandler(err, req, res, next) {
  const statusCode = err.statusCode || 500;
  const correlationId = req.correlationId || 'unknown';

  logger.error('Request error', {
    statusCode,
    message: err.message,
    stack: statusCode === 500 ? err.stack : undefined,
    correlationId,
    path: req.path,
    method: req.method,
  });

  res.status(statusCode).json({
    success: false,
    error: {
      message: statusCode === 500 ? 'Internal server error' : err.message,
      ...(err.validationErrors && { details: err.validationErrors }),
      correlationId,
    },
  });
}

module.exports = { errorHandler };
