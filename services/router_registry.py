"""Application router registration."""

from __future__ import annotations

from fastapi import FastAPI

from config import settings
from routers import (
    agenda,
    auth,
    ai_settings,
    block_routes,
    canvas,
    chat,
    courses,
    export,
    flashcards,
    goals,
    health,
    learning_plans,
    learning_plan_dashboard,
    learning_tasks,
    notes,
    notifications,
    onboarding,
    pdf_reader,
    preferences,
    progress,
    quiz,
    scrape,
    studio_integration,
    tasks,
    upload,
    usage,
    workflows,
    wrong_answers,
)


CORE_ROUTERS = (
    (health.router, "/api", ["health"]),
    (pdf_reader.router, "/api/pdf-reader", ["pdf-reader"]),
    (upload.router, "/api/content", ["content"]),
    (chat.router, "/api/chat", ["chat"]),
    (courses.router, "/api/courses", ["courses"]),
    (preferences.router, "/api/preferences", ["preferences"]),
    (quiz.router, "/api/quiz", ["quiz"]),
    (notes.router, "/api/notes", ["notes"]),
    (progress.router, "/api/progress", ["progress"]),
    (flashcards.router, "/api/flashcards", ["flashcards"]),
    (canvas.router, "/api/canvas", ["canvas"]),
    (scrape.router, "/api/scrape", ["scrape"]),
    (wrong_answers.router, "/api/wrong-answers", ["wrong-answers"]),
    (tasks.router, "/api/tasks", ["tasks"]),
    (goals.router, "/api/goals", ["goals"]),
    (learning_plans.router, "/api/learning-plans", ["learning-plans"]),
    (learning_plan_dashboard.router, "/api/learning-plan-dashboard", ["learning-plan-dashboard"]),
    (learning_tasks.router, "/api/learning-tasks", ["learning-tasks"]),
    (agenda.router, "/api/agent", ["agenda"]),
    (usage.router, None, None),
    (export.router, "/api", ["export"]),
    (notifications.router, "/api", ["notifications"]),
    (workflows.router, "/api/workflows", ["workflows"]),
    (block_routes.router, "/api/blocks", ["blocks"]),
    (onboarding.router, "/api/onboarding", ["onboarding"]),
)


def _include_router(app: FastAPI, router, prefix: str | None = None, tags: list[str] | None = None) -> None:
    kwargs = {}
    if prefix is not None:
        kwargs["prefix"] = prefix
    if tags is not None:
        kwargs["tags"] = tags
    app.include_router(router, **kwargs)


def register_routers(app: FastAPI) -> None:
    if settings.auth_enabled:
        _include_router(app, auth.router, prefix="/api/auth", tags=["auth"])
        _include_router(app, ai_settings.router, prefix="/api/ai-settings", tags=["ai-settings"])

    for router, prefix, tags in CORE_ROUTERS:
        _include_router(app, router, prefix=prefix, tags=tags)

    if settings.studio_integration_enabled:
        _include_router(app, studio_integration.router, prefix="/api/integrations/studio", tags=["studio-integration"])

    # Built-in lightweight UI for CLI mode (no Node.js required).
    # Disabled when the full Next.js frontend handles the UI.
    import os

    if os.environ.get("SERVE_BUILTIN_UI", "false") != "false":
        from routers.ui import router as ui_router

        _include_router(app, ui_router, tags=["ui"])
