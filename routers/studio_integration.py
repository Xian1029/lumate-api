from fastapi.responses import Response
"""Opt-in, server-to-server Studio integration for isolated testing."""

import asyncio
import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime
from urllib.parse import urljoin

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, or_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from services.studio_concept_evidence import concept_task_ids
from config import settings
from database import get_db
from models.content import CourseContentTree
from models.course import Course
from models.ingestion import IngestionJob
from models.knowledge_graph import KnowledgeNode
from models.learning_task import LearningTask
from models.learning_plan import LearningPlan
from models.studio_integration import StudioLaunch, StudioLearningResult
from models.user import User
from services.auth.dependency import get_current_user, require_super_admin
from services.studio_config import public_status, reload_studio_config, save_studio_config, validate_url
from services.course_access import get_course_or_404
from services.learning_plans.task_service import LearningTaskService, LearningTaskTransitionError

router = APIRouter()
provision_auth = HTTPBasic(auto_error=False)
MAX_EVENT_BYTES = 65_536

class StudioAdminConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    api_url: str = Field(max_length=500)
    public_url: str = Field(max_length=500)
    client_id: str = Field(min_length=1, max_length=100)
    origin: str = Field(max_length=500)
    return_url: str = Field(max_length=500)
    client_secret: str | None = Field(default=None, max_length=512)
    webhook_secret: str | None = Field(default=None, max_length=512)


@router.get("/admin/config")
async def get_studio_admin_config(_: User = Depends(require_super_admin)):
    return public_status()


@router.put("/admin/config")
async def put_studio_admin_config(body: StudioAdminConfig, _: User = Depends(require_super_admin)):
    values = {
        "studio_integration_enabled": body.enabled,
        "studio_api_url": validate_url(body.api_url, "Studio API 地址"),
        "studio_public_url": validate_url(body.public_url, "Studio 访问地址"),
        "studio_client_id": body.client_id.strip(),
        "studio_origin": validate_url(body.origin, "Lumate 来源地址"),
        "studio_return_url": validate_url(body.return_url, "返回地址"),
    }
    if not values["studio_client_id"]:
        raise HTTPException(422, "客户端标识不能为空")
    current = public_status()
    if body.client_secret:
        values["studio_client_secret"] = body.client_secret.strip()
    if body.webhook_secret:
        values["studio_webhook_secret"] = body.webhook_secret.strip()
    if body.enabled and (not (body.client_secret or current["client_secret_configured"])
                         or not (body.webhook_secret or current["webhook_secret_configured"])):
        raise HTTPException(422, "启用前请填写客户端密钥和 Webhook 签名密钥")
    if body.webhook_secret and len(body.webhook_secret.strip()) < 32:
        raise HTTPException(422, "Webhook 签名密钥至少需要 32 个字符")
    if body.client_secret and len(body.client_secret.strip()) < 16:
        raise HTTPException(422, "客户端密钥至少需要 16 个字符")
    return save_studio_config(values)


@router.post("/admin/test")
async def test_studio_admin_config(_: User = Depends(require_super_admin)):
    status = public_status()
    if not status["api_url"] or not status["client_id"] or not status["client_secret_configured"]:
        raise HTTPException(422, "请先保存 Studio API 地址、客户端标识和密钥")
    try:
        async with httpx.AsyncClient(timeout=8, auth=(settings.studio_client_id, settings.studio_client_secret)) as client:
            health = await client.get(settings.studio_api_url.rstrip("/") + "/health")
            auth_check = await client.get(settings.studio_api_url.rstrip("/") + "/api/integrations/v1/assets")
    except httpx.HTTPError as exc:
        raise HTTPException(502, "无法连接 Studio，请检查地址和网络") from exc
    if health.status_code != 200:
        raise HTTPException(502, "Studio 服务未就绪")
    if auth_check.status_code in {401, 403}:
        raise HTTPException(502, "客户端标识、密钥或权限范围不匹配")
    if auth_check.status_code != 400:
        raise HTTPException(502, "Studio 集成接口未就绪，请检查配对模式与服务地址")
    return {"ok": True, "message": "Studio 已连接，客户端认证通过"}

class ProvisionAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=64, pattern=r"^(?:[A-Za-z0-9_\-]+|[^\s@]+@[^\s@]+\.[^\s@]+)$")
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=100)
    role: str = Field(pattern="^(student|teacher)$")

@router.post("/provision-account", status_code=201)
async def provision_account(body: ProvisionAccountRequest, credentials: HTTPBasicCredentials | None = Depends(provision_auth), db: AsyncSession = Depends(get_db)):
    require_studio()
    if not credentials or not hmac.compare_digest(credentials.username, settings.studio_client_id) or not hmac.compare_digest(credentials.password, settings.studio_client_secret):
        raise HTTPException(401, "互动平台服务认证失败", headers={"WWW-Authenticate":"Basic"})
    username=body.username.strip().lower()
    existing=(await db.execute(select(User).where(User.username==username))).scalar_one_or_none()
    if existing:
        raise HTTPException(409, "Lumate 用户名已存在")
    from services.auth.password import hash_password
    user=User(username=username,email=username if "@" in username else None,name=body.name,role=body.role,hashed_password=hash_password(body.password),must_change_password=True)
    db.add(user)
    try:
        await db.commit();await db.refresh(user)
    except IntegrityError as exc:
        await db.rollback();raise HTTPException(409,"Lumate 账号已存在") from exc
    return {"id":str(user.id),"username":user.username,"role":user.role}


class ProvisionPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=8, max_length=128)


async def _authenticate_studio_provisioner(credentials: HTTPBasicCredentials | None) -> None:
    require_studio()
    if not credentials or not hmac.compare_digest(credentials.username, settings.studio_client_id) or not hmac.compare_digest(credentials.password, settings.studio_client_secret):
        raise HTTPException(401, "互动平台服务认证失败", headers={"WWW-Authenticate":"Basic"})


@router.post("/provision-account/{user_id}/password")
async def provision_account_password(user_id: uuid.UUID, body: ProvisionPasswordRequest,
                                     credentials: HTTPBasicCredentials | None = Depends(provision_auth),
                                     db: AsyncSession = Depends(get_db)):
    await _authenticate_studio_provisioner(credentials)
    user = (await db.execute(select(User).where(User.id == user_id, User.role.in_(["student", "teacher"])))).scalar_one_or_none()
    if user is None:
        raise HTTPException(404, "已关联的 Lumate 账号不存在")
    from services.auth.password import hash_password
    user.hashed_password = hash_password(body.password)
    user.must_change_password = False
    from models.user import UserSession
    await db.execute(UserSession.__table__.delete().where(UserSession.user_id == user.id))
    await db.commit()
    return {"updated": True}


class ProvisionAccountStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


@router.patch("/provision-account/{user_id}/status")
async def provision_account_status(user_id: uuid.UUID, body: ProvisionAccountStatusRequest,
                                   credentials: HTTPBasicCredentials | None = Depends(provision_auth),
                                   db: AsyncSession = Depends(get_db)):
    await _authenticate_studio_provisioner(credentials)
    user = (await db.execute(select(User).where(User.id == user_id, User.role.in_(["student", "teacher"])))).scalar_one_or_none()
    if user is None:
        raise HTTPException(404, "已关联的 Lumate 账号不存在")
    user.is_active = body.active
    if not body.active:
        from models.user import UserSession
        await db.execute(UserSession.__table__.delete().where(UserSession.user_id == user.id))
    await db.commit()
    return {"id": str(user.id), "is_active": user.is_active}


@router.delete("/provision-account/{user_id}", status_code=204)
async def provision_account_delete(user_id: uuid.UUID,
                                   credentials: HTTPBasicCredentials | None = Depends(provision_auth),
                                   db: AsyncSession = Depends(get_db)):
    await _authenticate_studio_provisioner(credentials)
    user = (await db.execute(select(User).where(User.id == user_id, User.role.in_(["student", "teacher"])))).scalar_one_or_none()
    if user is None:
        raise HTTPException(404, "已关联的 Lumate 账号不存在")
    # Refuse permanent deletion whenever another table retains user-owned data.
    # Sessions are disposable authentication state; all other related rows may be historical evidence.
    import models  # noqa: F401 — register every mapped table before inspecting references.
    from database import Base
    for table in Base.metadata.tables.values():
        if table.name == "user_sessions":
            continue
        for foreign_key in table.foreign_keys:
            if foreign_key.target_fullname != "users.id":
                continue
            related = await db.scalar(select(func.count()).select_from(table).where(table.c[foreign_key.parent.name] == user.id))
            if related:
                raise HTTPException(409, "该 Lumate 账号已有学习或关联数据，不能永久删除；请停用账号以保留历史记录")
    from models.user import UserSession
    await db.execute(UserSession.__table__.delete().where(UserSession.user_id == user.id))
    await db.delete(user)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(409, "该 Lumate 账号仍有关联数据，不能永久删除；请停用账号") from exc


class MatchPublishedAssetRequest(BaseModel):
    title: str = Field(max_length=120)
    subject: str = Field(max_length=40)
    concepts: list[str] = Field(max_length=30)


@router.get("/catalog/users")
async def studio_catalog_users(search: str = "", credentials: HTTPBasicCredentials | None = Depends(provision_auth),
                               db: AsyncSession = Depends(get_db)):
    """Active Lumate users with courses, for an administrator's explicit owner selection."""
    await _authenticate_studio_provisioner(credentials)
    if len(search) > 80:
        raise HTTPException(400, "用户名搜索词过长")
    query = select(User.id, User.name, User.username, func.count(Course.id)).join(
        Course, Course.user_id == User.id).where(
        User.is_active.is_(True), Course.status == "ACTIVE", Course.deleted_at.is_(None))
    if search.strip():
        term = "%" + search.strip() + "%"
        query = query.where(or_(User.name.ilike(term), User.username.ilike(term)))
    rows = (await db.execute(query.group_by(User.id, User.name, User.username)
                             .order_by(User.name, User.username).limit(100))).all()
    return {"items": [{"id": str(user_id), "name": name or "未命名用户",
                       "username": username or "", "course_count": count}
                      for user_id, name, username, count in rows]}


@router.get("/catalog")
async def studio_catalog(search: str = "", course_id: uuid.UUID | None = None, owner_id: uuid.UUID | None = None,
                         credentials: HTTPBasicCredentials | None = Depends(provision_auth),
                         db: AsyncSession = Depends(get_db)):
    """Names and stable IDs for a Studio administrator to verify mappings.

    This service-only endpoint exposes no course body, learner identity or mastery.
    Deleted and inactive courses are excluded; a selected course returns its
    chapter titles and knowledge graph labels for a guided mapping form.
    """
    await _authenticate_studio_provisioner(credentials)
    if len(search) > 80:
        raise HTTPException(400, "课程搜索词过长")
    base = select(Course, User).join(User, User.id == Course.user_id).where(
        Course.status == "ACTIVE", Course.deleted_at.is_(None))
    if course_id is not None:
        selected = (await db.execute(base.where(Course.id == course_id,
                                               *([Course.user_id == owner_id] if owner_id else [])))).one_or_none()
        if selected is None:
            raise HTTPException(404, "课程不存在")
        course, owner = selected
        chapters = (await db.execute(select(CourseContentTree)
            .where(CourseContentTree.course_id == course_id)
            .order_by(CourseContentTree.level, CourseContentTree.order_index, CourseContentTree.created_at))).scalars().all()
        points = (await db.execute(select(KnowledgeNode)
            .where(KnowledgeNode.course_id == course_id)
            .order_by(KnowledgeNode.name).limit(500))).scalars().all()
        uploads = (await db.execute(select(IngestionJob)
            .where(IngestionJob.course_id == course_id, IngestionJob.user_id == course.user_id,
                   IngestionJob.source_type == "file", IngestionJob.is_current_attempt.is_(True))
            .order_by(IngestionJob.created_at.desc()).limit(100))).scalars().all()
        chapter_by_id = {item.id: item for item in chapters}
        def source_for(node_id: uuid.UUID | None) -> str:
            seen: set[uuid.UUID] = set()
            while node_id and node_id not in seen:
                seen.add(node_id)
                node = chapter_by_id.get(node_id)
                if node is None:
                    break
                if node.source_file:
                    return node.source_file
                node_id = node.parent_id
            return ""
        return {"course": {"id": str(course.id), "name": course.name,
                           "owner_name": owner.name or "未命名用户", "owner_username": owner.username or "",
                           "owner_id": str(owner.id)},
                "uploads": [{"id": str(item.id), "filename": item.original_filename or "未命名资料",
                             "status": item.status} for item in uploads],
                "chapters": [{"id": str(item.id), "title": item.title, "level": item.level,
                              "source_file": source_for(item.id),
                              "parent_id": str(item.parent_id) if item.parent_id else None} for item in chapters[:500]],
                "points": [{"id": str(item.id), "name": item.name,
                            "source_file": source_for(item.content_node_id),
                            "chapter_id": str(item.content_node_id) if item.content_node_id else None} for item in points]}
    if owner_id is not None:
        base = base.where(Course.user_id == owner_id)
    if search.strip():
        term = "%" + search.strip() + "%"
        base = base.where(or_(Course.name.ilike(term), User.name.ilike(term), User.username.ilike(term)))
    courses = (await db.execute(base.order_by(Course.updated_at.desc()).limit(100))).all()
    return {"items": [{"id": str(item.id), "name": item.name,
                       "owner_name": owner.name or "未命名用户", "owner_username": owner.username or "",
                       "owner_id": str(owner.id), "updated_at": item.updated_at.isoformat() if item.updated_at else None}
                      for item, owner in courses]}


@router.get("/catalog/labels")
async def studio_catalog_labels(course_ids: str = "", point_ids: str = "",
                                credentials: HTTPBasicCredentials | None = Depends(provision_auth),
                                db: AsyncSession = Depends(get_db)):
    """Resolve stored mapping IDs to readable names without returning course text."""
    await _authenticate_studio_provisioner(credentials)
    def parse_ids(value: str) -> list[uuid.UUID]:
        parts = [part for part in value.split(",") if part]
        if len(parts) > 100:
            raise HTTPException(400, "一次最多查询 100 个编号")
        try:
            return [uuid.UUID(part) for part in parts]
        except ValueError as exc:
            raise HTTPException(400, "编号格式无效") from exc
    courses_requested, points_requested = parse_ids(course_ids), parse_ids(point_ids)
    if not courses_requested:
        return {"courses": [], "points": []}
    active = select(Course, User).join(User, User.id == Course.user_id).where(
        Course.id.in_(courses_requested), Course.status == "ACTIVE", Course.deleted_at.is_(None))
    courses = (await db.execute(active)).all()
    allowed = [course.id for course, _ in courses]
    points = (await db.execute(select(KnowledgeNode).where(
        KnowledgeNode.course_id.in_(allowed), KnowledgeNode.id.in_(points_requested)))).scalars().all() if allowed and points_requested else []
    return {"courses": [{"id": str(course.id), "name": course.name,
                         "owner_name": owner.name or "未命名用户", "owner_username": owner.username or "",
                         "owner_id": str(owner.id)}
                        for course, owner in courses],
            "points": [{"id": str(point.id), "name": point.name, "course_id": str(point.course_id)}
                       for point in points]}


@router.post("/published-asset-matches")
async def match_published_asset(body: MatchPublishedAssetRequest,
                                credentials: HTTPBasicCredentials | None = Depends(provision_auth),
                                db: AsyncSession = Depends(get_db)):
    await _authenticate_studio_provisioner(credentials)
    import re
    import unicodedata
    def normalized(value):
        value = unicodedata.normalize("NFKC", value or "")
        return re.sub(r"[\s\d.、：:《》()（）及与的]|法则|性质", "", value)
    def related(concept, value):
        a, b = normalized(concept), normalized(value)
        return bool(a and b and (a == b or min(len(a), len(b)) >= 4 and (a in b or b in a)))
    rows = (await db.execute(select(KnowledgeNode, CourseContentTree, Course)
        .join(Course, Course.id == KnowledgeNode.course_id)
        .join(CourseContentTree, CourseContentTree.id == KnowledgeNode.content_node_id)
        .where(Course.status == "ACTIVE", Course.deleted_at.is_(None),
               CourseContentTree.course_id == Course.id))).all()
    matches = []
    for point, chapter, course in rows:
        # Cross-subject titles are never evidence for an automatic mapping.
        corpus = course.name + " " + (course.description or "")
        known = [v for v in ["数学", "语文", "物理", "英语", "化学", "生物", "历史", "地理"] if v in corpus]
        if known and body.subject not in known:
            continue
        labels = [c for c in body.concepts if related(c, point.name)]
        if labels:
            matches.append({"course_id": str(course.id), "chapter_id": str(chapter.id),
                "point_id": str(point.id), "point_name": point.name, "chapter_title": chapter.title,
                "concepts": labels, "evidence": "normalized_concept_or_chapter_title"})
    # A chapter may exist before concept extraction has populated its knowledge nodes.
    # Register only concepts literally evidenced in a leaf chapter, without mastery data.
    chapters = (await db.execute(select(CourseContentTree, Course).join(Course, Course.id == CourseContentTree.course_id)
        .where(Course.status == "ACTIVE", Course.deleted_at.is_(None)))).all()
    parents = {chapter.parent_id for chapter, _ in chapters if chapter.parent_id}
    for chapter, course in chapters:
        if chapter.id in parents or not chapter.content:
            continue
        known = [v for v in ["数学", "语文", "物理", "英语", "化学", "生物", "历史", "地理"] if v in course.name]
        if known and body.subject not in known:
            continue
        evidence = normalized(chapter.content)
        for concept in body.concepts:
            key = normalized(concept)
            if len(key) < 4 or key not in evidence:
                continue
            if any(m["course_id"] == str(course.id) and concept in m["concepts"] for m in matches):
                continue
            point = (await db.execute(select(KnowledgeNode).where(KnowledgeNode.course_id == course.id, KnowledgeNode.name == concept))).scalar_one_or_none()
            if point and point.content_node_id != chapter.id:
                continue
            if not point:
                point = KnowledgeNode(course_id=course.id, content_node_id=chapter.id, name=concept,
                    description="已审核互动课件的教学概念；在本章节正文中核验。", metadata_={"source":"reviewed_asset_literal_evidence", "mastery_inferred":False})
                db.add(point)
                await db.flush()
            matches.append({"course_id": str(course.id), "chapter_id": str(chapter.id), "point_id": str(point.id),
                "point_name": point.name, "chapter_title": chapter.title, "concepts": [concept], "evidence":"literal_leaf_chapter_content"})
    await db.commit()
    return {"matches": matches, "unmatched": [c for c in body.concepts if not any(c in m["concepts"] for m in matches)]}


def require_studio() -> None:
    reload_studio_config()
    if not settings.studio_integration_enabled:
        raise HTTPException(404, "互动学习尚未启用")
    if not (settings.auth_enabled and settings.studio_api_url and settings.studio_public_url
            and settings.studio_client_id and settings.studio_client_secret
            and settings.studio_origin and settings.studio_return_url
            and len(settings.studio_webhook_secret) >= 32):
        raise HTTPException(503, "互动学习测试配置不完整")


def verify_signature(body: bytes, event_id: str, timestamp: str, signature: str) -> None:
    try:
        uuid.UUID(event_id)
        sent_at = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise HTTPException(401, "无效的事件标识或时间戳") from exc
    if abs(int(time.time()) - sent_at) > 300 or not signature or len(signature) != 64:
        raise HTTPException(401, "签名已过期或无效")
    expected = hmac.new(settings.studio_webhook_secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.lower()):
        raise HTTPException(401, "签名无效")


class LaunchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: uuid.UUID
    chapter_id: uuid.UUID
    knowledge_point_id: uuid.UUID
    asset_id: uuid.UUID
    asset_version: int = Field(ge=1)
    learning_task_id: uuid.UUID | None = None


class ResultEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: uuid.UUID
    event_version: int = Field(ge=1, le=1)
    integration_client_id: str = Field(min_length=3, max_length=64)
    external_user_id: uuid.UUID
    external_course_id: uuid.UUID
    external_chapter_id: str = Field(max_length=64)
    external_knowledge_point_id: uuid.UUID
    external_task_id: uuid.UUID
    studio_session_id: uuid.UUID
    asset_id: uuid.UUID
    asset_version: int = Field(ge=1)
    completion_status: str = Field(pattern="^(submitted|completed)$")
    completed_tasks: list[str] = Field(max_length=100)
    assessment_results: list[dict] = Field(max_length=100)
    evidence_summary: dict
    feedback_summary: str = Field(max_length=2000)
    evaluated_at: datetime


def _studio_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.studio_api_url.rstrip("/") + "/",
        auth=(settings.studio_client_id, settings.studio_client_secret),
        trust_env=False,
        timeout=5.0,
        follow_redirects=False,
    )


async def _validate_context(db: AsyncSession, user: User, course_id: uuid.UUID,
                            chapter_id: uuid.UUID, knowledge_point_id: uuid.UUID) -> None:
    course = await get_course_or_404(db, course_id, user_id=user.id)
    if course.status != "ACTIVE":
        raise HTTPException(422, "学习空间当前不可用于互动学习")
    chapter = (await db.execute(select(CourseContentTree).where(
        CourseContentTree.id == chapter_id, CourseContentTree.course_id == course_id))).scalar_one_or_none()
    point = (await db.execute(select(KnowledgeNode).where(
        KnowledgeNode.id == knowledge_point_id, KnowledgeNode.course_id == course_id))).scalar_one_or_none()
    if not chapter or not point or point.content_node_id != chapter.id:
        # Exact content-node mapping is required until a durable chapter-to-concept
        # relation is introduced. Names must never be used as an authorization key.
        raise HTTPException(422, "知识点与章节的稳定 ID 未匹配")


def merge_asset_matches(groups: list[list[dict]]) -> list[dict]:
    """One published asset card, with all explicitly matched concept IDs preserved."""
    merged: dict[str, dict] = {}
    for group in groups:
        for asset in group:
            asset_id = asset["id"]
            if asset_id not in merged:
                item = {**asset, "knowledge_points": []}
                item["cover_url"] = "/api/integrations/studio/covers/" + str(uuid.UUID(asset_id))
                merged[asset_id] = item
            item = merged[asset_id]
            point_id = asset.get("knowledge_point_id")
            if point_id and not any(p["id"] == point_id for p in item["knowledge_points"]):
                item["knowledge_points"].append({"id": point_id, "name": asset.get("knowledge_point_name", "")})
    return list(merged.values())


@router.get("/covers/{asset_id}")
async def published_cover(asset_id: uuid.UUID):
    # Only published public covers; same-origin delivery preserves the strict browser CSP.
    require_studio()
    try:
        async with _studio_client() as client:
            response = await client.get(f"api/assets/{asset_id}/cover")
        if response.status_code == 404:
            raise HTTPException(404, "封面不存在")
        response.raise_for_status()
        mime = response.headers.get("content-type", "").split(";")[0]
        if mime not in {"image/svg+xml", "image/webp"} or len(response.content) > 524288:
            raise HTTPException(502, "封面暂不可用")
        return Response(response.content, media_type=mime, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"})
    except httpx.HTTPError as exc:
        raise HTTPException(503, "封面暂不可用") from exc


@router.get("/assets")
async def list_assets(course_id: uuid.UUID, chapter_id: uuid.UUID, knowledge_point_id: uuid.UUID,
                      user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_studio()
    await _validate_context(db, user, course_id, chapter_id, knowledge_point_id)
    try:
        async with _studio_client() as client:
            response = await client.get("api/integrations/v1/assets", params={
                "externalCourseId": str(course_id), "externalChapterId": str(chapter_id),
                "externalKnowledgePointId": str(knowledge_point_id)})
        response.raise_for_status()
        point = await db.get(KnowledgeNode, knowledge_point_id)
        return {"items": merge_asset_matches([[{**a, "knowledge_point_id": str(knowledge_point_id),
            "knowledge_point_name": point.name} for a in response.json().get("items", [])]])}
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "互动课件服务暂时不可用") from exc


@router.get("/content-assets")
async def list_content_assets(course_id: uuid.UUID, chapter_id: uuid.UUID,
                              user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_studio()
    course = await get_course_or_404(db, course_id, user_id=user.id)
    if course.status != "ACTIVE":
        raise HTTPException(422, "学习空间当前不可用于互动学习")
    chapter = (await db.execute(select(CourseContentTree).where(
        CourseContentTree.id == chapter_id, CourseContentTree.course_id == course_id))).scalar_one_or_none()
    if not chapter:
        raise HTTPException(404, "章节不存在")
    points = (await db.execute(select(KnowledgeNode).where(
        KnowledgeNode.course_id == course_id, KnowledgeNode.content_node_id == chapter_id))).scalars().all()
    semaphore = asyncio.Semaphore(4)
    try:
        async with _studio_client() as client:
            async def get_point_assets(point: KnowledgeNode) -> list[dict]:
                async with semaphore:
                    response = await client.get("api/integrations/v1/assets", params={
                        "externalCourseId": str(course_id), "externalChapterId": str(chapter_id),
                        "externalKnowledgePointId": str(point.id)})
                response.raise_for_status()
                return [{**asset, "knowledge_point_id": str(point.id), "knowledge_point_name": point.name} for asset in response.json().get("items", [])]
            groups = await asyncio.gather(*(get_point_assets(point) for point in points))
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "互动课件服务暂时不可用") from exc
    return {"items": merge_asset_matches(groups)}


@router.post("/launch")
async def launch(body: LaunchRequest, user: User = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)):
    require_studio()
    await _validate_context(db, user, body.course_id, body.chapter_id, body.knowledge_point_id)
    if body.learning_task_id:
        task = (await db.execute(select(LearningTask).join(LearningPlan).where(
            LearningTask.id == body.learning_task_id, LearningTask.course_id == body.course_id,
            LearningTask.content_node_id == body.chapter_id,
            LearningPlan.user_id == user.id, LearningPlan.course_id == body.course_id))).scalar_one_or_none()
        if (not task or task.status in {"SKIPPED", "MISSED", "COMPLETED"}
            or (task.knowledge_point_id and task.knowledge_point_id != str(body.knowledge_point_id))
            or (task.metadata_json and task.metadata_json.get("studio_asset_id")
                and task.metadata_json["studio_asset_id"] != str(body.asset_id))):
            raise HTTPException(422, "学习任务已失效")
    launch_record = StudioLaunch(user_id=user.id, course_id=body.course_id, chapter_id=str(body.chapter_id),
        knowledge_point_id=body.knowledge_point_id, learning_task_id=body.learning_task_id,
        asset_id=body.asset_id, asset_version=body.asset_version)
    db.add(launch_record)
    await db.flush()
    payload = {"externalUserId": str(user.id), "externalCourseId": str(body.course_id),
        "externalChapterId": str(body.chapter_id), "externalKnowledgePointId": str(body.knowledge_point_id),
        "externalTaskId": str(launch_record.id), "assetId": str(body.asset_id),
        "assetVersion": body.asset_version, "returnTarget": settings.studio_return_url}
    try:
        async with _studio_client() as client:
            response = await client.post("api/integrations/v1/launches", json=payload,
                headers={"X-Integration-Origin": settings.studio_origin})
        response.raise_for_status()
        result = response.json()
        entry_path = result["entry_path"]
        if not entry_path.startswith("/integrations/v1/enter?code="):
            raise ValueError("unexpected Studio entry path")
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        await db.rollback()
        raise HTTPException(503, "互动课件暂时无法启动") from exc
    await db.commit()
    return {"url": urljoin(settings.studio_public_url.rstrip("/") + "/", entry_path),
            "launch_id": str(launch_record.id)}


@router.post("/v1/learning-results")
async def receive_result(request: Request, db: AsyncSession = Depends(get_db)):
    require_studio()
    if int(request.headers.get("content-length", "0") or 0) > MAX_EVENT_BYTES:
        raise HTTPException(413, "事件过大")
    body = await request.body()
    if len(body) > MAX_EVENT_BYTES:
        raise HTTPException(413, "事件过大")
    verify_signature(body, request.headers.get("x-studio-event-id", ""),
        request.headers.get("x-studio-timestamp", ""), request.headers.get("x-studio-signature", ""))
    try:
        event = ResultEvent.model_validate_json(body)
    except ValueError as exc:
        raise HTTPException(422, "事件格式无效") from exc
    if str(event.event_id) != request.headers.get("x-studio-event-id") or event.integration_client_id != settings.studio_client_id:
        raise HTTPException(422, "事件客户端或标识不匹配")
    existing = (await db.execute(select(StudioLearningResult).where(
        StudioLearningResult.client_id == event.integration_client_id,
        StudioLearningResult.event_id == event.event_id))).scalar_one_or_none()
    if existing:
        if existing.evidence != json.loads(body):
            raise HTTPException(409, "事件 ID 对应内容已改变")
        return {"accepted": True, "duplicate": True}
    launch_record = (await db.execute(select(StudioLaunch).where(
        StudioLaunch.id == event.external_task_id))).scalar_one_or_none()
    if not launch_record or (launch_record.user_id != event.external_user_id
        or launch_record.course_id != event.external_course_id
        or launch_record.chapter_id != event.external_chapter_id
        or launch_record.knowledge_point_id != event.external_knowledge_point_id
        or launch_record.asset_id != event.asset_id
        or launch_record.asset_version != event.asset_version):
        raise HTTPException(422, "学习结果与授权启动记录不匹配")
    user = (await db.execute(select(User).where(User.id == launch_record.user_id, User.is_active.is_(True)))).scalar_one_or_none()
    course = (await db.execute(select(Course).where(Course.id == launch_record.course_id,
        Course.user_id == launch_record.user_id, Course.status == "ACTIVE"))).scalar_one_or_none()
    point = (await db.execute(select(KnowledgeNode).where(KnowledgeNode.id == launch_record.knowledge_point_id,
        KnowledgeNode.course_id == launch_record.course_id,
        KnowledgeNode.content_node_id == uuid.UUID(launch_record.chapter_id)))).scalar_one_or_none()
    record = StudioLearningResult(client_id=event.integration_client_id, event_id=event.event_id,
        launch_id=launch_record.id, studio_session_id=event.studio_session_id,
        completion_status=event.completion_status, asset_version=event.asset_version,
        evidence=json.loads(body))
    try:
        async with db.begin_nested():
            db.add(record)
            await db.flush()
        if not user:
            record.processing_status, record.processing_reason = "pending_review", "关联用户已停用或不存在"
        elif not course:
            record.processing_status, record.processing_reason = "pending_review", "学习空间已归档、删除或归属发生变化"
        elif not point:
            record.processing_status, record.processing_reason = "pending_review", "知识点与章节的关联已失效"
        elif launch_record.learning_task_id:
            task = (await db.execute(select(LearningTask).join(LearningPlan).where(
                LearningTask.id == launch_record.learning_task_id,
                LearningTask.course_id == launch_record.course_id,
                LearningPlan.user_id == launch_record.user_id,
                LearningPlan.course_id == launch_record.course_id))).scalar_one_or_none()
            if not task:
                record.processing_status, record.processing_reason = "pending_review", "关联学习任务已删除或归属发生变化"
            elif (task.content_node_id != uuid.UUID(launch_record.chapter_id)
                  or (task.knowledge_point_id and task.knowledge_point_id != str(launch_record.knowledge_point_id))):
                record.processing_status, record.processing_reason = "pending_review", "关联任务的章节或知识点已变化"
            elif task.status in {"SKIPPED", "MISSED"}:
                record.processing_status, record.processing_reason = "pending_review", "关联学习任务已取消或失效"
            elif task.status == "COMPLETED":
                record.processing_status, record.processing_reason = "recorded_only", "关联任务此前已经完成"
            elif (event.completion_status == "completed"
                and any(item.get("evaluator_type") == "rule" for item in event.assessment_results)
                and task.task_type == "LEARN"
                and (not task.metadata_json or not task.metadata_json.get("studio_asset_id")
                    or task.metadata_json.get("studio_asset_id") == str(event.asset_id))):
                try:
                    await LearningTaskService.complete_task(db, task)
                    record.processing_status = "task_completed"
                except LearningTaskTransitionError:
                    record.processing_status, record.processing_reason = "pending_review", "当前学习计划不允许自动完成任务"
            else:
                record.processing_status, record.processing_reason = "recorded_only", "未满足互动任务的完成规则"
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = (await db.execute(select(StudioLearningResult).where(
            StudioLearningResult.client_id == event.integration_client_id,
            StudioLearningResult.event_id == event.event_id))).scalar_one_or_none()
        if not existing or existing.evidence != json.loads(body):
            raise HTTPException(409, "学习会话或事件已接收")
        return {"accepted": True, "duplicate": True}
    return {"accepted": True, "duplicate": False}


@router.get("/launch-status/{launch_id}")
async def launch_status(launch_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_studio()
    record = (await db.execute(select(StudioLaunch).where(StudioLaunch.id == launch_id, StudioLaunch.user_id == user.id))).scalar_one_or_none()
    if not record:
        raise HTTPException(404, "学习入口不存在")
    await get_course_or_404(db, record.course_id, user_id=user.id)
    try:
        async with _studio_client() as client:
            response = await client.get("api/integrations/v1/learning-sessions", params={"externalUserId": str(user.id), "externalCourseId": str(record.course_id), "externalTaskId": str(record.id)})
        response.raise_for_status()
        sessions = response.json().get("items", [])
        if not sessions:
            return {"state": "missing"}
        session = sessions[0]
        return {"state": session["completion_status"], "local_status": session["local_completion_status"], "progress": session["progress"], "continue_url": settings.studio_public_url.rstrip("/") + "/#session/" + str(uuid.UUID(session["session_id"])) if session.get("resumable") else None}
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(503, "暂时无法核对学习提交状态") from exc


@router.get("/return-context/{launch_id}")
async def return_context(launch_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    require_studio()
    launch_record = (await db.execute(select(StudioLaunch).where(StudioLaunch.id == launch_id, StudioLaunch.user_id == user.id))).scalar_one_or_none()
    if not launch_record:
        raise HTTPException(404, "课程入口不存在")
    await get_course_or_404(db, launch_record.course_id, user_id=user.id)
    chapter = await db.get(CourseContentTree, uuid.UUID(launch_record.chapter_id))
    if not chapter or chapter.course_id != launch_record.course_id:
        raise HTTPException(404, "原章节已不可用")
    return {"launchId": str(launch_record.id), "courseId": str(launch_record.course_id), "chapterId": launch_record.chapter_id}


@router.get("/results")
async def list_results(course_id: uuid.UUID | None = None, launch_id: uuid.UUID | None = None, knowledge_point_id: uuid.UUID | None = None, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    require_studio()
    if course_id:
        await get_course_or_404(db, course_id, user_id=user.id)
    query = (select(StudioLearningResult, StudioLaunch)
        .join(StudioLaunch, StudioLearningResult.launch_id == StudioLaunch.id)
        .where(StudioLaunch.user_id == user.id))
    if course_id:
        query = query.where(StudioLaunch.course_id == course_id)
    if launch_id:
        query = query.where(StudioLaunch.id == launch_id)
    point = None
    if knowledge_point_id:
        point = await db.get(KnowledgeNode, knowledge_point_id)
        if not point or (course_id and point.course_id != course_id):
            return {"items": []}
        await get_course_or_404(db, point.course_id, user_id=user.id)
        query = query.where(StudioLaunch.course_id == point.course_id)
        query = query.where(or_(StudioLaunch.knowledge_point_id == knowledge_point_id,
            StudioLaunch.chapter_id == str(point.content_node_id))) if point.content_node_id else query.where(StudioLaunch.knowledge_point_id == knowledge_point_id)
    rows = (await db.execute(query.order_by(StudioLearningResult.received_at.desc()).limit(100))).all()
    if point:
        rows = [(result, launch) for result, launch in rows if launch.knowledge_point_id == point.id or concept_task_ids(result.evidence, point.name)]
    return {"items": [{"matched_knowledge_point_id": str(point.id) if point else None,
        "matched_task_ids": (concept_task_ids(result.evidence, point.name) if point.name in {"正数", "负数", "零"} else (result.evidence.get("completed_tasks") or [])) if point else [],"launch_id": str(launch.id), "completion_status": result.completion_status,
        "course_id": str(launch.course_id), "chapter_id": launch.chapter_id,
        "asset_id": str(launch.asset_id), "asset_version": launch.asset_version,
        "studio_session_id": str(result.studio_session_id),
        "report_url": settings.studio_public_url.rstrip("/") + "/#report/" + str(result.studio_session_id),
        "processing_status": result.processing_status, "processing_reason": result.processing_reason,
        "evidence": result.evidence, "received_at": result.received_at.isoformat()} for result, launch in rows]}


@router.post("/results/{launch_id}/report-launch")
async def launch_report(launch_id: uuid.UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Reauthorize a saved Studio report without trusting an old browser session."""
    require_studio()
    row = (await db.execute(select(StudioLearningResult, StudioLaunch)
        .join(StudioLaunch, StudioLearningResult.launch_id == StudioLaunch.id)
        .where(StudioLaunch.id == launch_id, StudioLaunch.user_id == user.id))).one_or_none()
    if not row:
        raise HTTPException(404, "学习记录不存在")
    result, launch = row
    await get_course_or_404(db, launch.course_id, user_id=user.id)
    payload = {"purpose": "report", "sessionId": str(result.studio_session_id),
        "externalUserId": str(user.id), "externalCourseId": str(launch.course_id),
        "externalChapterId": launch.chapter_id, "externalKnowledgePointId": str(launch.knowledge_point_id),
        "externalTaskId": str(launch.id), "assetId": str(launch.asset_id),
        "assetVersion": result.asset_version, "returnTarget": settings.studio_return_url}
    try:
        async with _studio_client() as client:
            response = await client.post("api/integrations/v1/launches", json=payload,
                headers={"X-Integration-Origin": settings.studio_origin})
        response.raise_for_status()
        entry_path = response.json()["entry_path"]
        if not entry_path.startswith("/integrations/v1/enter?code="):
            raise ValueError("unexpected Studio entry path")
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(503, "详细报告暂时无法打开，请稍后重试") from exc
    return {"url": urljoin(settings.studio_public_url.rstrip("/") + "/", entry_path)}
