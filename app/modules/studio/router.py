import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.studio.schemas import (
    AudioSessionResponse,
    CodingChallengeCreateRequest,
    CodingChallengeGenerateRequest,
    CodingChallengeResponse,
    CodingSubmissionCreateRequest,
    CodingSubmissionResponse,
    DebateCreateRequest,
    DebateSessionResponse,
    DebateTurnInput,
    PodcastCreateRequest,
    StudyBoardCreateRequest,
    StudyBoardResponse,
    StudyBoardUpdateRequest,
    VoiceTutorTurnRequest,
)
from app.modules.studio.service import StudioService
from app.modules.users.models import User
from app.modules.workspaces.dependencies import (
    WorkspaceContext,
    require_workspace_access,
    verify_workspace_membership,
)

router = APIRouter(prefix="/studio", tags=["Interactive Studio"])


# --- AI Interactive Board ---


@router.get(
    "/workspaces/{workspace_id}/boards",
    response_model=list[StudyBoardResponse],
    summary="List interactive study boards in a workspace",
)
async def list_boards(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[StudyBoardResponse]:
    return await StudioService(db).list_boards(workspace_id=ctx.workspace.id)


@router.post(
    "/workspaces/{workspace_id}/boards",
    response_model=StudyBoardResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a study board",
)
async def create_board(
    payload: StudyBoardCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> StudyBoardResponse:
    return await StudioService(db).create_board(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.post(
    "/workspaces/{workspace_id}/boards/from-knowledge",
    response_model=StudyBoardResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate an interactive study board from workspace knowledge graph",
)
async def create_board_from_knowledge(
    title: str | None = Query(default=None, max_length=200),
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> StudyBoardResponse:
    return await StudioService(db).create_board_from_knowledge(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        title=title,
    )


@router.patch(
    "/boards/{board_id}",
    response_model=StudyBoardResponse,
    summary="Update nodes/edges/title on an interactive study board",
)
async def update_board(
    board_id: uuid.UUID,
    payload: StudyBoardUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StudyBoardResponse:
    svc = StudioService(db)
    board = await svc.get_board_model(board_id=board_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=board.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor"),
    )
    return await svc.update_board(board=board, payload=payload)


@router.delete(
    "/boards/{board_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an interactive study board",
)
async def delete_board(
    board_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    svc = StudioService(db)
    board = await svc.get_board_model(board_id=board_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=board.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor"),
    )
    await svc.delete_board(board=board)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- AI Debate & Critical Thinking ---


@router.get(
    "/workspaces/{workspace_id}/debates",
    response_model=list[DebateSessionResponse],
    summary="List critical-thinking debate sessions",
)
async def list_debates(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[DebateSessionResponse]:
    return await StudioService(db).list_debates(
        workspace_id=ctx.workspace.id,
        user_id=ctx.user.id,
    )


@router.post(
    "/workspaces/{workspace_id}/debates",
    response_model=DebateSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start a grounded AI debate session",
)
async def create_debate(
    payload: DebateCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> DebateSessionResponse:
    return await StudioService(db).create_debate(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.post(
    "/debates/{session_id}/turns",
    response_model=DebateSessionResponse,
    summary="Submit an argument round and receive RAG-grounded AI rebuttal + rubric critique",
)
async def add_debate_turn(
    session_id: uuid.UUID,
    payload: DebateTurnInput,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DebateSessionResponse:
    svc = StudioService(db)
    session = await svc.get_debate_model(session_id=session_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=session.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor", "viewer"),
    )
    return await svc.add_debate_turn(session=session, payload=payload)


@router.post(
    "/debates/{session_id}/finish",
    response_model=DebateSessionResponse,
    summary="Complete a debate session and persist summary feedback",
)
async def finish_debate(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DebateSessionResponse:
    svc = StudioService(db)
    session = await svc.get_debate_model(session_id=session_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=session.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor", "viewer"),
    )
    return await svc.finish_debate(session=session)


# --- AI Voice Tutor & Podcast ---


@router.get(
    "/workspaces/{workspace_id}/audio",
    response_model=list[AudioSessionResponse],
    summary="List Voice Tutor & Podcast audio sessions",
)
async def list_audio_sessions(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[AudioSessionResponse]:
    return await StudioService(db).list_audio_sessions(
        workspace_id=ctx.workspace.id,
        user_id=ctx.user.id,
    )


@router.post(
    "/workspaces/{workspace_id}/voice-turn",
    response_model=AudioSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ask AI Voice Tutor a grounded spoken question",
)
async def create_voice_turn(
    payload: VoiceTutorTurnRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> AudioSessionResponse:
    return await StudioService(db).create_voice_tutor_turn(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.post(
    "/workspaces/{workspace_id}/podcast",
    response_model=AudioSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a 2-host educational podcast script grounded in workspace documents",
)
async def create_podcast(
    payload: PodcastCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> AudioSessionResponse:
    return await StudioService(db).create_podcast(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


# --- Interactive Coding Lab (Isolated Sandbox) ---


@router.get(
    "/workspaces/{workspace_id}/coding/challenges",
    response_model=list[CodingChallengeResponse],
    summary="List coding lab challenges in a workspace",
)
async def list_coding_challenges(
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor", "viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[CodingChallengeResponse]:
    return await StudioService(db).list_challenges(workspace_id=ctx.workspace.id)


@router.post(
    "/workspaces/{workspace_id}/coding/challenges",
    response_model=CodingChallengeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a custom coding challenge with unit tests",
)
async def create_coding_challenge(
    payload: CodingChallengeCreateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> CodingChallengeResponse:
    return await StudioService(db).create_challenge(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.post(
    "/workspaces/{workspace_id}/coding/challenges/generate",
    response_model=CodingChallengeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a coding challenge linked to workspace concepts",
)
async def generate_coding_challenge(
    payload: CodingChallengeGenerateRequest,
    ctx: WorkspaceContext = Depends(require_workspace_access("owner", "editor")),
    db: AsyncSession = Depends(get_db),
) -> CodingChallengeResponse:
    return await StudioService(db).generate_challenge(
        workspace_id=ctx.workspace.id,
        actor=ctx.user,
        payload=payload,
    )


@router.post(
    "/coding/challenges/{challenge_id}/submit",
    response_model=CodingSubmissionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Run submitted Python code inside isolated sandbox against unit tests",
)
async def submit_coding_solution(
    challenge_id: uuid.UUID,
    payload: CodingSubmissionCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CodingSubmissionResponse:
    svc = StudioService(db)
    challenge = await svc.get_challenge_model(challenge_id=challenge_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=challenge.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor", "viewer"),
    )
    return await svc.submit_code(challenge=challenge, actor=current_user, payload=payload)


@router.get(
    "/coding/challenges/{challenge_id}/submissions",
    response_model=list[CodingSubmissionResponse],
    summary="List user submissions for a coding challenge",
)
async def list_coding_submissions(
    challenge_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[CodingSubmissionResponse]:
    svc = StudioService(db)
    challenge = await svc.get_challenge_model(challenge_id=challenge_id)
    await verify_workspace_membership(
        db=db,
        workspace_id=challenge.workspace_id,
        user=current_user,
        allowed_roles=("owner", "editor", "viewer"),
    )
    return await svc.list_submissions(challenge_id=challenge.id, user_id=current_user.id)
