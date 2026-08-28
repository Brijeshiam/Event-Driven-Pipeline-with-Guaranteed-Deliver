"""
Circuit Breaker - Wraps AI Inference calls using PyBreaker.
Prevents cascading failures when external AI APIs are unavailable.
"""

import os
import pybreaker
from logger import get_logger

logger = get_logger(__name__)

THRESHOLD = int(os.getenv("CIRCUIT_BREAKER_THRESHOLD", "5"))
RESET_TIMEOUT = int(os.getenv("CIRCUIT_BREAKER_RESET_TIMEOUT_S", "60"))


class PipelineCircuitBreakerListener(pybreaker.CircuitBreakerListener):
    def state_change(self, cb, old_state, new_state):
        logger.warning(
            "Circuit breaker state changed",
            circuit=cb.name,
            old_state=str(old_state),
            new_state=str(new_state),
        )

    def failure(self, cb, exc):
        logger.error(
            "Circuit breaker recorded failure",
            circuit=cb.name,
            error=str(exc),
            fail_count=cb.fail_counter,
        )

    def success(self, cb):
        logger.debug("Circuit breaker success", circuit=cb.name)


ai_circuit_breaker = pybreaker.CircuitBreaker(
    fail_max=THRESHOLD,
    reset_timeout=RESET_TIMEOUT,
    name="ai-inference-circuit-breaker",
    listeners=[PipelineCircuitBreakerListener()],
)


def call_with_circuit_breaker(func, **kwargs):
    """
    Invoke a function through the circuit breaker.
    PyBreaker 1.4+ uses __call__ on the breaker as a decorator,
    so we wrap manually for explicit invocation.
    """
    @ai_circuit_breaker
    def _protected():
        return func(**kwargs)

    return _protected()
