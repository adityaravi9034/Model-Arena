import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from auth import hash_password
from database import engine, Base
from dependencies import get_current_user, require_role
from models.user import User, UserRole
from routers.auth import router as auth_router
from routers.challenges import router as challenges_router
from routers.reviews import router as reviews_router
from routers.submissions import router as submissions_router
from routers.leaderboard import router as leaderboard_router
from routers.agent import router as agent_router
from routers.marketplace import router as marketplace_router
from routers.inference import router as inference_router
from routers.company import router as company_router
from schemas.auth import UserRead
from storage import ensure_buckets

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: create all tables (idempotent — safe if they already exist)
    import models  # noqa: F401 — ensure all models registered on Base.metadata
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database tables ensured")

    # Seed default admin user if no users exist
    from database import async_session
    from sqlalchemy import select, func
    async with async_session() as db:
        result = await db.execute(select(func.count(User.id)))
        count = result.scalar()
        if count == 0:
            admin = User(
                email="admin@modelarena.io",
                password_hash=hash_password("admin123"),
                role=UserRole.admin,
            )
            reviewer = User(
                email="reviewer@modelarena.io",
                password_hash=hash_password("reviewer123"),
                role=UserRole.reviewer,
            )
            participant = User(
                email="participant@modelarena.io",
                password_hash=hash_password("participant123"),
                role=UserRole.participant,
            )
            db.add_all([admin, reviewer, participant])
            await db.commit()
            logger.info("Seeded default users: admin, reviewer, participant")

    # Ensure MinIO buckets exist
    await ensure_buckets()
    yield


app = FastAPI(title="ModelArena API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:3001"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ───────────────────────────────────────────────
app.include_router(auth_router)
app.include_router(challenges_router)
app.include_router(reviews_router)
app.include_router(submissions_router)
app.include_router(leaderboard_router)
app.include_router(agent_router)
app.include_router(marketplace_router)
app.include_router(inference_router)
app.include_router(company_router)


# ── Health ────────────────────────────────────────────────
@app.get("/")
async def health_check():
    return {"status": "ok"}


# ── Protected test routes ─────────────────────────────────
@app.get("/me", response_model=UserRead)
async def get_me(current_user: User = Depends(get_current_user)):
    return current_user


@app.get("/admin-only")
async def admin_only(current_user: User = Depends(require_role(UserRole.admin))):
    return {"message": f"Hello admin {current_user.email}"}
