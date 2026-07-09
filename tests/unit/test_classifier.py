"""Unit tests for app.services.classifier.Classifier (RED phase -- expected to FAIL)."""

from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from app.models.domain import ClassifierResult
from app.services.classifier import Classifier


class TestClassifier:
    def test_valid_llm_response_parses_into_classifier_result(self):
        fake_llm = MagicMock(
            return_value='{"is_action_item": true, "description": "reply to client", "confidence": 0.9}'
        )
        classifier = Classifier(llm_call=fake_llm)

        result = classifier.classify("some prompt")

        assert isinstance(result, ClassifierResult)
        assert result.is_action_item is True
        assert result.confidence == 0.9

    def test_invalid_json_then_valid_json_retries_once(self):
        fake_llm = MagicMock(
            side_effect=[
                "not valid json",
                '{"is_action_item": false, "description": null, "confidence": 0.1}',
            ]
        )
        classifier = Classifier(llm_call=fake_llm, max_retries=2)

        result = classifier.classify("some prompt")

        assert fake_llm.call_count == 2
        assert result.is_action_item is False

    def test_exhausting_retries_raises_validation_error(self):
        fake_llm = MagicMock(return_value="still not valid json")
        classifier = Classifier(llm_call=fake_llm, max_retries=2)

        with pytest.raises(ValidationError):
            classifier.classify("some prompt")
