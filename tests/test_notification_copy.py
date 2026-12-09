"""Legacy weekly reminders retain their identity while showing current copy."""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from routers.notifications import _serialize_notification


def test_legacy_weekly_notification_is_displayed_in_chinese():
    notification = SimpleNamespace(
        id=uuid4(),
        title="Weekly Review Queued",
        body="OpenTutor queued your weekly review task. Approve or inspect it from the activity panel once it starts.",
        category="weekly_prep",
        read=False,
        course_id=None,
        action_url=None,
        action_label=None,
        metadata_json={},
        created_at=datetime.now(timezone.utc),
    )
    result = _serialize_notification(notification)
    assert result.id == str(notification.id)
    assert result.title == "每周复习已安排"
    assert "OpenTutor" not in result.body
    assert result.read is False


def test_unrelated_notification_copy_is_preserved():
    notification = SimpleNamespace(
        id=uuid4(), title="Custom title", body="User supplied body",
        category="system", read=True, course_id=None, action_url=None,
        action_label=None, metadata_json={}, created_at=None,
    )
    result = _serialize_notification(notification)
    assert (result.title, result.body) == (notification.title, notification.body)
