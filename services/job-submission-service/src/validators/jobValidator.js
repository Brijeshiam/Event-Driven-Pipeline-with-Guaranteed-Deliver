'use strict';

const Joi = require('joi');

const jobSubmitSchema = Joi.object({
  type: Joi.string()
    .valid('TEXT_SUMMARIZATION', 'IMAGE_ANALYSIS', 'CODE_REVIEW', 'DATA_EXTRACTION', 'GENERIC_JOB')
    .required()
    .messages({ 'any.required': 'Job type is required' }),

  payload: Joi.object().required().messages({
    'any.required': 'Payload is required',
  }),

  priority: Joi.number().integer().min(1).max(10).default(5),

  maxRetries: Joi.number().integer().min(0).max(10).default(3),

  schemaVersion: Joi.number().integer().min(1).default(1),

  source: Joi.string().max(100).default('api'),

  correlationId: Joi.string().uuid().optional(),

  metadata: Joi.object().optional(),
});

/**
 * Validate job submission request body
 */
function validateJobSubmit(data) {
  const { error, value } = jobSubmitSchema.validate(data, {
    abortEarly: false,
    allowUnknown: false,
    stripUnknown: true,
  });

  if (error) {
    const messages = error.details.map((d) => d.message);
    const err = new Error(`Validation failed: ${messages.join('; ')}`);
    err.statusCode = 400;
    err.validationErrors = messages;
    throw err;
  }

  return value;
}

module.exports = { validateJobSubmit };
