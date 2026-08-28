"""Stress tests for the LangGraph AI workflow engine."""

import os
import time
import uuid
import pytest


class TestWorkflowRouting:
    def test_route_all_types(self):
        from src.workflow import route_by_type

        state = {"job_id": str(uuid.uuid4()), "job_type": "TEXT_SUMMARIZATION", "step": "validate_input"}
        assert route_by_type(state) == "text_summarization"

        state["job_type"] = "CODE_REVIEW"
        assert route_by_type(state) == "code_review"

        state["job_type"] = "IMAGE_ANALYSIS"
        assert route_by_type(state) == "image_analysis"

        state["job_type"] = "DATA_EXTRACTION"
        assert route_by_type(state) == "data_extraction"

        state["job_type"] = "GENERIC_JOB"
        assert route_by_type(state) == "generic_processing"

        state["job_type"] = "UNKNOWN"
        assert route_by_type(state) == "generic_processing"

    def test_validate_input_empty(self):
        from src.workflow import validate_input

        state = {"job_id": str(uuid.uuid4()), "payload": None, "step": "start"}
        result = validate_input(state)
        assert result["step"] == "error"
        assert result["error"] == "Empty payload"

        state["payload"] = {}
        result = validate_input(state)
        assert result["step"] == "route"

    def test_text_summarization_mock(self):
        from src.workflow import text_summarization

        state = {
            "job_id": str(uuid.uuid4()),
            "correlation_id": str(uuid.uuid4()),
            "job_type": "TEXT_SUMMARIZATION",
            "payload": {"text": "This is a test sentence for summarization."},
            "result": {},
            "error": None,
            "step": "route",
        }
        result = text_summarization(state)
        assert result["step"] == "post_process"
        assert "summary" in result["result"]
        assert "[DEMO MODE]" in result["result"]["summary"]
        assert result["result"]["model"] == "mock"

    def test_code_review_mock(self):
        from src.workflow import code_review

        state = {
            "job_id": str(uuid.uuid4()),
            "correlation_id": str(uuid.uuid4()),
            "job_type": "CODE_REVIEW",
            "payload": {"code": "def foo():\n    return 1", "language": "python"},
            "result": {},
            "error": None,
            "step": "route",
        }
        result = code_review(state)
        assert result["step"] == "post_process"
        assert "review" in result["result"]
        assert result["result"]["model"] == "mock"

    def test_image_analysis_mock(self):
        from src.workflow import image_analysis

        state = {
            "job_id": str(uuid.uuid4()),
            "correlation_id": str(uuid.uuid4()),
            "job_type": "IMAGE_ANALYSIS",
            "payload": {"image_url": "http://example.com/img.jpg", "prompt": "Describe it"},
            "result": {},
            "error": None,
            "step": "route",
        }
        result = image_analysis(state)
        assert result["step"] == "post_process"
        assert "[DEMO MODE]" in result["result"]["analysis"]

    def test_data_extraction_mock(self):
        from src.workflow import data_extraction

        state = {
            "job_id": str(uuid.uuid4()),
            "correlation_id": str(uuid.uuid4()),
            "job_type": "DATA_EXTRACTION",
            "payload": {"text": "Name: John, Age: 30", "schema": {"name": "string", "age": "number"}},
            "result": {},
            "error": None,
            "step": "route",
        }
        result = data_extraction(state)
        assert result["step"] == "post_process"
        assert "extracted" in result["result"]

    def test_generic_processing(self):
        from src.workflow import generic_processing

        state = {
            "job_id": str(uuid.uuid4()),
            "job_type": "GENERIC_JOB",
            "payload": {"data": "anything"},
            "result": {},
            "error": None,
            "step": "route",
        }
        result = generic_processing(state)
        assert result["step"] == "post_process"
        assert result["result"]["status"] == "processed"

    def test_post_process(self):
        from src.workflow import post_process

        state = {
            "job_id": str(uuid.uuid4()),
            "correlation_id": str(uuid.uuid4()),
            "result": {"summary": "test"},
            "step": "post_process",
        }
        result = post_process(state)
        assert result["step"] == "done"
        assert result["result"]["job_id"] == state["job_id"]
        assert result["result"]["correlation_id"] == state["correlation_id"]
        assert "processed_at" in result["result"]

    def test_workflow_graph_builds(self):
        from src.workflow import build_workflow

        graph = build_workflow()
        assert graph is not None

    def test_full_workflow_invoke(self):
        from src.workflow import run_ai_workflow

        job_id = str(uuid.uuid4())
        correlation_id = str(uuid.uuid4())
        message = {
            "type": "TEXT_SUMMARIZATION",
            "payload": {"text": "The quick brown fox jumps over the lazy dog. This is a test."},
        }
        result = run_ai_workflow(job_id, message, correlation_id)
        assert result is not None
        assert "summary" in result
        assert result["job_id"] == job_id
        assert result["correlation_id"] == correlation_id

    def test_workflow_all_types(self):
        from src.workflow import run_ai_workflow

        types = {
            "TEXT_SUMMARIZATION": {"text": "test"},
            "CODE_REVIEW": {"code": "x=1", "language": "python"},
            "IMAGE_ANALYSIS": {"image_url": "http://ex.com/img.jpg", "prompt": "desc"},
            "DATA_EXTRACTION": {"text": "test", "schema": {"name": "string"}},
            "GENERIC_JOB": {"data": "test"},
        }
        for job_type, payload in types.items():
            result = run_ai_workflow(
                str(uuid.uuid4()),
                {"type": job_type, "payload": payload},
                str(uuid.uuid4()),
            )
            assert result is not None, f"Failed for {job_type}"
            assert "job_id" in result

    def test_workflow_concurrent_invocations(self):
        from concurrent.futures import ThreadPoolExecutor
        from src.workflow import run_ai_workflow

        def invoke():
            return run_ai_workflow(
                str(uuid.uuid4()),
                {"type": "GENERIC_JOB", "payload": {"n": 1}},
                str(uuid.uuid4()),
            )

        with ThreadPoolExecutor(max_workers=20) as ex:
            results = list(ex.map(lambda _: invoke(), range(50)))
        assert len(results) == 50
        assert all(r["status"] == "processed" for r in results)


class TestWorkflowErrorHandling:
    def test_empty_payload_error(self):
        from src.workflow import run_ai_workflow

        with pytest.raises(Exception):
            run_ai_workflow(str(uuid.uuid4()), {}, str(uuid.uuid4()))

    def test_valid_payload_no_error(self):
        from src.workflow import run_ai_workflow

        result = run_ai_workflow(
            str(uuid.uuid4()),
            {"type": "GENERIC_JOB", "payload": {"data": "test"}},
            str(uuid.uuid4()),
        )
        assert result["status"] == "processed"

    def test_text_summarization_large_input(self):
        from src.workflow import run_ai_workflow

        result = run_ai_workflow(
            str(uuid.uuid4()),
            {"type": "TEXT_SUMMARIZATION", "payload": {"text": "word " * 10000}},
            str(uuid.uuid4()),
        )
        assert "summary" in result
        assert result["result"]["model"] == "mock"
