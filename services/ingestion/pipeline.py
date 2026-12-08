"""Unified classification pipeline — 7-step ingestion.

Step 0: Preprocessing (xxhash dedup, expanded filename regex, content heuristics)
Step 1: MIME detection (filetype → python-magic → extension)
Step 2: Content extraction (Crawl4AI → loader_dict → legacy fallbacks)
Step 3: 3-tier classification (filename regex → content heuristics → LLM)
Step 4: Course fuzzy matching (thefuzz)
Step 5: Store to ingestion_jobs table
Step 6: Dispatch to business tables (content_tree, assignments)

References:
- Crawl4AI: unified content extraction (web + PDF + HTML)
- GPT-Researcher: loader_dict for Office formats, clean_soup for HTML
- Deep-Research: token-aware content trimming (trimPrompt pattern)
- PageIndex: code-block-aware tree building, tree thinning
- Marker: filetype MIME detection pattern
- Crawl4AI: xxhash for fast content dedup
"""

import asyncio
import hashlib
import logging
import re
import uuid
from collections.abc import Mapping

import sqlalchemy as sa
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.ingestion import IngestionJob
from libs.exceptions import IngestionError, reraise_as_app_error  # noqa: F401
from config import settings
from services.upload_storage import upload_record_path

# ── Backward-compatible re-exports ──
# All public names that external code imports from this module.
from services.ingestion.classification import (  # noqa: F401
    FILENAME_PATTERNS,
    CONTENT_HEURISTICS,
    classify_by_filename,
    classify_by_content_heuristics,
    detect_mime_type,
    extract_content_with_title,
    extract_content,
    CLASSIFICATION_PROMPT,
    classify_content,
    classify_document,
    match_course,
)
from services.ingestion.canvas_ingest import (  # noqa: F401
    ingest_canvas_files,
    link_pdfs_to_canvas_topics,
)
from services.ingestion.dispatch import dispatch_content as _dispatch_content  # noqa: F401
from services.ingestion.auto_generation import (  # noqa: F401, E402
    auto_summarize_titles,
    auto_generate_notes,
    auto_generate_flashcards,
    auto_generate_quiz,
    auto_prepare,
    auto_configure_course,
    _auto_generate_learning_content,
)

logger = logging.getLogger(__name__)

# Bump when persisted course-tree semantics change. Including this version in
# the dedup digest lets an already-uploaded document be rebuilt once with the
# new chapter/section parser instead of returning its legacy noisy tree.
_INGESTION_SCHEMA_VERSION = b"document-outline-v9-general-material-profiles\0"
_PDF_EXTRACTION_REPAIR_VERSION = b"pdf-bounded-page-retry-v1\0"

_PHASE_LABELS = {
    "uploaded": "Upload received",
    "extracting": "Extracting content",
    "classifying": "Classifying material",
    "dispatching": "Building workspace artifacts",
    "embedding": "Building semantic index",
    "completed": "Ready",
    "failed": "Failed",
}

_WORKFLOW_STATE_BY_PHASE = {
    "uploaded": "UPLOADED",
    "extracting": "PARSING",
    "classifying": "CLASSIFYING",
    "dispatching": "PARSING",
    "embedding": "READY",
    "completed": "READY",
    "failed": "FAILED_RETRYABLE",
}


def _failure_code(message: str | None) -> str:
    text = (message or "").lower()
    if "outline" in text or "section" in text:
        return "STRUCTURE_DETECTION_FAILED"
    if "extract" in text or "content" in text or "page" in text:
        return "TEXT_EXTRACTION_FAILED"
    if "classif" in text:
        return "CLASSIFICATION_FAILED"
    if "file" in text or "pdf" in text or "document" in text:
        return "FILE_READ_FAILED"
    return "PROCESSING_FAILED"


def _prefer_extracted_title(job: IngestionJob, title: str | None) -> None:
    normalized = (title or "").strip()
    if job.source_type != "url" or not normalized:
        return
    if normalized == (job.url or "").strip():
        return
    job.original_filename = normalized


def _set_job_phase(
    job: IngestionJob,
    *,
    status: str,
    progress_percent: int,
    phase_label: str | None = None,
    embedding_status: str | None = None,
    nodes_created: int | None = None,
    error_message: str | None = None,
    workflow_state: str | None = None,
) -> None:
    job.status = status
    job.progress_percent = max(0, min(progress_percent, 100))
    job.phase_label = phase_label or _PHASE_LABELS.get(status)
    if embedding_status is not None:
        job.embedding_status = embedding_status
    if nodes_created is not None:
        job.nodes_created = nodes_created
    job.error_message = error_message
    job.workflow_state = workflow_state or _WORKFLOW_STATE_BY_PHASE.get(status, "PARSING")
    job.failure_code = _failure_code(error_message) if status == "failed" else None


def _count_created_nodes(dispatch_result: Mapping[str, object] | None) -> int:
    if not dispatch_result:
        return 0
    total = 0
    for value in dispatch_result.values():
        if isinstance(value, int):
            total += value
    return total


def _snapshot_job_int(job: IngestionJob, field: str, default: int = 0) -> int:
    """Read scalar job fields without triggering ORM lazy-loading after rollback."""
    raw_value = job.__dict__.get(field, default)
    if raw_value is None:
        return default
    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return default


async def _settle_failure_workflow(db: AsyncSession, job: IngestionJob) -> None:
    """Promote repeat failures to a final state without losing audit history."""
    scalar = getattr(db, "scalar", None)
    if scalar is None:
        # Lightweight test/repair-session adapters may not expose SQLAlchemy's
        # scalar helper. They can still record the retryable failure safely;
        # final-state promotion will happen on the next normal request.
        return
    # Read from the already-loaded state only.  A failed commit/flush expires
    # ORM attributes on rollback; accessing ``job.user_id`` then would trigger
    # an implicit async query outside greenlet_spawn and mask the real error
    # with a misleading 503/MissingGreenlet response.
    user_id = job.__dict__.get("user_id")
    course_id = job.__dict__.get("course_id")
    original_filename = job.__dict__.get("original_filename")
    if user_id is None or course_id is None or original_filename is None:
        return
    attempts = await scalar(
        select(sa.func.count(IngestionJob.id)).where(
            IngestionJob.user_id == user_id,
            IngestionJob.course_id == course_id,
            IngestionJob.original_filename == original_filename,
            IngestionJob.status == "failed",
        )
    )
    if int(attempts or 0) >= settings.ingestion_max_retry_attempts:
        job.workflow_state = "FAILED_FINAL"


async def _cleanup_unpublished_terminal_failure(db: AsyncSession, job: IngestionJob) -> None:
    """Remove uploads only when an entire provisional space has failed.

    A failed file inside a partly-ready or ACTIVE learning space is retained
    for recovery.  In contrast, once every current source in a SETUP space is
    terminally failed, there can be no learner-visible workspace and retaining
    the upload, extracted text, and job rows is just orphaned processing data.
    """
    if job.workflow_state != "FAILED_FINAL" or not job.course_id:
        return
    from models.course import Course
    from services.upload_storage import resolve_upload_path

    course = await db.scalar(select(Course).where(Course.id == job.course_id, Course.status == "SETUP"))
    if course is None:
        return
    current_jobs = list((await db.execute(select(IngestionJob).where(
        IngestionJob.course_id == job.course_id,
        IngestionJob.is_current_attempt.is_(True),
    ))).scalars().all())
    if not current_jobs or any(item.workflow_state != "FAILED_FINAL" for item in current_jobs):
        return

    paths = {item.file_path for item in current_jobs if item.file_path}
    for item in current_jobs:
        await db.delete(item)
    await db.delete(course)
    await db.commit()

    # A content hash/path can be shared by another course.  Only unlink a
    # managed file after confirming no surviving ingestion record references it.
    for path in paths:
        referenced = await db.scalar(select(IngestionJob.id).where(IngestionJob.file_path == path).limit(1))
        if referenced:
            continue
        resolved = resolve_upload_path(path, settings.upload_dir)
        if resolved is not None:
            try:
                resolved.unlink(missing_ok=True)
            except OSError:
                logger.exception("Failed to remove terminal failed upload: %s", resolved)


# ── Step 5 & 6: Full pipeline ──

async def run_ingestion_pipeline(
    db: AsyncSession,
    user_id: uuid.UUID,
    file_path: str | None = None,
    url: str | None = None,
    filename: str = "",
    course_id: uuid.UUID | None = None,
    file_bytes: bytes | None = None,
    pre_fetched_html: str | None = None,
    session_name: str | None = None,
) -> IngestionJob:
    """Run the full 7-step ingestion pipeline.

    Args:
        pre_fetched_html: When provided (e.g. from authenticated scraping),
            Step 2 uses this content directly instead of re-fetching the URL.
        session_name: Optional Playwright session name for authenticated
            Canvas API access during extraction.

    Returns the IngestionJob with results.
    """
    # Step 0: Content hash dedup (xxhash ~10x faster than SHA-256, ported from Crawl4AI)
    content_hash = None
    if file_bytes:
        from services.parser.english_textbook import is_english_textbook
        ingestion_version = _INGESTION_SCHEMA_VERSION
        # A re-upload of a PDF that was processed before the bounded page
        # retry repair must run the extractor again rather than be treated as
        # a duplicate of its partially extracted predecessor.
        if filename.lower().endswith(".pdf"):
            ingestion_version += _PDF_EXTRACTION_REPAIR_VERSION
        if is_english_textbook(filename):
            ingestion_version += b"english-page-complete-v1\0"
        try:
            import xxhash

            digest = xxhash.xxh64()
            digest.update(ingestion_version)
            digest.update(file_bytes)
            content_hash = digest.hexdigest()
        except ImportError:
            content_hash = hashlib.sha256(ingestion_version + file_bytes).hexdigest()
        # Check for duplicates
        duplicate_filters = [
            IngestionJob.content_hash == content_hash,
            IngestionJob.user_id == user_id,
            IngestionJob.status == "completed",
        ]
        if course_id:
            duplicate_filters.append(IngestionJob.course_id == course_id)

        existing = await db.execute(
            select(IngestionJob)
            .where(*duplicate_filters)
            .order_by(IngestionJob.created_at.desc())
        )
        # A completed job is only a valid dedup target if its dispatched
        # artifacts really exist. A previous concurrent SQLite transaction
        # could commit the job state while losing its content-tree writes;
        # trusting that status would make every retry silently return a
        # success with an empty workspace. Check the persisted tree before
        # short-circuiting textbook/document uploads.
        from models.content import CourseContentTree

        for dupe in existing.scalars():
            expected_tree_nodes = (dupe.dispatched_to or {}).get("content_tree", 0)
            if expected_tree_nodes:
                tree_count = await db.scalar(
                    sa.select(sa.func.count(CourseContentTree.id)).where(
                        CourseContentTree.course_id == dupe.course_id,
                        CourseContentTree.source_file == (dupe.original_filename or filename),
                    )
                )
                if tree_count < expected_tree_nodes:
                    logger.warning(
                        "Ignoring incomplete completed ingestion job %s for %s: "
                        "it reports %s content nodes but only %s are persisted; allowing retry",
                        dupe.id,
                        filename,
                        expected_tree_nodes,
                        tree_count,
                    )
                    continue
            logger.info(f"Duplicate detected: {filename} (hash: {content_hash[:12]})")
            return dupe

    # Create job
    job = IngestionJob(
        user_id=user_id,
        source_type="file" if file_path else "url",
        original_filename=filename,
        url=url,
        file_path=upload_record_path(file_path, settings.upload_dir) if file_path else None,
        content_hash=content_hash,
        course_id=course_id,
        course_preset=course_id is not None,
        status="uploaded",
        progress_percent=5,
        phase_label=_PHASE_LABELS["uploaded"],
        embedding_status="pending",
        workflow_state="UPLOADED",
    )
    db.add(job)
    await db.flush()
    await db.commit()

    extracted = ""
    extracted_title = ""
    canvas_file_urls: list[dict] = []
    canvas_quiz_questions: list[dict] = []
    canvas_assignments_data: list[dict] = []

    try:
        # Step 1: MIME detection
        if filename:
            job.mime_type = detect_mime_type(filename, file_bytes)

        # Step 2: Content extraction
        _set_job_phase(job, status="extracting", progress_percent=20)
        await db.commit()

        # For Canvas URLs with auth, prefer deep Canvas REST API extraction
        if url and session_name:
            from services.scraper.canvas_detector import detect_canvas_url as _detect
            _cinfo = _detect(url)
            if _cinfo.is_canvas:
                from services.ingestion.document_loader import (
                    _try_canvas_api_deep, CanvasAuthExpiredError,
                )
                try:
                    deep_result = await _try_canvas_api_deep(url, session_name=session_name)
                except CanvasAuthExpiredError as auth_err:
                    # httpx returned 401 — session cookies may not work outside a real
                    # browser context (common with SSO/Okta-based Canvas logins).
                    # Try Playwright-based HTML extraction as a fallback before failing.
                    logger.warning(
                        "Canvas API returned 401 for %s (httpx). Trying Playwright fallback.",
                        url,
                    )
                    _playwright_fallback_ok = False
                    try:
                        from services.browser.automation import fetch_with_browser
                        from services.ingestion.document_loader import (
                            clean_soup_canvas_aware,
                            get_text_from_soup,
                        )
                        from bs4 import BeautifulSoup

                        fallback_html = await fetch_with_browser(url, session_name=session_name)
                        if fallback_html and len(fallback_html) > 200:
                            soup = BeautifulSoup(fallback_html, "lxml")
                            soup = clean_soup_canvas_aware(soup)
                            fallback_text = get_text_from_soup(soup)
                            if fallback_text:
                                extracted = fallback_text
                                _playwright_fallback_ok = True
                                logger.info(
                                    "Canvas Playwright fallback succeeded: %d chars for %s",
                                    len(extracted), url,
                                )
                    except Exception as fb_exc:
                        logger.debug("Canvas Playwright fallback also failed: %s", fb_exc)

                    if not _playwright_fallback_ok:
                        # Both approaches failed — mark session as expired and fail the job.
                        try:
                            from models.scrape import AuthSession
                            auth_result = await db.execute(
                                select(AuthSession).where(
                                    AuthSession.session_name == session_name,
                                    AuthSession.is_valid == True,  # noqa: E712
                                )
                            )
                            auth_session = auth_result.scalar_one_or_none()
                            if auth_session:
                                auth_session.is_valid = False
                                logger.info("Marked auth session %s as invalid", session_name)
                        except (sa.exc.SQLAlchemyError, OSError) as e:
                            logger.debug("Failed to invalidate auth session: %s", e)
                        _set_job_phase(
                            job,
                            status="failed",
                            progress_percent=20,
                            embedding_status="failed",
                            error_message=str(auth_err),
                        )
                        await db.commit()
                        return job
                else:
                    if deep_result:
                        extracted = deep_result.content
                        canvas_file_urls = deep_result.file_urls
                        canvas_quiz_questions = deep_result.quiz_questions
                        canvas_assignments_data = deep_result.assignments_data
                        logger.info(
                            "Canvas deep extraction: %d chars, %d pages, %d modules, %d files, %d quiz questions",
                            len(extracted), deep_result.pages_fetched,
                            deep_result.modules_found, len(canvas_file_urls),
                            len(canvas_quiz_questions),
                        )
                        # Auto-update course name from Canvas extraction
                        if deep_result.title and job.course_id:
                            try:
                                from models.course import Course
                                course_result = await db.execute(
                                    sa.select(Course).where(Course.id == job.course_id)
                                )
                                course_obj = course_result.scalar_one_or_none()
                                name_is_user_selected = (
                                    isinstance(course_obj.metadata_, dict)
                                    and course_obj.metadata_.get("name_source") == "user"
                                ) if course_obj else False
                                if course_obj and not name_is_user_selected:
                                    course_obj.name = deep_result.title
                                    logger.info("Auto-set course name from Canvas: %s", deep_result.title)
                                elif course_obj:
                                    logger.info("Kept user-selected course name: %s", course_obj.name)
                            except (
                                sa.exc.SQLAlchemyError,
                                ValueError,
                                AttributeError,
                                TypeError,
                            ) as name_err:
                                logger.debug("Could not auto-set course name: %s", name_err)

        if not extracted and pre_fetched_html:
            # Authenticated scraping: content already fetched, parse HTML to text
            # Use Canvas-aware cleaning that preserves content containers
            from services.ingestion.document_loader import (
                clean_soup_canvas_aware,
                extract_title,
                get_text_from_soup,
            )
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(pre_fetched_html, "lxml")
            extracted_title = extract_title(soup, url=url)
            content_root = clean_soup_canvas_aware(soup)
            extracted = get_text_from_soup(content_root, title=extracted_title)
            _prefer_extracted_title(job, extracted_title)

        if not extracted:
            extracted_title, extracted = await extract_content_with_title(
                file_path, url, job.mime_type or "", session_name=session_name,
            )
            _prefer_extracted_title(job, extracted_title)
        job.extracted_markdown = extracted

        if not extracted:
            _set_job_phase(
                job,
                status="failed",
                progress_percent=20,
                embedding_status="failed",
                error_message="No content could be extracted",
            )
            await _settle_failure_workflow(db, job)
            await db.commit()
            return job

        # All extractors (Crawl4AI, Marker, and pypdf) must feed the same
        # normalized text into classification and tree construction. This is
        # especially important for Chinese PDF目录 where glyph spacing and
        # page headers otherwise hide the textbook signals.
        from services.content_text import clean_course_text, normalize_pdf_markdown
        from services.parser.english_textbook import DOCUMENT_MARKER, english_extraction_report
        # English page coordinates and boundaries are already normalized.
        # Math's digit-gap repair would join "UNIT 2\n3" into "UNIT 23".
        extension = (filename or "").lower().rsplit(".", 1)[-1]
        if not extracted.startswith(DOCUMENT_MARKER) and extension == "pdf":
            extracted = normalize_pdf_markdown(extracted) or ""
        elif not extracted.startswith(DOCUMENT_MARKER):
            # Office and text files already carry meaningful line and slide
            # boundaries. PDF digit-gap repair may join a slide number with a
            # chapter number on the next line ("Slide 3" + "01" -> "301").
            extracted = clean_course_text(extracted) or ""
        job.extracted_markdown = extracted

        english_report = english_extraction_report(extracted)
        if english_report is not None:
            job.page_stats = english_report

        # Partial extraction: some PDF pages were unreadable. Record page-level
        # statistics, strip the marker, and continue with the readable pages.
        # Only fail entirely when NOTHING could be read (handled above).
        unreadable_match = re.search(r"\[\[OPENTUTOR_UNREADABLE_PAGES:([^\]]+)\]\]", extracted)
        if unreadable_match:
            payload = unreadable_match.group(1)
            failed_csv, _, total_part = payload.partition("|")
            failed_pages: list[int] = []
            for token in failed_csv.split(","):
                token = token.strip()
                if token.isdigit():
                    failed_pages.append(int(token))
            total: int | None = None
            if total_part.startswith("total=") and total_part[6:].isdigit():
                total = int(total_part[6:])
            if total is None:
                total = failed_pages[-1] if failed_pages else len(failed_pages)
            parsed = max(total - len(failed_pages), 0)
            job.page_stats = {
                "total": total,
                "parsed": parsed,
                "failed_pages": failed_pages,
                "unit": "pages",
            }
            # Strip the marker from the extracted text before downstream steps.
            extracted = extracted.replace(unreadable_match.group(0), "")
            job.extracted_markdown = extracted
            logger.warning(
                "Partial extraction for %s: %d/%d pages parsed, failed pages: %s",
                filename, parsed, total, failed_pages[:20],
            )
            await db.commit()

        # Step 3: 3-tier classification
        _set_job_phase(job, status="classifying", progress_percent=45)
        await db.commit()
        job.content_category, job.classification_method = await classify_document(
            extracted,
            filename,
        )
        if extension in {"pdf", "doc", "docx", "ppt", "pptx", "txt", "md", "rtf", "odt"}:
            from services.ingestion.document_structure import (
                document_quality_notice,
                is_k12_textbook_document,
                is_question_only_document,
                structure_non_textbook_document,
            )
            is_k12_textbook = is_k12_textbook_document(filename, extracted)
            structure_report = {"strategy": "k12_textbook"}
            if not is_k12_textbook:
                extracted, structure_report = structure_non_textbook_document(extracted, filename)
                if is_question_only_document(filename, extracted):
                    job.content_category = "assessment"
                    job.classification_method = "document_profile"
                # Exam papers use explicit question-type boundaries. Asking a
                # general semantic model to regroup individual questions can
                # make the directory unstable and is unnecessary.
                if structure_report.get("strategy") != "assessment":
                    from services.ingestion.semantic_outline import enhance_outline_with_ai
                    extracted, ai_outline_used = await enhance_outline_with_ai(extracted, filename)
                    if ai_outline_used:
                        structure_report = {**structure_report, "ai_enhanced": True}
                # A report mentioning courses is not a textbook. Keep the
                # broad business category for compatibility, but route its
                # structure through the general material path.
                if job.content_category == "textbook":
                    job.content_category = "notes"
                    job.classification_method = "document_profile"
            job.page_stats = {**(job.page_stats or {}), "document_structure": structure_report}
            quality_notice = document_quality_notice(extracted, filename, structure_report)
            if quality_notice:
                job.page_stats = {**(job.page_stats or {}), "quality_notice": quality_notice}
            if not is_k12_textbook:
                from services.ingestion.document_structure import is_reference_only_document
                if job.content_category != "assessment" and is_reference_only_document(
                    filename, extracted,
                    low_text=bool(quality_notice and quality_notice.get("code") == "LOW_TEXT_CONTENT"),
                ):
                    job.content_category = "reference"
                    job.page_stats = {**(job.page_stats or {}), "learning_mode": "source_only"}
                    if not quality_notice:
                        job.page_stats = {**job.page_stats, "quality_notice": {
                            "code": "SOURCE_READING_ONLY",
                            "title": "这份资料已准备好精读",
                            "message": "已保留完整原文。此类资料暂不生成学习笔记、测验、闪卡或知识图谱；可打开原文，选择文段使用 AI 精读。",
                            "action": "none",
                        }}
            job.extracted_markdown = extracted
        job.workflow_state = "CLASSIFIED"
        await db.commit()

        preview_nodes = None
        if job.content_category == "textbook" and (filename or "").lower().endswith(".pdf"):
            from services.parser.pdf import _annotate_source_pages, _markdown_to_tree, assess_textbook_outline_integrity

            _set_job_phase(job, status="classifying", progress_percent=55, workflow_state="DETECTING_STRUCTURE")
            await db.commit()
            preview_nodes = await asyncio.to_thread(
                _markdown_to_tree, extracted, job.course_id or uuid.uuid4(), filename,
            )
            # The textbook preview nodes are the exact objects persisted by
            # dispatch_content. Annotate them here (rather than in the unused
            # standalone parser path) so page links survive source-TOC
            # restructuring and reach the notes viewer.
            if file_path:
                await asyncio.to_thread(_annotate_source_pages, preview_nodes, file_path)
            outline_complete, outline_report = assess_textbook_outline_integrity(
                extracted, preview_nodes,
            )
            # A missing formal TOC is not itself an ingestion failure. The
            # parser already falls back to paragraph-based sections, so keep
            # the material usable while recording the fact explicitly for the
            # creation UI. We must never invent chapter names just to make a
            # directory look complete.
            if not outline_report.get("checked"):
                outline_report = {
                    **outline_report,
                    "checked": False,
                    "no_outline": True,
                    "handling": "generated_sections_from_body",
                }
            job.page_stats = {**(job.page_stats or {}), "outline_integrity": outline_report}
            if not outline_complete:
                _set_job_phase(
                    job,
                    status="failed",
                    progress_percent=45,
                    embedding_status="failed",
                    error_message=(
                        "Textbook outline coverage is incomplete; missing sections: "
                        + ", ".join(outline_report.get("missing_sections", [])[:20])
                    ),
                )
                await _settle_failure_workflow(db, job)
                await db.commit()
                await _cleanup_unpublished_terminal_failure(db, job)
                return job

        # Step 4: Course matching (if not preset)
        if not course_id:
            matched_id = await match_course(db, filename, extracted, user_id)
            if matched_id:
                job.course_id = matched_id
        if preview_nodes is not None and job.course_id is not None:
            # A no-preset import may not have a course id when its preview is
            # parsed. Rebind these detached tree rows after matching so the
            # exact validated parse can be reused for persistence.
            for node in preview_nodes:
                node.course_id = job.course_id

        # Step 5: Status update
        _set_job_phase(job, status="dispatching", progress_percent=70)
        await db.commit()

        # Step 6: Dispatch to business tables
        dispatch_result = await _dispatch_content(db, job, parsed_nodes=preview_nodes)
        job.dispatched = True
        job.dispatched_to = dispatch_result
        text_categories = {
            "lecture_slides", "textbook", "notes", "syllabus",
            "assignment", "exam_schedule",
        }
        # Classification is advisory, not a gate to material usability. Every
        # supported document with extracted text must either create a learning
        # tree or surface a clear retryable extraction message; it must never
        # be marked completed with zero learnable content.
        learning_document_source = (filename or "").lower().endswith(
            (".pdf", ".docx", ".doc", ".pptx", ".ppt", ".txt", ".md", ".html", ".htm", ".odt", ".rtf")
        )
        if (job.content_category in text_categories or learning_document_source) and not (dispatch_result or {}).get("content_tree"):
            _set_job_phase(
                job,
                status="failed",
                progress_percent=70,
                embedding_status="failed",
                nodes_created=0,
                error_message=(
                    "未检测到可学习正文或目录。请上传包含正文内容的文件；"
                    "没有正式目录的材料会按正文自动分段。"
                ),
            )
            await _settle_failure_workflow(db, job)
            await db.commit()
            await _cleanup_unpublished_terminal_failure(db, job)
            return job
        nodes_created = _count_created_nodes(dispatch_result)
        needs_embedding = bool((dispatch_result or {}).get("content_tree"))
        if needs_embedding:
            # The learner can use the material as soon as dispatch succeeds.
            # Vector indexing is an optional background enhancement and must
            # never leave a textbook visually "processing" forever.
            _set_job_phase(
                job,
                status="completed",
                progress_percent=100,
                embedding_status="pending",
                nodes_created=nodes_created,
            )
        else:
            _set_job_phase(
                job,
                status="completed",
                progress_percent=100,
                embedding_status="completed",
                nodes_created=nodes_created,
            )
        await db.commit()
        if job.course_id:
            from services.studio_mapping_notify import schedule_studio_course_mapping
            schedule_studio_course_mapping(job.course_id)

    except Exception as e:
        # Intentional catch-all: never let unexpected errors bypass job state
        # persistence; all failures must resolve to a terminal "failed" job.
        try:
            await db.rollback()
        except (sa.exc.SQLAlchemyError, OSError):
            logger.debug("Rollback after ingestion failure also failed", exc_info=True)
        last_progress = _snapshot_job_int(job, "progress_percent", 0)
        last_nodes = _snapshot_job_int(job, "nodes_created", 0)
        _set_job_phase(
            job,
            status="failed",
            progress_percent=last_progress,
            embedding_status="failed",
            nodes_created=last_nodes,
            error_message=str(e)[:500],
        )
        await _settle_failure_workflow(db, job)
        logger.exception("Ingestion pipeline failed")
        try:
            db.add(job)
            await db.commit()
            await _cleanup_unpublished_terminal_failure(db, job)
        except (sa.exc.SQLAlchemyError, OSError):
            logger.exception("Failed to persist ingestion failure")

    await db.flush()
    # Attach discovered Canvas file URLs and quiz questions for the caller to process
    job._canvas_file_urls = canvas_file_urls if canvas_file_urls else []
    job._canvas_quiz_questions = canvas_quiz_questions if canvas_quiz_questions else []
    # Attach Canvas assignments data for deadline extraction in _dispatch_content
    job._canvas_assignments_data = canvas_assignments_data if canvas_assignments_data else []
    return job
