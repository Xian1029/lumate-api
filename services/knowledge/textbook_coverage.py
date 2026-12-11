"""Ensure every readable textbook lesson has a persistent concept anchor."""

from __future__ import annotations

import logging
import re
import uuid
import asyncio

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from models.content import CourseContentTree
from models.knowledge_graph import KnowledgeNode
from services.knowledge.content_linking import is_learnable_curriculum_node
from services.learning_progress import learnable_leaf_nodes

_NUMBERING = re.compile(r"^\s*(?:\d+(?:[.．]\d+)*[.．、:：\s-]*|第[一二三四五六七八九十百\d]+[章节][、:：\s-]*)")
_GENERIC = re.compile(r"^(?:阅读与思考|思考|探究|小结|复习|练习|活动|学习任务|知识点)$")
_MARKUP = re.compile(r"[#*_`<>]+")
logger = logging.getLogger(__name__)


def _source_excerpt(content: str, limit: int) -> str:
    """Use readable source text as evidence, without inventing a lesson summary."""
    from services.content_text import has_unreadable_text

    for line in content.splitlines():
        clean = re.sub(r"\s+", " ", _MARKUP.sub("", line)).strip(" ：:、，。-–")
        if len(clean) >= 8 and not has_unreadable_text(clean):
            return clean[:limit]
    return ""


def _concept_label(section: CourseContentTree) -> str:
    title = _NUMBERING.sub("", section.title or "").strip(" ：:、，。-–")
    if not title or _GENERIC.fullmatch(title):
        # A generic navigation heading is not a knowledge point. Use the
        # section's own readable text when the source title carries no topic.
        title = _source_excerpt(section.content or "", 70)
        title = re.split(r"[。！？；;]", title, maxsplit=1)[0].strip()
    return title[:190]


async def ensure_textbook_section_concepts(db: AsyncSession, course_id: uuid.UUID) -> int:
    """Fill uncovered textbook leaves after semantic extraction; safe to repeat.

    Semantic LOOM extraction is capped for cost and may fail altogether. Every
    readable textbook leaf still needs an explicit, durable content-node link.
    Other document profiles keep their existing graph behavior.
    """
    # Several API pods may backfill on the same deployment. Serialize each
    # course on PostgreSQL so they cannot read the same gap and insert twice.
    bind = getattr(db, "bind", None)
    if bind is not None and bind.dialect.name == "postgresql":
        lock_key = (course_id.int ^ (course_id.int >> 64) ^ 0x4C554D415445) & ((1 << 63) - 1)
        await db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": lock_key})
    content = (await db.execute(select(CourseContentTree).where(CourseContentTree.course_id == course_id))).scalars().all()
    sections = [
        node for node in learnable_leaf_nodes(content)
        if (node.content_category or "").lower() == "textbook"
        and is_learnable_curriculum_node(node)
    ]
    if not sections:
        return 0

    concepts = (await db.execute(select(KnowledgeNode).where(KnowledgeNode.course_id == course_id))).scalars().all()
    covered = {node.content_node_id for node in concepts if node.content_node_id is not None}
    used_names = {node.name.casefold() for node in concepts}
    by_id = {node.id: node for node in content}
    added = 0
    unreadable = 0
    for section in sections:
        if section.id in covered:
            continue
        label = _concept_label(section)
        if not label:
            # The source has no readable topic; do not publish a fabricated
            # knowledge point from a corrupted or image-only section.
            unreadable += 1
            continue
        if label.casefold() in used_names:
            parent = by_id.get(section.parent_id)
            chapter = _NUMBERING.sub("", parent.title).strip() if parent else ""
            label = f"{chapter}：{label}"[:190] if chapter else label
        if label.casefold() in used_names:
            label = f"{label[:175]}（{section.id.hex[:8]}）"
        description = _source_excerpt(section.content or "", 450)
        db.add(KnowledgeNode(
            course_id=course_id,
            content_node_id=section.id,
            name=label,
            description=description or None,
            metadata_={"source": "textbook_section_coverage", "bloom_level": 2,
                       "bloom_label": "understand", "source_section_id": str(section.id)},
        ))
        covered.add(section.id)
        used_names.add(label.casefold())
        added += 1
    if added:
        await db.commit()
    if unreadable:
        logger.warning("Textbook course %s has %d sections without readable concept text", course_id, unreadable)
    return added


async def backfill_existing_textbook_concepts(db_factory, *, batch_size: int = 20) -> dict[str, int]:
    """Walk existing active courses in small pages; resume safely after restarts.

    No LLM calls, no changes to source text or learner mastery. A fresh scan
    after a restart skips already linked sections and can retry failed courses.
    """
    from models.course import Course

    last_course_id = None
    totals = {"courses": 0, "concepts_added": 0, "failed_courses": 0}
    while True:
        async with db_factory() as db:
            query = (
                select(CourseContentTree.course_id)
                .join(Course, Course.id == CourseContentTree.course_id)
                .where(CourseContentTree.content_category == "textbook", Course.status == "ACTIVE")
                .distinct().order_by(CourseContentTree.course_id).limit(batch_size)
            )
            if last_course_id is not None:
                query = query.where(CourseContentTree.course_id > last_course_id)
            course_ids = list((await db.execute(query)).scalars().all())
        if not course_ids:
            break
        for course_id in course_ids:
            try:
                async with db_factory() as db:
                    totals["concepts_added"] += await ensure_textbook_section_concepts(db, course_id)
                totals["courses"] += 1
            except Exception:
                totals["failed_courses"] += 1
                logger.exception("Textbook concept backfill failed for course %s", course_id)
        last_course_id = course_ids[-1]
        logger.info("Textbook concept backfill progress: %s", totals)
        await asyncio.sleep(0.05)  # yield to live requests between pages
    logger.info("Textbook concept backfill finished: %s", totals)
    return totals
