"""Textbook concept coverage survives capped or unavailable AI extraction."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from database import Base
from models.content import CourseContentTree
from models.course import Course
from models.knowledge_graph import KnowledgeNode
from models.user import User
from services.knowledge.textbook_coverage import backfill_existing_textbook_concepts, ensure_textbook_section_concepts


def _section(title: str, *, parent_id=None, category="textbook") -> CourseContentTree:
    return CourseContentTree(
        id=uuid.uuid4(), course_id=uuid.uuid4(), parent_id=parent_id,
        title=title, level=2, order_index=1,
        content="正数和负数可以表示具有相反意义的量。通过数轴比较它们的大小。",
        content_category=category, source_file="七年级数学上册.pdf",
    )


def _result(rows):
    return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


@pytest.mark.asyncio
async def test_every_uncovered_textbook_section_gets_a_persistent_concept():
    course_id = uuid.uuid4()
    first = _section("1.1 正数和负数")
    second = _section("2.1 正数和负数")
    for section in (first, second):
        section.course_id = course_id
    db = SimpleNamespace(
        execute=AsyncMock(side_effect=[_result([first, second]), _result([])]),
        add=MagicMock(), commit=AsyncMock(),
    )

    assert await ensure_textbook_section_concepts(db, course_id) == 2
    created = [call.args[0] for call in db.add.call_args_list]
    assert {node.content_node_id for node in created} == {first.id, second.id}
    assert all(isinstance(node, KnowledgeNode) and node.description for node in created)
    assert len({node.name for node in created}) == 2  # same titles do not collide
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_existing_link_is_not_recreated_and_other_documents_are_unchanged():
    course_id = uuid.uuid4()
    textbook = _section("1.1 正数和负数")
    report = _section("项目概览", category="notes")
    existing = KnowledgeNode(course_id=course_id, name="正数与负数", content_node_id=textbook.id)
    db = SimpleNamespace(
        execute=AsyncMock(side_effect=[_result([textbook, report]), _result([existing])]),
        add=MagicMock(), commit=AsyncMock(),
    )

    assert await ensure_textbook_section_concepts(db, course_id) == 0
    db.add.assert_not_called()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_long_textbook_is_not_limited_by_semantic_extraction_cap():
    course_id = uuid.uuid4()
    sections = [_section(f"{index}.1 第{index}个学习概念") for index in range(1, 61)]
    db = SimpleNamespace(
        execute=AsyncMock(side_effect=[_result(sections), _result([])]),
        add=MagicMock(), commit=AsyncMock(),
    )

    assert await ensure_textbook_section_concepts(db, course_id) == 60
    assert db.add.call_count == 60


@pytest.mark.asyncio
async def test_existing_active_courses_are_backfilled_once_in_pages():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            user = User(name="Test learner")
            db.add(user)
            await db.flush()
            active = [Course(user_id=user.id, name=f"Math {index}", status="ACTIVE") for index in range(2)]
            archived = Course(user_id=user.id, name="Archived", status="ARCHIVED")
            db.add_all([*active, archived])
            await db.flush()
            for course in [*active, archived]:
                db.add(CourseContentTree(
                    course_id=course.id, title="1.1 正数和负数", level=2,
                    content="正数和负数可以表示具有相反意义的量。通过数轴比较它们的大小。",
                    content_category="textbook", source_file="七年级数学上册.pdf",
                ))
            await db.commit()

        first = await backfill_existing_textbook_concepts(factory, batch_size=1)
        second = await backfill_existing_textbook_concepts(factory, batch_size=1)
        assert first == {"courses": 2, "concepts_added": 2, "failed_courses": 0}
        assert second == {"courses": 2, "concepts_added": 0, "failed_courses": 0}
        async with factory() as db:
            concepts = list((await db.execute(select(KnowledgeNode))).scalars().all())
        assert len(concepts) == 2
        assert {node.course_id for node in concepts} == {course.id for course in active}
    finally:
        await engine.dispose()
