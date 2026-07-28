"""Unit tests for app.services.notifier's NullNotifier / NoManagerNotifier.

Added per QA review (CRITICAL): previously, when no manager was
registered, the legacy `_build_notifier` (in the now-deleted
jobs.run_alert_scan) returned a `_NullNotifier` whose `.notify()` silently
succeeded -- indistinguishable from a real successful push. That let
`alerting._notify_and_transition` mark action items "notified" even
though nothing was ever pushed. The fix: a distinct `NoManagerNotifier`
that *raises* on `.notify()`/`.notify_daily_summary()`, so callers relying
on try/except-based retry logic correctly treat "no manager" as a
failure. `Notifier` construction itself (dry-run / no-manager / manager
resolved via `app.services.manager_lookup`) is wired directly in
`jobs.run_alert_scan_opensearch` / `jobs.run_daily_summary_opensearch` and
covered by their own e2e tests rather than a shared `build_notifier`
factory.
"""

import pytest

from app.services.notifier import NoManagerNotifier, NoManagerRegisteredError, NullNotifier


class TestNullNotifier:
    def test_notify_batch_is_a_no_op(self):
        notifier = NullNotifier()

        assert notifier.notify_batch([{"room_id": "G1", "description": "x"}]) is None

    def test_notify_daily_summary_is_a_no_op(self):
        notifier = NullNotifier()

        assert notifier.notify_daily_summary("2026-07-08", []) is None


class TestNoManagerNotifier:
    def test_notify_batch_raises(self):
        notifier = NoManagerNotifier()

        with pytest.raises(NoManagerRegisteredError):
            notifier.notify_batch([{"room_id": "G1", "description": "x"}])

    def test_notify_daily_summary_raises(self):
        notifier = NoManagerNotifier()

        with pytest.raises(NoManagerRegisteredError):
            notifier.notify_daily_summary("2026-07-08", [])
