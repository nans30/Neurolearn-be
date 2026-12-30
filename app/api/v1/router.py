from fastapi import APIRouter

from app.api.v1.health import router as health_router
from app.modules.adaptive.router import router as adaptive_router
from app.modules.analytics.router import router as analytics_router
from app.modules.assessments.router import router as assessments_router
from app.modules.auth.router import router as auth_router
from app.modules.documents.router import router as documents_router
from app.modules.flashcards.router import router as flashcards_router
from app.modules.generation.router import router as generation_router
from app.modules.knowledge.router import router as knowledge_router
from app.modules.planner.router import router as planner_router
from app.modules.tutor.router import router as tutor_router
from app.modules.users.router import router as users_router
from app.modules.workspaces.router import router as workspaces_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(workspaces_router)
api_router.include_router(documents_router)
api_router.include_router(knowledge_router)
api_router.include_router(tutor_router)
api_router.include_router(generation_router)
api_router.include_router(flashcards_router)
api_router.include_router(assessments_router)
api_router.include_router(adaptive_router)
api_router.include_router(planner_router)
api_router.include_router(analytics_router)
