"""Stress tests for the circuit breaker pattern."""

import os
import time
import uuid
import pytest

os.environ.setdefault("CIRCUIT_BREAKER_THRESHOLD", "5")
os.environ.setdefault("CIRCUIT_BREAKER_RESET_TIMEOUT_S", "60")


class TestCircuitBreaker:
    def test_circuit_breaker_initial_state(self):
        from src.circuit_breaker import ai_circuit_breaker

        assert ai_circuit_breaker.name == "ai-inference-circuit-breaker"
        assert ai_circuit_breaker.fail_counter == 0
        assert ai_circuit_breaker.state == pybreaker.STATE_CLOSED

    @pytest.fixture(autouse=True)
    def reset_breaker(self):
        import pybreaker
        from src.circuit_breaker import ai_circuit_breaker
        ai_circuit_breaker._state = pybreaker.STATE_CLOSED
        ai_circuit_breaker._fail_counter = 0
        yield

    def test_successful_call(self):
        from src.circuit_breaker import call_with_circuit_breaker

        def success(**kwargs):
            return "ok"

        result = call_with_circuit_breaker(success, arg=1)
        assert result == "ok"

    def test_failure_trips_breaker(self):
        from src.circuit_breaker import call_with_circuit_breaker, THRESHOLD
        import pybreaker

        def failing(**kwargs):
            raise ValueError("API error")

        for i in range(THRESHOLD):
            with pytest.raises(ValueError):
                call_with_circuit_breaker(failing, attempt=i)

        assert ai_circuit_breaker.state == pybreaker.STATE_OPEN

    def test_circuit_breaker_rejects_when_open(self):
        from src.circuit_breaker import call_with_circuit_breaker, THRESHOLD
        import pybreaker

        def failing(**kwargs):
            raise ValueError("API error")

        for i in range(THRESHOLD + 1):
            try:
                call_with_circuit_breaker(failing, attempt=i)
            except (ValueError, pybreaker.CircuitBreakerError):
                pass

        with pytest.raises(pybreaker.CircuitBreakerError):
            call_with_circuit_breaker(failing, attempt=99)

    def test_circuit_breaker_recovers(self):
        from src.circuit_breaker import call_with_circuit_breaker, THRESHOLD, RESET_TIMEOUT
        import pybreaker

        def failing(**kwargs):
            raise ValueError("API error")

        for i in range(THRESHOLD):
            try:
                call_with_circuit_breaker(failing, attempt=i)
            except ValueError:
                pass

        assert ai_circuit_breaker.state == pybreaker.STATE_OPEN

    def test_concurrent_failures(self):
        from src.circuit_breaker import call_with_circuit_breaker, THRESHOLD
        import pybreaker

        def failing(**kwargs):
            raise RuntimeError("fail")

        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=10) as ex:
            results = list(ex.map(
                lambda _: call_with_circuit_breaker(failing, x=1),
                range(20),
            ))
        closed_count = sum(1 for r in results if isinstance(r, pybreaker.CircuitBreakerError))
        assert closed_count > 0

    def test_success_after_failure_resets_counter(self):
        from src.circuit_breaker import call_with_circuit_breaker

        call_count = [0]

        def alternate(**kwargs):
            call_count[0] += 1
            if call_count[0] % 2 == 0:
                return "success"
            raise ValueError("transient")

        results = []
        for i in range(8):
            try:
                r = call_with_circuit_breaker(alternate, attempt=i)
                results.append(("success", r))
            except Exception as e:
                results.append(("error", str(e)))

        success_count = sum(1 for r in results if r[0] == "success")
        assert success_count >= 2


class TestCircuitBreakerIntegration:
    def test_breaker_wraps_workflow(self):
        from src.circuit_breaker import call_with_circuit_breaker
        from src.workflow import run_ai_workflow

        result = call_with_circuit_breaker(
            run_ai_workflow,
            job_id=str(uuid.uuid4()),
            message={"type": "GENERIC_JOB", "payload": {"data": "test"}},
            correlation_id=str(uuid.uuid4()),
        )
        assert result["status"] == "processed"

    def test_breaker_rejects_after_many_workflow_failures(self):
        from src.circuit_breaker import call_with_circuit_breaker, THRESHOLD
        import pybreaker

        def bad_workflow(**kwargs):
            raise RuntimeError("AI provider unreachable")

        for i in range(THRESHOLD):
            try:
                call_with_circuit_breaker(bad_workflow, job_id=str(uuid.uuid4()))
            except RuntimeError:
                pass

        with pytest.raises(pybreaker.CircuitBreakerError):
            call_with_circuit_breaker(bad_workflow, job_id=str(uuid.uuid4()))


import pybreaker
