"""Contract checks that run without a Studio service or production database."""

import hashlib
import hmac
import json
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import httpx
from fastapi import HTTPException
from fastapi.security import HTTPBasicCredentials

from config import settings
from routers import studio_integration
from routers.studio_integration import ResultEvent, require_studio, verify_signature


@pytest.mark.asyncio
async def test_catalog_is_service_authenticated_and_labels_courses_by_owner(monkeypatch):
    monkeypatch.setattr(studio_integration, "require_studio", lambda: None)
    monkeypatch.setattr(settings, "studio_client_id", "studio-test")
    monkeypatch.setattr(settings, "studio_client_secret", "secret-test")
    with pytest.raises(HTTPException) as denied:
        await studio_integration.studio_catalog(credentials=HTTPBasicCredentials(username="studio-test", password="wrong"), db=None)
    assert denied.value.status_code == 401
    owner = SimpleNamespace(id=uuid.uuid4(), name="测试教师", username="teacher@example.test")
    course = SimpleNamespace(id=uuid.uuid4(), user_id=owner.id, name="七年级数学", updated_at=None)
    chapter = SimpleNamespace(id=uuid.uuid4(), title="有理数", level=1, parent_id=None, source_file="数学教材.pdf")
    point = SimpleNamespace(id=uuid.uuid4(), name="有理数加法", content_node_id=chapter.id, course_id=course.id)
    responses = [SimpleNamespace(all=lambda: [(course, owner)]),
                 SimpleNamespace(one_or_none=lambda: (course, owner)),
                 SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [chapter])),
                 SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [point])),
                 SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [SimpleNamespace(id=uuid.uuid4(), original_filename="数学教材.pdf", status="completed")]))]
    db = SimpleNamespace(execute=AsyncMock(side_effect=responses))
    auth = HTTPBasicCredentials(username="studio-test", password="secret-test")
    listing = await studio_integration.studio_catalog(credentials=auth, db=db)
    assert listing["items"][0]["owner_username"] == "teacher@example.test"
    detail = await studio_integration.studio_catalog(course_id=course.id, credentials=auth, db=db)
    assert detail["course"]["name"] == "七年级数学"
    assert detail["points"][0]["name"] == "有理数加法"
    assert detail["uploads"][0]["filename"] == "数学教材.pdf"
    assert detail["points"][0]["source_file"] == "数学教材.pdf"


@pytest.mark.asyncio
async def test_catalog_users_have_username_and_course_count(monkeypatch):
    monkeypatch.setattr(studio_integration, "_authenticate_studio_provisioner", AsyncMock())
    owner = uuid.uuid4()
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
        all=lambda: [(owner, "测试教师", "teacher@example.test", 2)])))
    listing = await studio_integration.studio_catalog_users(search="teacher", credentials=None, db=db)
    assert listing["items"] == [{"id": str(owner), "name": "测试教师", "username": "teacher@example.test", "course_count": 2}]


@pytest.mark.asyncio
async def test_catalog_labels_resolve_only_requested_course_and_point(monkeypatch):
    monkeypatch.setattr(studio_integration, "_authenticate_studio_provisioner", AsyncMock())
    owner = SimpleNamespace(id=uuid.uuid4(), name="测试用户", username="learner@example.test")
    course = SimpleNamespace(id=uuid.uuid4(), name="物理实验")
    point = SimpleNamespace(id=uuid.uuid4(), name="同名磁极相斥", course_id=course.id)
    db = SimpleNamespace(execute=AsyncMock(side_effect=[
        SimpleNamespace(all=lambda: [(course, owner)]),
        SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [point]))]))
    result = await studio_integration.studio_catalog_labels(course_ids=str(course.id), point_ids=str(point.id), credentials=None, db=db)
    assert result["courses"][0]["owner_username"] == "learner@example.test"
    assert result["points"][0]["name"] == "同名磁极相斥"
    with pytest.raises(HTTPException) as invalid:
        await studio_integration.studio_catalog_labels(course_ids="not-a-uuid", credentials=None, db=db)
    assert invalid.value.status_code == 400


def test_integration_is_disabled_by_default(monkeypatch):
    monkeypatch.setattr(settings, "studio_integration_enabled", False)
    with pytest.raises(HTTPException) as error:
        require_studio()
    assert error.value.status_code == 404


def test_raw_body_signature_and_replay_window(monkeypatch):
    monkeypatch.setattr(settings, "studio_webhook_secret", "s" * 32)
    body = b'{"event_id":"' + str(uuid.uuid4()).encode() + b'"}'
    event_id = json.loads(body)["event_id"]
    timestamp = str(int(time.time()))
    signature = hmac.new(settings.studio_webhook_secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    verify_signature(body, event_id, timestamp, signature)
    with pytest.raises(HTTPException) as changed:
        verify_signature(body + b" ", event_id, timestamp, signature)
    assert changed.value.status_code == 401
    with pytest.raises(HTTPException) as expired:
        verify_signature(body, event_id, str(int(timestamp) - 301), signature)
    assert expired.value.status_code == 401


def test_result_schema_rejects_unknown_and_invalid_state():
    payload = {
        "event_id": str(uuid.uuid4()), "event_version": 1, "integration_client_id": "test-client",
        "external_user_id": str(uuid.uuid4()), "external_course_id": str(uuid.uuid4()),
        "external_chapter_id": str(uuid.uuid4()), "external_knowledge_point_id": str(uuid.uuid4()),
        "external_task_id": str(uuid.uuid4()), "studio_session_id": str(uuid.uuid4()),
        "asset_id": str(uuid.uuid4()), "asset_version": 1, "completion_status": "completed",
        "completed_tasks": [], "assessment_results": [], "evidence_summary": {},
        "feedback_summary": "", "evaluated_at": "2026-11-20T00:00:00Z",
    }
    ResultEvent.model_validate(payload)
    with pytest.raises(ValueError):
        ResultEvent.model_validate({**payload, "completion_status": "mastered"})
    with pytest.raises(ValueError):
        ResultEvent.model_validate({**payload, "user_role": "admin"})


def test_same_asset_matches_multiple_concepts_only_once(monkeypatch):
    from routers.studio_integration import merge_asset_matches
    monkeypatch.setattr(settings, "studio_public_url", "http://127.0.0.1:4320")
    asset_id = str(uuid.uuid4())
    groups = [[{"id": asset_id, "asset_version": 1, "title": "温度探索", "knowledge_point_id": str(uuid.uuid4()), "knowledge_point_name": name}] for name in ["正数", "负数", "零"]]
    result = merge_asset_matches(groups)
    assert len(result) == 1
    assert [p["name"] for p in result[0]["knowledge_points"]] == ["正数", "负数", "零"]
    assert result[0]["knowledge_point_id"] == groups[0][0]["knowledge_point_id"]
    assert result[0]["cover_url"].endswith(f"/covers/{asset_id}")
    assert len(merge_asset_matches(groups + groups)) == 1
    assert len(merge_asset_matches(groups + [[{"id": str(uuid.uuid4()), "title": "温度探索"}]])) == 2


@pytest.mark.asyncio
async def test_saved_report_uses_fresh_readonly_launch_and_checks_owner(monkeypatch):
    monkeypatch.setattr(studio_integration, "require_studio", lambda: None)
    monkeypatch.setattr(settings, "studio_public_url", "http://127.0.0.1:4320")
    monkeypatch.setattr(settings, "studio_return_url", "http://127.0.0.1:3003/studio-return")
    monkeypatch.setattr(settings, "studio_origin", "http://127.0.0.1:3003")
    owner = SimpleNamespace(id=uuid.uuid4())
    launch = SimpleNamespace(id=uuid.uuid4(), user_id=owner.id, course_id=uuid.uuid4(),
        chapter_id=str(uuid.uuid4()), knowledge_point_id=uuid.uuid4(), asset_id=uuid.uuid4())
    result = SimpleNamespace(studio_session_id=uuid.uuid4(), asset_version=2)
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(one_or_none=lambda: (result, launch))))
    course_check = AsyncMock()
    monkeypatch.setattr(studio_integration, "get_course_or_404", course_check)
    calls = []

    class StudioClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *_): pass
        async def post(self, path, json, headers):
            calls.append((path, json, headers))
            return httpx.Response(201, json={"entry_path": "/integrations/v1/enter?code=temporary"},
                request=httpx.Request("POST", "http://studio/api/integrations/v1/launches"))

    monkeypatch.setattr(studio_integration, "_studio_client", StudioClient)
    opened = await studio_integration.launch_report(launch.id, owner, db)
    assert opened["url"] == "http://127.0.0.1:4320/integrations/v1/enter?code=temporary"
    assert calls[0][1]["purpose"] == "report"
    assert calls[0][1]["sessionId"] == str(result.studio_session_id)
    assert calls[0][1]["externalTaskId"] == str(launch.id)
    course_check.assert_awaited_once_with(db, launch.course_id, user_id=owner.id)
    db.execute.return_value = SimpleNamespace(one_or_none=lambda: None)
    with pytest.raises(HTTPException) as missing:
        await studio_integration.launch_report(launch.id, owner, db)
    assert missing.value.status_code == 404
    assert len(calls) == 1
