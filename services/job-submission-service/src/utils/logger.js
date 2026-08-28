'use strict';

const winston = require('winston');

const { combine, timestamp, json, colorize, simple, errors } = winston.format;

const isProduction = process.env.NODE_ENV === 'production';

const logger = winston.createLogger({
  level: process.env.LOG_LEVEL || 'info',
  format: combine(
    errors({ stack: true }),
    timestamp(),
    json()
  ),
  defaultMeta: {
    service: 'job-submission-service',
    version: '1.0.0',
  },
  transports: [
    new winston.transports.Console({
      format: isProduction
        ? combine(timestamp(), json())
        : combine(colorize(), simple()),
    }),
  ],
});

// Add ELK transport in production
if (isProduction && process.env.LOGSTASH_HOST) {
  const { ElasticsearchTransport } = require('winston-elasticsearch');
  logger.add(new ElasticsearchTransport({
    level: 'info',
    clientOpts: { node: `http://${process.env.LOGSTASH_HOST}:9200` },
    indexPrefix: 'pipeline-logs',
  }));
}

module.exports = { logger };
