"""
Marketplace + inference tests (Step 10).

Tests:
 1. GET /marketplace/models — empty list when no models exist
 2. GET /marketplace/models — returns only available models (not deprecated)
 3. GET /marketplace/models/{id} — returns single model detail
 4. GET /marketplace/models/{id} — 404 for non-existent model
 5. POST /marketplace/models/{id}/deploy — company user gets API key + endpoint
 6. POST /marketplace/models/{id}/deploy — participant gets 403
 7. POST /marketplace/models/{id}/deploy — creates api_keys row with hashed key
 8. POST /inference/{id}/predict — valid API key returns stub response
 9. POST /inference/{id}/predict — invalid API key returns 401
10. POST /inference/{id}/predict — wrong model's API key returns 403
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

async def _seed_users():
    """Create a company user and a participant user. Returns (company_id, participant_id)."""
    async with TestSession() as db:
        company = User(
            email="company@test.com",
            password_hash=hash_password("pass"),
            role=UserRole.company,
        )
        participant = User(
            email="participant@test.com",
            password_hash=hash_password("pass"),
            role=UserRole.participant,
        )
        db.add_all([company, participant])
        await db.commit()
        return company.id, participant.id


async def _seed_models():
    """Create one available and one deprecated model. Returns (available_id, deprecated_id)."""
    async with TestSession() as db:
        avail = MarketplaceModel(
            domain="tabular",
            display_name="Tabular Classifier v1",
            description="Top strategy: tree_based with sklearn, 92% accuracy",
            accuracy_summary={"average_score": 0.92, "cross_validation_pct": 60.0},
            status=MarketplaceModelStatus.available,
        )
        dep = MarketplaceModel(
            domain="nlp",
            display_name="Old NLP Model",
            description="Deprecated model",
            status=MarketplaceModelStatus.deprecated,
        )
        db.add_all([avail, dep])
        await db.commit()
        return avail.id, dep.id


def _make_token(user_id: int, email: str, role: str) -> str:
    return create_access_token({"sub": str(user_id), "email": email, "role": role})


# ═══════════════════════════════════════════════════════════
# TESTS
# ═══════════════════════════════════════════════════════════

async def test_1_list_models_empty():
    """GET /marketplace/models returns empty list when no models exist."""
    await setup_db()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/marketplace/models")
            assert res.status_code == 200
            data = res.json()
            assert data == [], f"Expected empty list, got {data}"
        print("  PASS: empty model list when none exist")
    finally:
        await teardown_db()


async def test_2_list_models_available_only():
    """GET /marketplace/models returns only available models."""
    await setup_db()
    try:
        avail_id, dep_id = await _seed_models()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/marketplace/models")
            assert res.status_code == 200
            data = res.json()
            assert len(data) == 1, f"Expected 1 model, got {len(data)}"
            assert data[0]["id"] == avail_id
            assert data[0]["domain"] == "tabular"
            assert data[0]["accuracy_summary"]["average_score"] == 0.92
        print("  PASS: returns only available models")
    finally:
        await teardown_db()


async def test_3_get_model_detail():
    """GET /marketplace/models/{id} returns single model with all fields."""
    await setup_db()
    try:
        avail_id, _ = await _seed_models()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get(f"/marketplace/models/{avail_id}")
            assert res.status_code == 200
            data = res.json()
            assert data["display_name"] == "Tabular Classifier v1"
            assert data["deployment_endpoint"] is None  # not yet deployed
        print("  PASS: single model detail returned correctly")
    finally:
        await teardown_db()


async def test_4_get_model_not_found():
    """GET /marketplace/models/999 returns 404."""
    await setup_db()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/marketplace/models/999")
            assert res.status_code == 404
        print("  PASS: 404 for non-existent model")
    finally:
        await teardown_db()


async def test_5_deploy_model_company():
    """POST /marketplace/models/{id}/deploy — company gets API key + endpoint."""
    await setup_db()
    try:
        avail_id, _ = await _seed_models()
        company_id, _ = await _seed_users()
        token = _make_token(company_id, "company@test.com", "company")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                f"/marketplace/models/{avail_id}/deploy",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 200, f"Expected 200, got {res.status_code}: {res.text}"
            data = res.json()
            assert data["api_key"].startswith("ma_")
            assert data["deployment_endpoint"] == f"/inference/{avail_id}/predict"
            assert "won't be shown again" in data["message"]
        print("  PASS: company deploy returns API key + endpoint")
    finally:
        await teardown_db()


async def test_6_deploy_model_participant_forbidden():
    """POST /marketplace/models/{id}/deploy — participant gets 403."""
    await setup_db()
    try:
        avail_id, _ = await _seed_models()
        _, participant_id = await _seed_users()
        token = _make_token(participant_id, "participant@test.com", "participant")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                f"/marketplace/models/{avail_id}/deploy",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 403, f"Expected 403, got {res.status_code}"
        print("  PASS: participant gets 403 on deploy")
    finally:
        await teardown_db()


async def test_7_deploy_creates_api_key_row():
    """POST deploy creates an api_keys row with correctly hashed key."""
    await setup_db()
    try:
        avail_id, _ = await _seed_models()
        company_id, _ = await _seed_users()
        token = _make_token(company_id, "company@test.com", "company")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                f"/marketplace/models/{avail_id}/deploy",
                headers={"Authorization": f"Bearer {token}"},
            )
            plain_key = res.json()["api_key"]

        # Verify the hashed key exists in DB
        expected_hash = hashlib.sha256(plain_key.encode()).hexdigest()
        from sqlalchemy import select
        async with TestSession() as db:
            result = await db.execute(
                select(ApiKey).where(ApiKey.key_hash == expected_hash)
            )
            row = result.scalar_one_or_none()
            assert row is not None, "ApiKey row not found in DB"
            assert row.user_id == company_id
            assert row.model_id == avail_id
            assert row.is_active is True
        print("  PASS: deploy creates hashed api_keys row")
    finally:
        await teardown_db()


async def test_8_inference_valid_key_stub():
    """POST /inference/{id}/predict — valid API key returns stub response."""
    await setup_db()
    try:
        avail_id, _ = await _seed_models()
        company_id, _ = await _seed_users()
        token = _make_token(company_id, "company@test.com", "company")

        # Deploy first to get API key
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            deploy_res = await client.post(
                f"/marketplace/models/{avail_id}/deploy",
                headers={"Authorization": f"Bearer {token}"},
            )
            api_key = deploy_res.json()["api_key"]

            # Now call inference
            infer_res = await client.post(
                f"/inference/{avail_id}/predict",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"data": [[1, 2, 3], [4, 5, 6]]},
            )
            assert infer_res.status_code == 200, f"Got {infer_res.status_code}: {infer_res.text}"
            data = infer_res.json()
            assert data["predictions"] == []
            assert data["note"] == "model not yet trained"
        print("  PASS: valid API key returns stub prediction")
    finally:
        await teardown_db()


async def test_9_inference_invalid_key():
    """POST /inference/{id}/predict — invalid API key returns 401."""
    await setup_db()
    try:
        avail_id, _ = await _seed_models()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                f"/inference/{avail_id}/predict",
                headers={"Authorization": "Bearer ma_boguskey123"},
                json={"data": [[1, 2, 3]]},
            )
            assert res.status_code == 401, f"Expected 401, got {res.status_code}"
        print("  PASS: invalid API key returns 401")
    finally:
        await teardown_db()


async def test_10_inference_wrong_model_key():
    """POST /inference/{id}/predict — API key for different model returns 403."""
    await setup_db()
    try:
        # Create two available models
        async with TestSession() as db:
            m1 = MarketplaceModel(
                domain="tabular", display_name="Model A", description="A",
                status=MarketplaceModelStatus.available,
            )
            m2 = MarketplaceModel(
                domain="nlp", display_name="Model B", description="B",
                status=MarketplaceModelStatus.available,
            )
            db.add_all([m1, m2])
            await db.commit()
            m1_id, m2_id = m1.id, m2.id

        company_id, _ = await _seed_users()
        token = _make_token(company_id, "company@test.com", "company")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Deploy model A
            deploy_res = await client.post(
                f"/marketplace/models/{m1_id}/deploy",
                headers={"Authorization": f"Bearer {token}"},
            )
            api_key_for_m1 = deploy_res.json()["api_key"]

            # Try to use m1's key on m2's inference endpoint
            res = await client.post(
                f"/inference/{m2_id}/predict",
                headers={"Authorization": f"Bearer {api_key_for_m1}"},
                json={"data": [[1, 2, 3]]},
            )
            assert res.status_code == 403, f"Expected 403, got {res.status_code}"
        print("  PASS: wrong model's API key returns 403")
    finally:
        await teardown_db()


# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    passed = 0
    failed = 0
    total = 10

    tests = [
        test_1_list_models_empty,
        test_2_list_models_available_only,
        test_3_get_model_detail,
        test_4_get_model_not_found,
        test_5_deploy_model_company,
        test_6_deploy_model_participant_forbidden,
        test_7_deploy_creates_api_key_row,
        test_8_inference_valid_key_stub,
        test_9_inference_invalid_key,
        test_10_inference_wrong_model_key,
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
