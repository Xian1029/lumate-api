"""Orchestrator for full auto-preparation pipeline."""

import logging
import uuid

import sqlalchemy as sa

from services.ingestion.auto_generation.notes import auto_generate_notes
from services.ingestion.auto_generation.practice import (
    auto_generate_flashcards,
    auto_generate_quiz,
)
from services.ingestion.auto_generation.configure import auto_configure_course

logger = logging.getLogger(__name__)


async def auto_prepare(
    db_factory,
    course_id: uuid.UUID,
    user_id: uuid.UUID,
) -> dict:
    """Orchestrate optional learning assets after material dispatch.

    Each step is independent -- one failure doesn't block the others or
    change the authoritative ingestion job back to a processing state.
    Runs all three concurrently for speed (30-second target).
    """
    import asyncio as _asyncio

    async def _safe_notes() -> tuple[int, str | None]:
        try:
            return (await auto_generate_notes(db_factory, course_id, user_id), None)
        except Exception as e:
            logger.exception("auto_prepare: notes step failed")
            return (0, str(e))

    async def _safe_flashcards() -> tuple[int, str | None]:
        try:
            return (await auto_generate_flashcards(db_factory, course_id, user_id), None)
        except Exception as e:
            logger.exception("auto_prepare: flashcards step failed")
            return (0, str(e))

    async def _safe_quiz() -> tuple[int, str | None]:
        try:
            return (await auto_generate_quiz(db_factory, course_id, user_id), None)
        except Exception as e:
            logger.exception("auto_prepare: quiz step failed")
            return (0, str(e))

    def _unpack(result) -> tuple[int, str | None]:
        if isinstance(result, BaseException):
            return (0, f"Unexpected: {result}")
        return result

    # Notes are the canonical K-12 learning representation. Generate them
    # first, then derive both recall formats from the same per-section notes.
    notes_result = await _safe_notes()
    # For a question-only upload, cards must be tagged with the semantic
    # concepts extracted from its stems. Other document profiles retain their
    # existing preparation order.
    async with db_factory() as db:
        from models.content import CourseContentTree
        from sqlalchemy import select
        rows = (await db.execute(select(CourseContentTree).where(CourseContentTree.course_id == course_id))).scalars().all()
        readable_rows = [row for row in rows if row.level > 0 and len((row.content or "").strip()) >= 80]
        assessment_only = bool(readable_rows) and all(row.content_category == "assessment" for row in readable_rows)
    early_graph_count: int | None = None
    if assessment_only:
        try:
            from services.loom_graph import build_course_graph
            early_graph_count = await build_course_graph(db_factory, course_id)
        except (ImportError, sa.exc.SQLAlchemyError, ConnectionError, TimeoutError, ValueError, RuntimeError, OSError):
            logger.exception("auto_prepare: assessment graph building failed")
            early_graph_count = 0
    results = await _asyncio.gather(
        _safe_flashcards(), _safe_quiz(),
        return_exceptions=True,
    )
    n_count, n_err = _unpack(notes_result)
    f_count, f_err = _unpack(results[0])
    q_count, q_err = _unpack(results[1])
    summary: dict = {
        "notes": n_count,
        "flashcards": f_count,
        "quiz": q_count,
    }
    errors: dict[str, str] = {}
    if n_err:
        errors["notes"] = n_err
    if f_err:
        errors["flashcards"] = f_err
    if q_err:
        errors["quiz"] = q_err
    if errors:
        summary["errors"] = errors

    # Auto-configure: analyze content -> select layout -> generate welcome message
    try:
        config = await auto_configure_course(db_factory, course_id, summary)
        summary["auto_configured"] = bool(config)
    except (sa.exc.SQLAlchemyError, ConnectionError, TimeoutError, ValueError, RuntimeError, OSError):
        logger.exception("auto_prepare: auto-configure step failed")
        summary["auto_configured"] = False

    # Reading-only files have no study concepts to map. Keep their source
    # available without inventing a knowledge graph from report headings.
    async with db_factory() as db:
        from models.content import CourseContentTree
        from services.content_text import is_assessment_content
        from services.knowledge.content_linking import is_learnable_curriculum_node
        from services.learning_progress import learnable_leaf_nodes
        from sqlalchemy import select
        rows = (await db.execute(select(CourseContentTree).where(CourseContentTree.course_id == course_id))).scalars().all()
        # Short but readable textbook lessons still need concept coverage;
        # question generation's 80-character threshold must not suppress it.
        has_textbook_sections = any(
            (row.content_category or "").lower() == "textbook"
            and is_learnable_curriculum_node(row)
            for row in learnable_leaf_nodes(rows)
        )
        has_study_material = has_textbook_sections or any(is_assessment_content(
            row.title, row.content, content_category=row.content_category,
            level=row.level, source_file=row.source_file,
        ) for row in rows)

    # LOOM: Build knowledge concept graph from content
    if not has_study_material:
        summary["loom_concepts"] = 0
        return summary
    if early_graph_count is not None:
        summary["loom_concepts"] = early_graph_count
    else:
        try:
            from services.loom_graph import build_course_graph
            summary["loom_concepts"] = await build_course_graph(db_factory, course_id)
        except ImportError:
            logger.debug("LOOM module not available, skipping graph building")
            summary["loom_concepts"] = 0
        except (sa.exc.SQLAlchemyError, ConnectionError, TimeoutError, ValueError, RuntimeError, OSError):
            logger.exception("auto_prepare: LOOM graph building failed")
            summary["loom_concepts"] = 0

    logger.info("auto_prepare complete for course %s: %s", course_id, summary)
    return summary
