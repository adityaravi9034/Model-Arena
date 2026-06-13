"""POST /agent/run — admin-only manual trigger for the meta-learning agent."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from dependencies import require_role
from models.user import User, UserRole

router = APIRouter(prefix="/agent", tags=["agent"])


@router.post("/run")
async def trigger_agent_run(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.admin)),
):
    """Manually trigger the meta-learning agent (admin only)."""
    from agent import run_agent
    result = await run_agent(db=db)
    return result
