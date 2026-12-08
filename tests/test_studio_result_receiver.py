"""Real SQLite transaction checks for the signed Studio receiver."""

import asyncio
import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from config import settings
from database import Base
from models.course import Course
from models.content import CourseContentTree
from models.knowledge_graph import ConceptMastery, KnowledgeNode
from models.learning_plan import LearningPlan
from models.learning_task import LearningTask
from models.studio_integration import StudioLaunch, StudioLearningResult
from models.user import User
from routers.studio_integration import receive_result


def _request(payload: dict, secret: str, *, valid_signature: bool = True) -> Request:
    body = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not valid_signature:
        signature = "0" * 64
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
               (b"x-studio-event-id", payload["event_id"].encode()),
               (b"x-studio-timestamp", timestamp.encode()), (b"x-studio-signature", signature.encode())]
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request({"type": "http", "method": "POST", "path": "/api/integrations/studio/v1/learning-results",
                    "headers": headers}, receive)


def test_receiver_persists_once_and_rejects_wrong_user(tmp_path, monkeypatch):
    secret = "local-test-secret-" + "x" * 32
    monkeypatch.setattr(settings, "studio_integration_enabled", True)
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "studio_webhook_secret", secret)
    monkeypatch.setattr(settings, "studio_client_id", "test-client")
    for key in ("studio_api_url", "studio_public_url", "studio_origin", "studio_return_url", "studio_client_secret"):
        monkeypatch.setattr(settings, key, "local-test-value")

    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'studio.db'}")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        user_id, course_id, chapter_id, point_id, asset_id, launch_id = (uuid.uuid4() for _ in range(6))
        async with sessions() as db:
            db.add(User(id=user_id, name="虚构学习者", is_active=True))
            db.add(Course(id=course_id, user_id=user_id, name="测试数学", status="ACTIVE"))
            db.add(CourseContentTree(id=chapter_id, course_id=course_id, title="分数比较", level=2))
            db.add(KnowledgeNode(id=point_id, course_id=course_id, name="分数比较", content_node_id=chapter_id))
            db.add(StudioLaunch(id=launch_id, user_id=user_id, course_id=course_id,
                chapter_id=str(chapter_id), knowledge_point_id=point_id, asset_id=asset_id, asset_version=1))
            await db.commit()
        payload = {"event_id": str(uuid.uuid4()), "event_version": 1, "integration_client_id": "test-client",
            "external_user_id": str(user_id), "external_course_id": str(course_id),
            "external_chapter_id": str(chapter_id), "external_knowledge_point_id": str(point_id),
            "external_task_id": str(launch_id), "studio_session_id": str(uuid.uuid4()),
            "asset_id": str(asset_id), "asset_version": 1, "completion_status": "completed",
            "completed_tasks": ["compare"], "assessment_results": [{"evaluator_type": "rule", "result": "correct"}],
            "evidence_summary": {"attempts": 1}, "feedback_summary": "规则验证通过",
            "evaluated_at": datetime.now(timezone.utc).isoformat()}
        async with sessions() as db:
            assert (await receive_result(_request(payload, secret), db))["duplicate"] is False
        async with sessions() as db:
            assert (await receive_result(_request(payload, secret), db))["duplicate"] is True
        async with sessions() as db:
            assert await db.scalar(select(func.count(StudioLearningResult.id))) == 1
            assert await db.scalar(select(func.count(ConceptMastery.id))) == 0
        concurrent = {**payload, "event_id": str(uuid.uuid4()), "studio_session_id": str(uuid.uuid4())}
        async def deliver():
            async with sessions() as db:
                return await receive_result(_request(concurrent, secret), db)
        outcomes = await asyncio.gather(deliver(), deliver())
        assert sorted(item["duplicate"] for item in outcomes) == [False, True]
        async with sessions() as db:
            assert await db.scalar(select(func.count(StudioLearningResult.id))) == 2
            assert await db.scalar(select(func.count(ConceptMastery.id))) == 0
        invalid = {**payload, "event_id": str(uuid.uuid4()), "external_user_id": str(uuid.uuid4())}
        async with sessions() as db:
            with pytest.raises(HTTPException) as wrong_user:
                await receive_result(_request(invalid, secret), db)
            assert wrong_user.value.status_code == 422
        missing_task_launch = uuid.uuid4()
        async with sessions() as db:
            db.add(StudioLaunch(id=missing_task_launch, user_id=user_id, course_id=course_id,
                chapter_id=str(chapter_id), knowledge_point_id=point_id,
                learning_task_id=uuid.uuid4(), asset_id=asset_id, asset_version=1))
            await db.commit()
        missing_task_event = {**payload, "event_id": str(uuid.uuid4()),
            "external_task_id": str(missing_task_launch), "studio_session_id": str(uuid.uuid4())}
        async with sessions() as db:
            assert (await receive_result(_request(missing_task_event, secret), db))["accepted"] is True
        async with sessions() as db:
            pending = (await db.execute(select(StudioLearningResult).where(
                StudioLearningResult.event_id == uuid.UUID(missing_task_event["event_id"])))).scalar_one()
            assert pending.processing_status == "pending_review"
        async with sessions() as db:
            owner = await db.get(User, user_id)
            owner.is_active = False
            await db.commit()
        inactive = {**payload, "event_id": str(uuid.uuid4()), "studio_session_id": str(uuid.uuid4())}
        async with sessions() as db:
            assert (await receive_result(_request(inactive, secret), db))["accepted"] is True
        async with sessions() as db:
            held = (await db.execute(select(StudioLearningResult).where(
                StudioLearningResult.event_id == uuid.UUID(inactive["event_id"])))).scalar_one()
            assert held.processing_status == "pending_review"
            assert await db.scalar(select(func.count(ConceptMastery.id))) == 0
            owner = await db.get(User, user_id)
            owner.is_active = True
            course = await db.get(Course, course_id)
            course.status = "ARCHIVED"
            await db.commit()
        archived = {**payload, "event_id": str(uuid.uuid4()), "studio_session_id": str(uuid.uuid4())}
        async with sessions() as db:
            assert (await receive_result(_request(archived, secret), db))["accepted"] is True
        async with sessions() as db:
            held = (await db.execute(select(StudioLearningResult).where(
                StudioLearningResult.event_id == uuid.UUID(archived["event_id"])))).scalar_one()
            assert held.processing_status == "pending_review"
            course = await db.get(Course, course_id)
            course.status = "ACTIVE"
            point = await db.get(KnowledgeNode, point_id)
            point.content_node_id = None
            await db.commit()
        unmapped = {**payload, "event_id": str(uuid.uuid4()), "studio_session_id": str(uuid.uuid4())}
        async with sessions() as db:
            assert (await receive_result(_request(unmapped, secret), db))["accepted"] is True
        async with sessions() as db:
            held = (await db.execute(select(StudioLearningResult).where(
                StudioLearningResult.event_id == uuid.UUID(unmapped["event_id"])))).scalar_one()
            assert held.processing_status == "pending_review"
        async with sessions() as db:
            with pytest.raises(HTTPException) as bad_signature:
                await receive_result(_request(payload, secret, valid_signature=False), db)
            assert bad_signature.value.status_code == 401
        await engine.dispose()

    asyncio.run(run())


def test_rule_completed_studio_result_completes_only_linked_learn_task(tmp_path, monkeypatch):
    secret = "isolated-studio-webhook-" + "x" * 32
    for key, value in {
        "studio_integration_enabled": True, "auth_enabled": True,
        "studio_webhook_secret": secret, "studio_client_id": "test-client",
        "studio_api_url": "http://studio.test", "studio_public_url": "http://studio.test",
        "studio_origin": "http://lumate.test", "studio_return_url": "http://lumate.test/studio-return",
        "studio_client_secret": "test-client-secret",
    }.items():
        monkeypatch.setattr(settings, key, value)

    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'plan.db'}")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        user_id, course_id, chapter_id, point_id, asset_id, launch_id, plan_id, task_id = (uuid.uuid4() for _ in range(8))
        async with sessions() as db:
            db.add(User(id=user_id, name="虚构学习者", is_active=True))
            db.add(Course(id=course_id, user_id=user_id, name="测试数学", status="ACTIVE"))
            db.add(CourseContentTree(id=chapter_id, course_id=course_id, title="分数比较", level=2))
            db.add(KnowledgeNode(id=point_id, course_id=course_id, name="分数比较", content_node_id=chapter_id))
            db.add(LearningPlan(id=plan_id, user_id=user_id, course_id=course_id, title="互动测试计划", status="ACTIVE"))
            db.add(LearningTask(id=task_id, plan_id=plan_id, course_id=course_id,
                content_node_id=chapter_id, task_type="LEARN", title="探索分数比较", sequence=1, status="IN_PROGRESS"))
            db.add(StudioLaunch(id=launch_id, user_id=user_id, course_id=course_id,
                chapter_id=str(chapter_id), knowledge_point_id=point_id, learning_task_id=task_id,
                asset_id=asset_id, asset_version=1))
            await db.commit()
        event = {"event_id": str(uuid.uuid4()), "event_version": 1, "integration_client_id": "test-client",
            "external_user_id": str(user_id), "external_course_id": str(course_id),
            "external_chapter_id": str(chapter_id), "external_knowledge_point_id": str(point_id),
            "external_task_id": str(launch_id), "studio_session_id": str(uuid.uuid4()),
            "asset_id": str(asset_id), "asset_version": 1, "completion_status": "completed",
            "completed_tasks": ["compare"], "assessment_results": [{"evaluator_type": "rule", "result": "correct"}],
            "evidence_summary": {"correct": 1}, "feedback_summary": "规则任务已完成",
            "evaluated_at": datetime.now(timezone.utc).isoformat()}
        async with sessions() as db:
            assert (await receive_result(_request(event, secret), db))["duplicate"] is False
        async with sessions() as db:
            result = (await db.execute(select(StudioLearningResult))).scalar_one()
            task = await db.get(LearningTask, task_id)
            assert result.processing_status == "task_completed"
            assert task.status == "COMPLETED" and task.completed_at is not None
            assert await db.scalar(select(func.count(ConceptMastery.id))) == 0
        async with sessions() as db:
            assert (await receive_result(_request(event, secret), db))["duplicate"] is True
        async with sessions() as db:
            assert await db.scalar(select(func.count(StudioLearningResult.id))) == 1
        changed_launch_id = uuid.uuid4()
        async with sessions() as db:
            db.add(StudioLaunch(id=changed_launch_id, user_id=user_id, course_id=course_id,
                chapter_id=str(chapter_id), knowledge_point_id=point_id, learning_task_id=task_id,
                asset_id=asset_id, asset_version=1))
            task = await db.get(LearningTask, task_id)
            task.knowledge_point_id = str(uuid.uuid4())
            await db.commit()
        changed_task_event = {**event, "event_id": str(uuid.uuid4()),
            "external_task_id": str(changed_launch_id), "studio_session_id": str(uuid.uuid4())}
        async with sessions() as db:
            assert (await receive_result(_request(changed_task_event, secret), db))["accepted"] is True
        async with sessions() as db:
            result = (await db.execute(select(StudioLearningResult).where(
                StudioLearningResult.event_id == uuid.UUID(changed_task_event["event_id"])))).scalar_one()
            assert result.processing_status == "pending_review"
        await engine.dispose()

    asyncio.run(run())
