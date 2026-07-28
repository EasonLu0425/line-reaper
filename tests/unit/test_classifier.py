"""Unit tests for app.services.classifier.BatchClassifier."""

import json

from unittest.mock import MagicMock

import pytest

from app.models.classifier import ClassifierResult
from app.services.classifier import BatchClassifier


class TestBatchClassifier:
    def test_valid_batch_response_parses_into_message_id_keyed_results(self):
        fake_llm = MagicMock(
            return_value=json.dumps(
                [
                    {"message_id": 1, "is_action_item": True, "description": "請優先處理", "confidence": 0.9},
                    {"message_id": 2, "is_action_item": False, "description": None, "confidence": 0.1},
                ]
            )
        )
        classifier = BatchClassifier(llm_call=fake_llm)

        results = classifier.classify_batch("some prompt", expected_message_ids={1, 2})

        assert set(results.keys()) == {1, 2}
        assert isinstance(results[1], ClassifierResult)
        assert results[1].is_action_item is True
        assert results[2].is_action_item is False

    def test_invalid_json_then_valid_json_retries_once(self):
        fake_llm = MagicMock(
            side_effect=[
                "not valid json",
                json.dumps(
                    [{"message_id": 1, "is_action_item": False, "description": None, "confidence": 0.1}]
                ),
            ]
        )
        classifier = BatchClassifier(llm_call=fake_llm, max_retries=2)

        results = classifier.classify_batch("some prompt", expected_message_ids={1})

        assert fake_llm.call_count == 2
        assert results[1].is_action_item is False

    def test_missing_message_id_in_response_retries(self):
        fake_llm = MagicMock(
            side_effect=[
                json.dumps(
                    [{"message_id": 1, "is_action_item": False, "description": None, "confidence": 0.1}]
                ),
                json.dumps(
                    [
                        {"message_id": 1, "is_action_item": False, "description": None, "confidence": 0.1},
                        {"message_id": 2, "is_action_item": True, "description": "跟進", "confidence": 0.8},
                    ]
                ),
            ]
        )
        classifier = BatchClassifier(llm_call=fake_llm, max_retries=2)

        results = classifier.classify_batch("some prompt", expected_message_ids={1, 2})

        assert fake_llm.call_count == 2
        assert set(results.keys()) == {1, 2}

    def test_markdown_code_fenced_response_is_parsed(self):
        """Some LLMs (observed from gpt-4o-mini) wrap JSON responses in a
        ```json ... ``` markdown code fence even when explicitly asked for
        "JSON only" -- this must not be treated as invalid JSON.
        """
        fake_llm = MagicMock(
            return_value="```json\n"
            + json.dumps(
                [{"message_id": 1, "is_action_item": True, "description": "跟進", "confidence": 0.9}]
            )
            + "\n```"
        )
        classifier = BatchClassifier(llm_call=fake_llm)

        results = classifier.classify_batch("some prompt", expected_message_ids={1})

        assert results[1].is_action_item is True

    def test_exhausting_retries_raises(self):
        fake_llm = MagicMock(return_value="still not valid json")
        classifier = BatchClassifier(llm_call=fake_llm, max_retries=2)

        with pytest.raises(Exception):
            classifier.classify_batch("some prompt", expected_message_ids={1})

        assert fake_llm.call_count == 2
