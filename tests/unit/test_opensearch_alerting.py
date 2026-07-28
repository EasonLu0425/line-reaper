"""Unit tests for app.services.opensearch_alerting.

Follows the fake-classifier/fake-notifier test-double style established in
tests/unit/test_alerting.py, adapted to OpenSearch dicts. Rather than a
stub OpenSearchClient, this monkeypatches
opensearch_messages.find_unclassified / mark_classified directly (the repo
has precedent for both approaches; this keeps scan_and_alert's own tests
focused on its grouping/classification/push logic, not the query shape,
which is already covered by tests/unit/test_opensearch_messages_repository.py).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.models.classifier import ClassifierResult
from app.services import opensearch_alerting


def _msg(line_message_id: str, room_id: str, text: str, ts: int = 1000, **extra) -> dict:
    return {
        "line_message_id": line_message_id,
        "room_id": room_id,
        "text": text,
        "ts": ts,
        "_id": line_message_id,
        "_index": "line-reaper-messages-2026-q3",
        **extra,
    }


class TestScanAndAlert:
    def test_message_without_text_excluded_upfront(self):
        classifier = MagicMock()
        notifier = MagicMock()

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[{**_msg("1", "G1", None)}],
        ):
            opensearch_alerting.scan_and_alert(MagicMock(), classifier, notifier)

        classifier.classify_batch.assert_not_called()

    def test_non_action_item_marked_classified_even_if_nothing_pushed(self):
        classifier = MagicMock()
        classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=False, description=None, confidence=0.1)
        }
        notifier = MagicMock()

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[_msg("1", "G1", "今天天氣真好")],
        ), patch(
            "app.services.opensearch_alerting.opensearch_messages.mark_classified"
        ) as mock_mark_classified:
            result = opensearch_alerting.scan_and_alert(MagicMock(), classifier, notifier)

        notifier.notify_batch.assert_not_called()
        assert mock_mark_classified.call_count == 1
        marked_docs = mock_mark_classified.call_args[0][1]
        assert [doc["line_message_id"] for doc in marked_docs] == ["1"]
        assert result == []

    def test_action_item_not_marked_classified_until_successful_push(self):
        classifier = MagicMock()
        classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=True, description="需要跟進", confidence=0.9)
        }
        notifier = MagicMock()

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[_msg("1", "G1", "這個要處理一下")],
        ), patch(
            "app.services.opensearch_alerting.opensearch_messages.mark_classified"
        ) as mock_mark_classified:
            result = opensearch_alerting.scan_and_alert(MagicMock(), classifier, notifier)

        notifier.notify_batch.assert_called_once()
        pushed_chunk = notifier.notify_batch.call_args[0][0]
        assert pushed_chunk[0]["description"] == "需要跟進"
        # Only the successful-push mark_classified call happens (no upfront
        # to_mark_done call, since the only message here is an action item).
        assert mock_mark_classified.call_count == 1
        marked_docs = mock_mark_classified.call_args[0][1]
        assert [doc["line_message_id"] for doc in marked_docs] == ["1"]
        assert result == ["1"]

    def test_failed_push_leaves_messages_unclassified(self):
        classifier = MagicMock()
        classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=True, description="需要跟進", confidence=0.9)
        }
        notifier = MagicMock()
        notifier.notify_batch.side_effect = RuntimeError("push failed")

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[_msg("1", "G1", "這個要處理一下")],
        ), patch(
            "app.services.opensearch_alerting.opensearch_messages.mark_classified"
        ) as mock_mark_classified:
            result = opensearch_alerting.scan_and_alert(MagicMock(), classifier, notifier)

        notifier.notify_batch.assert_called_once()
        mock_mark_classified.assert_not_called()
        assert result == []

    def test_room_whose_classify_batch_raises_is_skipped_without_aborting_others(self):
        classifier = MagicMock()

        def _side_effect(prompt, expected_message_ids):
            if expected_message_ids == {1}:
                raise ValueError("malformed response")
            return {2: ClassifierResult(is_action_item=False, description=None, confidence=0.1)}

        classifier.classify_batch.side_effect = _side_effect
        notifier = MagicMock()

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[
                _msg("1", "G1", "bad room message"),
                _msg("2", "G2", "good room message"),
            ],
        ), patch(
            "app.services.opensearch_alerting.opensearch_messages.mark_classified"
        ) as mock_mark_classified:
            result = opensearch_alerting.scan_and_alert(MagicMock(), classifier, notifier)

        assert classifier.classify_batch.call_count == 2
        # Only room G2's message gets marked classified; G1 skipped entirely.
        marked_docs = mock_mark_classified.call_args[0][1]
        assert [doc["line_message_id"] for doc in marked_docs] == ["2"]
        assert result == []

    def test_dry_run_never_marks_classified_or_pushes_but_returns_preview_ids(self):
        classifier = MagicMock()
        classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=True, description="需要跟進", confidence=0.9)
        }
        notifier = MagicMock()

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[_msg("1", "G1", "這個要處理一下")],
        ), patch(
            "app.services.opensearch_alerting.opensearch_messages.mark_classified"
        ) as mock_mark_classified:
            result = opensearch_alerting.scan_and_alert(
                MagicMock(), classifier, notifier, dry_run=True
            )

        mock_mark_classified.assert_not_called()
        notifier.notify_batch.assert_not_called()
        assert result == ["1"]

    def test_per_room_capping_respected(self):
        classifier = MagicMock()
        classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=False, description=None, confidence=0.1),
            2: ClassifierResult(is_action_item=False, description=None, confidence=0.1),
        }
        notifier = MagicMock()

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[
                _msg("1", "G1", "oldest", ts=1000),
                _msg("2", "G1", "middle", ts=2000),
                _msg("3", "G1", "newest", ts=3000),
            ],
        ), patch("app.services.opensearch_alerting.opensearch_messages.mark_classified"):
            opensearch_alerting.scan_and_alert(
                MagicMock(), classifier, notifier, max_messages_per_room=2
            )

        classifier.classify_batch.assert_called_once()
        _, expected_ids_kwarg = classifier.classify_batch.call_args
        expected_ids = classifier.classify_batch.call_args.kwargs.get(
            "expected_message_ids"
        ) or classifier.classify_batch.call_args[0][1]
        assert expected_ids == {1, 2}

    def test_claude_cli_mode_builds_prompt_from_skill_file_not_slash_command(self):
        """analysis_mode='claude_cli' must send a fully self-contained
        prompt (skill criteria text + JSON data), never a live
        `/create-action-items ...` slash-command invocation -- the latter
        would require the headless `claude -p` process to resolve the
        skill mid-call, risking a tool-permission prompt with no TTY to
        answer it (would silently hang the cron job)."""
        classifier = MagicMock()
        classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=False, description=None, confidence=0.1)
        }
        notifier = MagicMock()

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[_msg("1", "G1", "今天天氣真好")],
        ), patch("app.services.opensearch_alerting.opensearch_messages.mark_classified"):
            opensearch_alerting.scan_and_alert(
                MagicMock(), classifier, notifier, analysis_mode="claude_cli"
            )

        prompt = classifier.classify_batch.call_args[0][0]
        assert not prompt.startswith("/create-action-items")
        assert '"message_id": 1' in prompt
        assert "今天天氣真好" in prompt
        # The skill file's own judgment-criteria wording must actually be
        # embedded, not just the JSON payload.
        assert "action item" in prompt.lower()

    def test_llm_mode_still_uses_inline_prompt_not_skill_file(self):
        classifier = MagicMock()
        classifier.classify_batch.return_value = {
            1: ClassifierResult(is_action_item=False, description=None, confidence=0.1)
        }
        notifier = MagicMock()

        with patch(
            "app.services.opensearch_alerting.opensearch_messages.find_unclassified",
            return_value=[_msg("1", "G1", "今天天氣真好")],
        ), patch("app.services.opensearch_alerting.opensearch_messages.mark_classified"):
            opensearch_alerting.scan_and_alert(MagicMock(), classifier, notifier, analysis_mode="llm")

        prompt = classifier.classify_batch.call_args[0][0]
        assert "[message_id=1]" in prompt


class TestBuildClaudeCliInvocation:
    def test_embeds_skill_criteria_and_json_payload(self):
        prompt = opensearch_alerting._build_claude_cli_invocation(
            {1: {"text": "hello"}, 2: {"text": "world"}}, manager_role="業務部經理"
        )

        assert "業務部經理" in prompt
        assert '"message_id": 1' in prompt
        assert '"message_id": 2' in prompt
        assert "hello" in prompt
        assert "world" in prompt
        assert not prompt.startswith("/create-action-items")

    def test_raises_if_skill_file_missing(self, tmp_path):
        missing = tmp_path / "nope" / "SKILL.md"

        try:
            opensearch_alerting._load_skill_criteria(skill_path=missing)
            raised = False
        except FileNotFoundError:
            raised = True
        assert raised
