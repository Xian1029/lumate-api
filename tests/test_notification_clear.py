"""Notification deletion is scoped to the authenticated user."""
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from routers.notifications import clear_notifications, delete_notification


class FakeSession:
    def __init__(self, rowcount=1):
        self.rowcount = rowcount
        self.statements = []
        self.committed = False

    async def execute(self, statement):
        self.statements.append(statement)
        return SimpleNamespace(rowcount=self.rowcount)

    async def commit(self):
        self.committed = True


@pytest.mark.asyncio
async def test_clear_only_targets_current_user():
    user_id = uuid.uuid4()
    db = FakeSession(rowcount=3)
    result = await clear_notifications(db=db, user=SimpleNamespace(id=user_id))
    assert result == {"ok": True, "deleted": 3}
    assert db.committed
    assert user_id.hex in str(db.statements[0].compile(compile_kwargs={"literal_binds": True})).replace("-", "")


@pytest.mark.asyncio
async def test_single_delete_requires_matching_owner_and_missing_returns_404():
    user_id, notification_id = uuid.uuid4(), uuid.uuid4()
    db = FakeSession(rowcount=1)
    await delete_notification(notification_id=notification_id, db=db, user=SimpleNamespace(id=user_id))
    sql = str(db.statements[0].compile(compile_kwargs={"literal_binds": True})).replace("-", "")
    assert user_id.hex in sql and notification_id.hex in sql
    missing = FakeSession(rowcount=0)
    with pytest.raises(HTTPException) as exc:
        await delete_notification(notification_id=notification_id, db=missing, user=SimpleNamespace(id=user_id))
    assert exc.value.status_code == 404
    assert not missing.committed
