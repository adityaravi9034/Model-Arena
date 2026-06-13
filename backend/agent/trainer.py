"""
Trainer: filters top submissions per domain, trains LightGBM classifiers
to predict model_family, computes strategy summaries, and logs to MLflow.
"""

import logging
from collections import Counter

logger = logging.getLogger(__name__)

# Minimum number of top submissions needed to train a model for a domain
MIN_SAMPLES_PER_DOMAIN = 5
TOP_PERCENTILE = 0.20  # top 20%

# Model family label encoding
FAMILY_LABELS = ["tree_based", "linear", "neural_net", "ensemble", "other"]
FAMILY_TO_INT = {f: i for i, f in enumerate(FAMILY_LABELS)}


def _filter_top_submissions(records: list[dict]) -> dict[str, list[dict]]:
    """
    Group records by domain, then filter to top 20% by score.
    For accuracy/f1: higher is better. For rmse: lower is better.
    """
    by_domain: dict[str, list[dict]] = {}
    for rec in records:
        domain = rec["domain"]
        by_domain.setdefault(domain, []).append(rec)

    top_by_domain: dict[str, list[dict]] = {}
    for domain, recs in by_domain.items():
        if not recs:
            continue
        metric = recs[0]["evaluation_metric"]
        reverse = metric in ("accuracy", "f1")  # higher is better
        recs.sort(key=lambda r: r["score"] or 0, reverse=reverse)

        n_top = max(1, int(len(recs) * TOP_PERCENTILE))
        top_by_domain[domain] = recs[:n_top]
        logger.info(
            "Domain %s: %d total submissions, keeping top %d (metric=%s)",
            domain, len(recs), n_top, metric,
        )

    return top_by_domain


def _compute_strategy_summary(records: list[dict]) -> dict:
    """Compute aggregate strategy summary for a domain's top submissions."""
    families = [r["features"]["model_family"] for r in records]
    scores = [r["score"] for r in records if r["score"] is not None]
    all_libs = []
    for r in records:
        all_libs.extend(r["features"]["libraries_used"])
    cv_count = sum(1 for r in records if r["features"]["uses_cross_validation"])

    family_counts = Counter(families)
    lib_counts = Counter(all_libs)

    return {
        "most_common_model_family": family_counts.most_common(1)[0][0] if family_counts else "other",
        "average_score": round(sum(scores) / len(scores), 6) if scores else 0.0,
        "most_common_libraries": [lib for lib, _ in lib_counts.most_common(5)],
        "cross_validation_pct": round(cv_count / len(records) * 100, 1) if records else 0.0,
        "n_top_submissions": len(records),
    }


def _prepare_features_matrix(records: list[dict]) -> tuple[list[list], list[int]]:
    """Convert feature dicts to numeric matrix + label vector."""
    X = []
    y = []
    for rec in records:
        feat = rec["features"]
        X.append([
            int(feat["uses_cross_validation"]),
            int(feat["uses_feature_engineering"]),
            feat["line_count"],
            int(feat["has_hyperparameter_tuning"]),
        ])
        y.append(FAMILY_TO_INT.get(feat["model_family"], 4))  # 4 = "other"
    return X, y


def train_models(records_with_features: list[dict]) -> list[dict]:
    """
    Train LightGBM classifiers per domain. Returns list of:
    {domain, strategy_summary, mlflow_run_id, model_uri}

    records_with_features: list of dicts from ingestor, each augmented with
    a "features" key from the feature extractor.
    """
    top_by_domain = _filter_top_submissions(records_with_features)
    results = []

    for domain, top_records in top_by_domain.items():
        strategy = _compute_strategy_summary(top_records)

        if len(top_records) < MIN_SAMPLES_PER_DOMAIN:
            logger.info(
                "Domain %s has only %d top submissions (need %d), skipping model training",
                domain, len(top_records), MIN_SAMPLES_PER_DOMAIN,
            )
            results.append({
                "domain": domain,
                "strategy_summary": strategy,
                "mlflow_run_id": None,
                "model_uri": None,
            })
            continue

        # Train LightGBM model
        X, y = _prepare_features_matrix(top_records)

        try:
            import lightgbm as lgb
            import mlflow
            import mlflow.lightgbm
            import numpy as np
            from sklearn.metrics import accuracy_score

            X_np = np.array(X)
            y_np = np.array(y)

            # Simple train — we're learning patterns, not deploying predictions
            train_data = lgb.Dataset(
                X_np, label=y_np,
                feature_name=[
                    "uses_cross_validation", "uses_feature_engineering",
                    "line_count", "has_hyperparameter_tuning",
                ],
            )

            params = {
                "objective": "multiclass",
                "num_class": len(FAMILY_LABELS),
                "metric": "multi_logloss",
                "verbosity": -1,
                "num_leaves": 8,
                "learning_rate": 0.1,
                "n_estimators": 50,
            }

            model = lgb.train(params, train_data, num_boost_round=50)

            # Compute train accuracy
            preds = model.predict(X_np)
            pred_labels = np.argmax(preds, axis=1)
            train_acc = accuracy_score(y_np, pred_labels)

            # Log to MLflow
            with mlflow.start_run(run_name=f"agent-{domain}") as run:
                mlflow.log_params({
                    "domain": domain,
                    "n_samples": len(top_records),
                    "top_pct": TOP_PERCENTILE,
                })
                mlflow.log_metric("train_accuracy", train_acc)
                mlflow.lightgbm.log_model(model, artifact_path="model")

                run_id = run.info.run_id
                model_uri = f"runs:/{run_id}/model"

            logger.info(
                "Domain %s: trained LightGBM (n=%d, train_acc=%.3f, run_id=%s)",
                domain, len(top_records), train_acc, run_id,
            )

            results.append({
                "domain": domain,
                "strategy_summary": strategy,
                "mlflow_run_id": run_id,
                "model_uri": model_uri,
            })

        except ImportError as exc:
            logger.warning(
                "LightGBM/MLflow not available, skipping training for %s: %s",
                domain, exc,
            )
            results.append({
                "domain": domain,
                "strategy_summary": strategy,
                "mlflow_run_id": None,
                "model_uri": None,
            })

        except Exception as exc:
            logger.exception("Training failed for domain %s: %s", domain, exc)
            results.append({
                "domain": domain,
                "strategy_summary": strategy,
                "mlflow_run_id": None,
                "model_uri": None,
            })

    return results
