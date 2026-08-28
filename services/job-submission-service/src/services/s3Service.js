'use strict';

const { S3Client, PutObjectCommand, GetObjectCommand } = require('@aws-sdk/client-s3');
const { getSignedUrl } = require('@aws-sdk/s3-request-presigner');
const { logger } = require('../utils/logger');

const s3Client = new S3Client({
  endpoint: `http://${process.env.MINIO_ENDPOINT || 'localhost'}:${process.env.MINIO_PORT || '9000'}`,
  region: 'us-east-1',
  credentials: {
    accessKeyId: process.env.MINIO_ACCESS_KEY || 'minio_admin',
    secretAccessKey: process.env.MINIO_SECRET_KEY || 'minio_secret123',
  },
  forcePathStyle: true, // Required for MinIO
});

const BUCKET = process.env.MINIO_BUCKET || 'job-payloads';

/**
 * Upload payload to S3/MinIO
 */
async function uploadToS3(key, body) {
  const command = new PutObjectCommand({
    Bucket: BUCKET,
    Key: key,
    Body: body,
    ContentType: 'application/json',
  });

  await s3Client.send(command);
  logger.debug('Uploaded to S3', { bucket: BUCKET, key });
}

/**
 * Generate a presigned URL for reading (1 hour expiry)
 */
async function generatePresignedUrl(key) {
  const command = new GetObjectCommand({ Bucket: BUCKET, Key: key });
  return getSignedUrl(s3Client, command, { expiresIn: 3600 });
}

module.exports = { uploadToS3, generatePresignedUrl, s3Client };
