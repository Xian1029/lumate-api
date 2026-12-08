"""SQLAlchemy ORM models — import all to register with Base.metadata."""

from models.user import User, UserSession
from models.ai_settings import PlatformAISettings, UserAISettings
from models.course import Course
from models.content import CourseContentTree
from models.preference import UserPreference, PreferenceSignal
from models.practice import PracticeProblem, PracticeResult
from models.memory import ConversationMemory
from models.ingestion import IngestionJob, StudySession, StudySessionHeartbeat, Assignment, WrongAnswer
from models.progress import LearningProgress, LearningTemplate
from models.scrape import ScrapeSource, AuthSession
from models.chat_session import ChatSession
from models.chat_message import ChatMessageLog
from models.generated_asset import GeneratedAsset
from models.study_plan import StudyPlan
from models.study_goal import StudyGoal
from models.agent_task import AgentTask
from models.audit_log import AuditLog
from models.learning_plan import LearningPlan
from models.learning_task import LearningTask
from models.agenda_run import AgendaRun
from models.agent_kv import AgentKV
from models.mastery_snapshot import MasterySnapshot
from models.integration_credential import IntegrationCredential
from models.studio_integration import StudioLaunch, StudioLearningResult
from models.knowledge_graph import KnowledgeNode, KnowledgeEdge, ConceptMastery
from models.notification import Notification
from models.cognitive_baseline import CognitiveBaseline
from models.usage_event import UsageEvent
from models.intervention_outcome import InterventionOutcome
from models.question_catalog import (
    AbilityTag,
    CurriculumChapter,
    CurriculumKnowledgePoint,
    CurriculumTextbook,
    QuestionAbilityTagLink,
    QuestionCatalogEntry,
    QuestionKnowledgePointLink,
)

__all__ = [
    "User",
    "UserSession",
    "PlatformAISettings",
    "UserAISettings",
    "Course",
    "CourseContentTree",
    "UserPreference",
    "PreferenceSignal",
    "PracticeProblem",
    "PracticeResult",
    "ConversationMemory",
    "IngestionJob",
    "StudySession",
    "StudySessionHeartbeat",
    "Assignment",
    "WrongAnswer",
    "LearningProgress",
    "LearningTemplate",
    "ScrapeSource",
    "AuthSession",
    "ChatSession",
    "ChatMessageLog",
    "GeneratedAsset",
    "StudyPlan",
    "StudyGoal",
    "AgentTask",
    "AuditLog",
    "LearningPlan",
    "LearningTask",
    "AgendaRun",
    "AgentKV",
    "MasterySnapshot",
    "IntegrationCredential",
    "StudioLaunch",
    "StudioLearningResult",
    "KnowledgeNode",
    "KnowledgeEdge",
    "ConceptMastery",
    "Notification",
    "CognitiveBaseline",
    "UsageEvent",
    "InterventionOutcome",
    "CurriculumTextbook",
    "CurriculumChapter",
    "CurriculumKnowledgePoint",
    "AbilityTag",
    "QuestionCatalogEntry",
    "QuestionKnowledgePointLink",
    "QuestionAbilityTagLink",
]
