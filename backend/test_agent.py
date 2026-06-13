"""
Meta-learning agent tests (Step 9).

Tests:
 1. Feature extractor: identifies libraries from imports
 2. Feature extractor: detects tree_based model family
 3. Feature extractor: detects linear model family
 4. Feature extractor: detects neural_net model family
 5. Feature extractor: detects cross-validation usage
 6. Feature extractor: detects hyperparameter tuning
 7. Feature extractor: detects feature engineering
 8. Trainer: filters top 20% correctly (higher-is-better)
 9. Trainer: filters top 20% correctly (lower-is-better / rmse)
10. Registry: upserts new row and deprecates old row
11. POST /agent/run works for admin
12. POST /agent/run returns 403 for non-admin
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone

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
from models.challenge import Challenge, ChallengeDomain, ChallengeStatus
from models.submission import Submission, SubmissionStatus
from models.marketplace import MarketplaceModel, MarketplaceModelStatus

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


# ── Sample source code snippets ─────────────────────────

TREE_BASED_SOURCE = """
import pandas as pd
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import cross_val_score, GridSearchCV

df = pd.read_csv('/data/test.csv')
X = df.drop('target', axis=1)
y = df['target']

# Feature engineering
X['new_feature'] = X['col1'].apply(lambda x: np.log(x + 1))
X = pd.get_dummies(X)

model = RandomForestClassifier(n_estimators=100)
scores = cross_val_score(model, X, y, cv=5)
grid = GridSearchCV(model, {'max_depth': [3, 5, 10]})
grid.fit(X, y)
preds = grid.predict(X)
"""

LINEAR_SOURCE = """
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

df = pd.read_csv('/data/test.csv')
X = df.drop('target', axis=1)
y = df['target']

scaler = StandardScaler()
X_scaled = scaler.fit_transform(X)

model = LogisticRegression()
model.fit(X_scaled, y)
preds = model.predict(X_scaled)
"""

NEURAL_NET_SOURCE = """
import torch
import torch.nn as nn
import pandas as pd

class Net(nn.Module):
    def __init__(self):
        super().__init__()
        self.fc1 = nn.Linear(10, 32)
        self.fc2 = nn.Linear(32, 1)

    def forward(self, x):
        x = torch.relu(self.fc1(x))
        return self.fc2(x)

df = pd.read_csv('/data/test.csv')
"""

MINIMAL_SOURCE = """
import pandas as pd
df = pd.read_csv('/data/test.csv')
df['prediction'] = 0
df.to_csv('/workspace/output.csv', index=False)
"""


# ═══════════════════════════════════════════════════════════
# TESTS
# ═══════════════════════════════════════════════════════════

def test_1_feature_extractor_libraries():
    """Feature extractor identifies top-level import libraries."""
    from agent.feature_extractor import extract_features
    features = extract_features(TREE_BASED_SOURCE)
    libs = features["libraries_used"]
    assert "pandas" in libs, f"Expected 'pandas' in {libs}"
    assert "numpy" in libs, f"Expected 'numpy' in {libs}"
    assert "sklearn" in libs, f"Expected 'sklearn' in {libs}"
    print("  PASS: libraries detected correctly")


def test_2_feature_extractor_tree_based():
    """Feature extractor detects tree_based model family."""
    from agent.feature_extractor import extract_features
    features = extract_features(TREE_BASED_SOURCE)
    assert features["model_family"] == "tree_based", f"Got {features['model_family']}"
    print("  PASS: tree_based model family detected")


def test_3_feature_extractor_linear():
    """Feature extractor detects linear model family."""
    from agent.feature_extractor import extract_features
    features = extract_features(LINEAR_SOURCE)
    assert features["model_family"] == "linear", f"Got {features['model_family']}"
    print("  PASS: linear model family detected")


def test_4_feature_extractor_neural_net():
    """Feature extractor detects neural_net model family."""
    from agent.feature_extractor import extract_features
    features = extract_features(NEURAL_NET_SOURCE)
    assert features["model_family"] == "neural_net", f"Got {features['model_family']}"
    print("  PASS: neural_net model family detected")


def test_5_feature_extractor_cross_validation():
    """Feature extractor detects cross-validation usage."""
    from agent.feature_extractor import extract_features
    features = extract_features(TREE_BASED_SOURCE)
    assert features["uses_cross_validation"] is True
    features_min = extract_features(MINIMAL_SOURCE)
    assert features_min["uses_cross_validation"] is False
    print("  PASS: cross-validation detection works")


def test_6_feature_extractor_hp_tuning():
    """Feature extractor detects hyperparameter tuning."""
    from agent.feature_extractor import extract_features
    features = extract_features(TREE_BASED_SOURCE)
    assert features["has_hyperparameter_tuning"] is True
    features_min = extract_features(MINIMAL_SOURCE)
    assert features_min["has_hyperparameter_tuning"] is False
    print("  PASS: hyperparameter tuning detection works")


def test_7_feature_extractor_feature_engineering():
    """Feature extractor detects feature engineering."""
    from agent.feature_extractor import extract_features
    features = extract_features(TREE_BASED_SOURCE)
    assert features["uses_feature_engineering"] is True
    features_min = extract_features(MINIMAL_SOURCE)
    assert features_min["uses_feature_engineering"] is False
    print("  PASS: feature engineering detection works")


def test_8_trainer_filters_top_20_higher_is_better():
    """Trainer filters to top 20% for accuracy metric (higher is better)."""
    from agent.trainer import _filter_top_submissions
    records = [
        {"domain": "tabular", "evaluation_metric": "accuracy", "score": s,
         "features": {"model_family": "tree_based", "uses_cross_validation": True,
                       "uses_feature_engineering": True, "line_count": 30,
                       "has_hyperparameter_tuning": False, "libraries_used": ["sklearn"]}}
        for s in [0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.85, 0.75, 0.65, 0.55]
    ]
    top = _filter_top_submissions(records)
    assert "tabular" in top
    # 10 records * 0.2 = 2 top records
    assert len(top["tabular"]) == 2
    # Should be sorted descending — top 2 are 0.95, 0.9
    scores = [r["score"] for r in top["tabular"]]
    assert scores[0] == 0.95, f"Expected 0.95 first, got {scores}"
    assert scores[1] == 0.9, f"Expected 0.9 second, got {scores}"
    print("  PASS: top 20% filter works for higher-is-better")


def test_9_trainer_filters_top_20_lower_is_better():
    """Trainer filters to top 20% for rmse metric (lower is better)."""
    from agent.trainer import _filter_top_submissions
    records = [
        {"domain": "tabular", "evaluation_metric": "rmse", "score": s,
         "features": {"model_family": "linear", "uses_cross_validation": False,
                       "uses_feature_engineering": False, "line_count": 20,
                       "has_hyperparameter_tuning": False, "libraries_used": ["sklearn"]}}
        for s in [1.0, 2.0, 3.0, 4.0, 5.0, 0.5, 0.3, 0.8, 1.5, 2.5]
    ]
    top = _filter_top_submissions(records)
    assert "tabular" in top
    assert len(top["tabular"]) == 2
    # Lower is better — sorted ascending, top 2 should be 0.3, 0.5
    scores = [r["score"] for r in top["tabular"]]
    assert scores[0] == 0.3, f"Expected 0.3 first, got {scores}"
    assert scores[1] == 0.5, f"Expected 0.5 second, got {scores}"
    print("  PASS: top 20% filter works for lower-is-better (rmse)")


async def test_10_registry_upserts_and_deprecates():
    """Registry upserts a new row and deprecates old ones."""
    await setup_db()
    try:
        async with TestSession() as db:
            # Insert an existing 'available' row for tabular
            old_model = MarketplaceModel(
                domain="tabular",
                display_name="Old Model",
                description="Old description",
                status=MarketplaceModelStatus.available,
            )
            db.add(old_model)
            await db.commit()
            old_id = old_model.id

            # Run registry update
            from agent.registry import update_registry
            trainer_results = [{
                "domain": "tabular",
                "strategy_summary": {
                    "most_common_model_family": "tree_based",
                    "average_score": 0.92,
                    "most_common_libraries": ["sklearn", "pandas"],
                    "cross_validation_pct": 60.0,
                    "n_top_submissions": 10,
                },
                "mlflow_run_id": "test-run-123",
                "model_uri": "runs:/test-run-123/model",
            }]
            result = await update_registry(db, trainer_results)

            assert len(result) == 1
            assert result[0]["domain"] == "tabular"

            # Verify old row is deprecated
            from sqlalchemy import select
            res = await db.execute(
                select(MarketplaceModel).where(MarketplaceModel.id == old_id)
            )
            old = res.scalar_one()
            assert old.status == MarketplaceModelStatus.deprecated, f"Old row status: {old.status}"

            # Verify new row is available
            res = await db.execute(
                select(MarketplaceModel).where(
                    MarketplaceModel.status == MarketplaceModelStatus.available,
                    MarketplaceModel.domain == "tabular",
                )
            )
            new = res.scalar_one()
            assert new.id != old_id
            assert "tree_based" in new.description

        print("  PASS: registry upserts and deprecates correctly")
    finally:
        await teardown_db()


async def test_11_post_agent_run_admin():
    """POST /agent/run works for admin user."""
    await setup_db()
    try:
        async with TestSession() as db:
            admin = User(
                email="admin@test.com",
                password_hash=hash_password("pass"),
                role=UserRole.admin,
            )
            db.add(admin)
            await db.commit()
            admin_id = admin.id

        token = create_access_token({"sub": str(admin_id), "email": "admin@test.com", "role": "admin"})

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/agent/run",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 200, f"Expected 200, got {res.status_code}: {res.text}"
            data = res.json()
            assert data["status"] in ("no_data", "success")

        print("  PASS: POST /agent/run works for admin")
    finally:
        await teardown_db()


async def test_12_post_agent_run_forbidden():
    """POST /agent/run returns 403 for non-admin."""
    await setup_db()
    try:
        async with TestSession() as db:
            user = User(
                email="participant@test.com",
                password_hash=hash_password("pass"),
                role=UserRole.participant,
            )
            db.add(user)
            await db.commit()
            uid = user.id

        token = create_access_token({"sub": str(uid), "email": "participant@test.com", "role": "participant"})

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/agent/run",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert res.status_code == 403, f"Expected 403, got {res.status_code}"

        print("  PASS: POST /agent/run returns 403 for non-admin")
    finally:
        await teardown_db()


# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    passed = 0
    failed = 0
    total = 12

    # Sync tests (1-9)
    sync_tests = [
        test_1_feature_extractor_libraries,
        test_2_feature_extractor_tree_based,
        test_3_feature_extractor_linear,
        test_4_feature_extractor_neural_net,
        test_5_feature_extractor_cross_validation,
        test_6_feature_extractor_hp_tuning,
        test_7_feature_extractor_feature_engineering,
        test_8_trainer_filters_top_20_higher_is_better,
        test_9_trainer_filters_top_20_lower_is_better,
    ]

    for t in sync_tests:
        try:
            t()
            passed += 1
        except Exception as exc:
            failed += 1
            print(f"  FAIL: {t.__name__}: {exc}")

    # Async tests (10-12)
    async_tests = [
        test_10_registry_upserts_and_deprecates,
        test_11_post_agent_run_admin,
        test_12_post_agent_run_forbidden,
    ]

    for t in async_tests:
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
