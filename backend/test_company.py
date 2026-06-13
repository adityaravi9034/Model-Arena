"""
Company portal + final wiring tests (Step 11).

Tests:
 1. GET /company/deployments — empty when no deployments exist
 2. GET /company/deployments — returns correct models after deploy
 3. GET /company/api-keys — returns active keys with model name
 4. DELETE /company/api-keys/{id} — revokes key (sets inactive)
 5. Revoked key rejected on inference (401)
 6. DELETE /company/api-keys/{id} — 404 for other user's key
 7. POST /auth/register-company — creates company user with company_name
 8. POST /auth/register-company — duplicate email returns 409
 9. GET /company/deployments — participant gets 403
10. GET /company/api-keys — participant gets 403
"""

import asyncio
import hashlib
import os

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
os.environ["MINIO_ENDPOINT"] = "localhost:9000"
os.environ["REDIS_URL"] = "redis://localhost:6379/0"

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from database import Base, get_db

# Fake S3
class FakeS3Client:
    def __init__(self):
        self.buckets: dict[str, dict[str, bytes]] = {}
    def head_bucket(self, *, Bucket):
        if Bucket not in self.buckets:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "404"}}, "HeadBucket")
    def create_bucket(self, *, Bucket):
        self.buckets.setdefault(Bucket, {})
    def put_object(self, *, Bucket, Key, Body, ContentLength, ContentType):
        self.buckets.setdefault(Bucket, {})[Key] = Body.read() if hasattr(Body, "read") else Body
    def get_object(self, *, Bucket, Key):
        data = self.buckets[Bucket][Key]
        import io
        return {"Body": io.BytesIO(data)}
    def generate_presigned_url(self, method, Params, ExpiresIn):
        return f"http://fake/{Params['Bucket']}/{Params['Key']}"

import storage
storage.s3 = FakeS3Client()

# Patch grade_submission.delay to no-op
import sandbox.runner as _runner_mod
_runner_mod.grade_submission.delay = lambda submission_id: None

from main import app
from httpx import AsyncClient, ASGITransport
from auth import hash_password, create_access_token
from models.user import User, UserRole
from models.marketplace import MarketplaceModel, MarketplaceModelStatus
from models.api_key import ApiKey

# ── DB setup ────────────────────────────────────────────
TEST_ENGINE = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
TestSession = async_sessionmaker(TEST_ENGINE, class_=AsyncSession, expire_on_commit=False)

async def override_get_db():
    async with TestSession() as session:
        yield session

app.dependency_overrides[get_db] = override_get_db

async def setup_db():
    async with TEST_ENGINE.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

async def teardown_db():
    async with TEST_ENGINE.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


# ── Helpers ─────────────────────────────────────────────

def _make_token(user_id: int, email: str, role: str) -> str:
    return create_access_token({"sub": str(user_id), "email": email, "role": role})


async def _seed_company_user() -> int:
    async with TestSession() as db:
        user = User(
            email="company@test.com",
            password_hash=hash_password("password123"),
            role=UserRole.company,
            company_name="Test Corp",
        )
        db.add(user)
        await db.commit()
        return user.id


async def _seed_participant_user() -> int:
    async with TestSession() as db:
        user = User(
            email="participant@test.com",
            password_hash=hash_password("password123"),
            role=UserRole.participant,
        )
        db.add(user)
        await db.commit()
        return user.id


async def _seed_available_model() -> int:
    async with TestSession() as db:
        model = MarketplaceModel(
            domain="tabular",
            display_name="Tabular Classifier v2",
            description="Top strategy: tree_based with sklearn",
            accuracy_summary={"average_score": 0.93},
            status=MarketplaceModelStatus.available,
        )
        db.add(model)
        await db.commit()
        return model.id


async def _deploy_model(token: str, model_id: int) -> dict:
    """Deploy a model and return the response JSON."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            f"/marketplace/models/{model_id}/deploy",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200, f"Deploy failed: {res.status_code}: {res.text}"
        return res.json()


# ═══════════════════════════════════════════════════════════
# TESTS
# ═══════════════════════════════════════════════════════════

async def test_1_deployments_empty():
    """GET /company/deployments — empty list when no deployments exist."""
    await setup_db()
    try:
        company_id = await _seed_company_user()
        token = _make_token(company_id, "company@test.com", "company")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get(
                "/company/deployments",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 200
            assert res.json() == []
        print("  PASS: deployments empty when none exist")
    finally:
        await teardown_db()


async def test_2_deployments_after_deploy():
    """GET /company/deployments — returns correct models after deploy."""
    await setup_db()
    try:
        company_id = await _seed_company_user()
        model_id = await _seed_available_model()
        token = _make_token(company_id, "company@test.com", "company")

        await _deploy_model(token, model_id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get(
                "/company/deployments",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 200
            data = res.json()
            assert len(data) == 1, f"Expected 1 deployment, got {len(data)}"
            assert data[0]["model_id"] == model_id
            assert data[0]["display_name"] == "Tabular Classifier v2"
            assert data[0]["domain"] == "tabular"
            assert data[0]["deployment_endpoint"] is not None
        print("  PASS: deployments returns correct models after deploy")
    finally:
        await teardown_db()


async def test_3_list_api_keys():
    """GET /company/api-keys — returns active keys with model name."""
    await setup_db()
    try:
        company_id = await _seed_company_user()
        model_id = await _seed_available_model()
        token = _make_token(company_id, "company@test.com", "company")

        await _deploy_model(token, model_id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get(
                "/company/api-keys",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 200
            data = res.json()
            assert len(data) == 1, f"Expected 1 key, got {len(data)}"
            assert data[0]["model_display_name"] == "Tabular Classifier v2"
            assert data[0]["is_active"] is True
            assert data[0]["model_id"] == model_id
        print("  PASS: api-keys returns active keys with model name")
    finally:
        await teardown_db()


async def test_4_revoke_api_key():
    """DELETE /company/api-keys/{id} — revokes key (sets inactive)."""
    await setup_db()
    try:
        company_id = await _seed_company_user()
        model_id = await _seed_available_model()
        token = _make_token(company_id, "company@test.com", "company")

        await _deploy_model(token, model_id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Get key id
            keys_res = await client.get(
                "/company/api-keys",
                headers={"Authorization": f"Bearer {token}"},
            )
            key_id = keys_res.json()[0]["id"]

            # Revoke it
            rev_res = await client.delete(
                f"/company/api-keys/{key_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert rev_res.status_code == 200
            assert rev_res.json()["message"] == "API key revoked"

            # Verify it no longer appears in active keys
            keys_res2 = await client.get(
                "/company/api-keys",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert len(keys_res2.json()) == 0
        print("  PASS: revoke sets key inactive and removes from list")
    finally:
        await teardown_db()


async def test_5_revoked_key_rejected_on_inference():
    """Revoked API key returns 401 on inference."""
    await setup_db()
    try:
        company_id = await _seed_company_user()
        model_id = await _seed_available_model()
        token = _make_token(company_id, "company@test.com", "company")

        deploy_data = await _deploy_model(token, model_id)
        api_key = deploy_data["api_key"]

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Get key id and revoke
            keys_res = await client.get(
                "/company/api-keys",
                headers={"Authorization": f"Bearer {token}"},
            )
            key_id = keys_res.json()[0]["id"]
            await client.delete(
                f"/company/api-keys/{key_id}",
                headers={"Authorization": f"Bearer {token}"},
            )

            # Try inference with revoked key
            infer_res = await client.post(
                f"/inference/{model_id}/predict",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"data": [[1, 2, 3]]},
            )
            assert infer_res.status_code == 401, f"Expected 401, got {infer_res.status_code}"
        print("  PASS: revoked key rejected on inference (401)")
    finally:
        await teardown_db()


async def test_6_revoke_other_users_key():
    """DELETE /company/api-keys/{id} — 404 for another user's key."""
    await setup_db()
    try:
        company_id = await _seed_company_user()
        model_id = await _seed_available_model()
        token = _make_token(company_id, "company@test.com", "company")

        await _deploy_model(token, model_id)

        # Create a second company user
        async with TestSession() as db:
            user2 = User(
                email="company2@test.com",
                password_hash=hash_password("password123"),
                role=UserRole.company,
            )
            db.add(user2)
            await db.commit()
            user2_id = user2.id
        token2 = _make_token(user2_id, "company2@test.com", "company")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Get the first user's key id
            keys_res = await client.get(
                "/company/api-keys",
                headers={"Authorization": f"Bearer {token}"},
            )
            key_id = keys_res.json()[0]["id"]

            # Second user tries to revoke it
            rev_res = await client.delete(
                f"/company/api-keys/{key_id}",
                headers={"Authorization": f"Bearer {token2}"},
            )
            assert rev_res.status_code == 404, f"Expected 404, got {rev_res.status_code}"
        print("  PASS: 404 when revoking another user's key")
    finally:
        await teardown_db()


async def test_7_register_company():
    """POST /auth/register-company — creates company user with company_name."""
    await setup_db()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/auth/register-company",
                json={
                    "email": "new@company.com",
                    "password": "securepass123",
                    "company_name": "Acme Corp",
                },
            )
            assert res.status_code == 201, f"Expected 201, got {res.status_code}: {res.text}"
            data = res.json()
            assert "access_token" in data

            # Verify user in DB has company role and company_name
            from sqlalchemy import select
            async with TestSession() as db:
                result = await db.execute(
                    select(User).where(User.email == "new@company.com")
                )
                user = result.scalar_one()
                assert user.role == UserRole.company
                assert user.company_name == "Acme Corp"
        print("  PASS: register-company creates company user")
    finally:
        await teardown_db()


async def test_8_register_company_duplicate():
    """POST /auth/register-company — duplicate email returns 409."""
    await setup_db()
    try:
        await _seed_company_user()  # creates company@test.com

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/auth/register-company",
                json={
                    "email": "company@test.com",
                    "password": "securepass123",
                    "company_name": "Dupe Corp",
                },
            )
            assert res.status_code == 409, f"Expected 409, got {res.status_code}"
        print("  PASS: duplicate email returns 409")
    finally:
        await teardown_db()


async def test_9_deployments_participant_forbidden():
    """GET /company/deployments — participant gets 403."""
    await setup_db()
    try:
        pid = await _seed_participant_user()
        token = _make_token(pid, "participant@test.com", "participant")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get(
                "/company/deployments",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 403, f"Expected 403, got {res.status_code}"
        print("  PASS: participant gets 403 on deployments")
    finally:
        await teardown_db()


async def test_10_api_keys_participant_forbidden():
    """GET /company/api-keys — participant gets 403."""
    await setup_db()
    try:
        pid = await _seed_participant_user()
        token = _make_token(pid, "participant@test.com", "participant")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get(
                "/company/api-keys",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 403, f"Expected 403, got {res.status_code}"
        print("  PASS: participant gets 403 on api-keys")
    finally:
        await teardown_db()


# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    passed = 0
    failed = 0
    total = 10

    tests = [
        test_1_deployments_empty,
        test_2_deployments_after_deploy,
        test_3_list_api_keys,
        test_4_revoke_api_key,
        test_5_revoked_key_rejected_on_inference,
        test_6_revoke_other_users_key,
        test_7_register_company,
        test_8_register_company_duplicate,
        test_9_deployments_participant_forbidden,
        test_10_api_keys_participant_forbidden,
    ]

    for t in tests:
        try:
            asyncio.run(t())
            passed += 1
        except Exception as exc:
            failed += 1
            print(f"  FAIL: {t.__name__}: {exc}")

    print()
    if failed == 0:
        print("=" * 38)
        print(f"  ALL {passed} TESTS PASSED")
        print("=" * 38)
    else:
        print(f"  {passed} passed, {failed} failed out of {total}")
