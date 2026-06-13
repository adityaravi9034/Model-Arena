"""
Feature extractor: analyzes solution.py source code using AST parsing and regex
to extract structured features about the approach used.
"""

import ast
import re
import logging

logger = logging.getLogger(__name__)

# ── Model family detection patterns ────────────────────────

TREE_BASED_PATTERNS = [
    r"RandomForest", r"GradientBoosting", r"DecisionTree",
    r"XGB", r"xgboost", r"LightGBM", r"lgbm", r"CatBoost", r"catboost",
    r"ExtraTrees", r"AdaBoost",
]

LINEAR_PATTERNS = [
    r"LinearRegression", r"LogisticRegression", r"Ridge", r"Lasso",
    r"ElasticNet", r"SGDClassifier", r"SGDRegressor", r"SVC\b.*kernel.*linear",
    r"LinearSVC", r"LinearSVR",
]

NEURAL_NET_PATTERNS = [
    r"keras", r"tensorflow", r"tf\.", r"torch", r"nn\.Module",
    r"Sequential", r"MLPClassifier", r"MLPRegressor", r"neural",
    r"Dense\(", r"Conv[12]d",
]

ENSEMBLE_PATTERNS = [
    r"VotingClassifier", r"VotingRegressor", r"StackingClassifier",
    r"StackingRegressor", r"BaggingClassifier", r"BaggingRegressor",
]

# ── Hyperparameter tuning patterns ─────────────────────────

HP_TUNING_PATTERNS = [
    r"GridSearchCV", r"RandomizedSearchCV", r"BayesSearchCV",
    r"optuna", r"hyperopt", r"tune\.", r"Tuner",
    r"cross_val_score.*param", r"HalvingGridSearchCV",
]

# ── Cross-validation patterns ──────────────────────────────

CV_PATTERNS = [
    r"cross_val_score", r"cross_val_predict", r"cross_validate",
    r"KFold", r"StratifiedKFold", r"RepeatedKFold", r"LeaveOneOut",
    r"ShuffleSplit", r"StratifiedShuffleSplit", r"GroupKFold",
    r"TimeSeriesSplit", r"cv=\d", r"\.cv\s*=",
]

# ── Feature engineering patterns ───────────────────────────

FE_PATTERNS = [
    r"PolynomialFeatures", r"OneHotEncoder", r"LabelEncoder",
    r"StandardScaler", r"MinMaxScaler", r"RobustScaler",
    r"OrdinalEncoder", r"TargetEncoder",
    r"\.apply\(", r"\.map\(", r"\.transform\(",
    r"pd\.get_dummies", r"pd\.cut", r"pd\.qcut",
    r"\.fillna\(", r"\.replace\(", r"np\.log", r"np\.sqrt",
    r"ColumnTransformer", r"Pipeline",
    r"feature_importance", r"SelectKBest", r"PCA",
]


def _get_top_level_imports(source: str) -> list[str]:
    """Extract top-level import names using AST."""
    imports = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        # Fallback to regex for broken Python
        for match in re.finditer(r"^\s*(?:import|from)\s+(\w+)", source, re.MULTILINE):
            imports.add(match.group(1))
        return sorted(imports)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.add(node.module.split(".")[0])
    return sorted(imports)


def _detect_model_family(source: str) -> str:
    """Detect model family from source code patterns."""
    scores = {
        "tree_based": 0,
        "linear": 0,
        "neural_net": 0,
        "ensemble": 0,
    }
    for pattern in TREE_BASED_PATTERNS:
        if re.search(pattern, source, re.IGNORECASE):
            scores["tree_based"] += 1
    for pattern in LINEAR_PATTERNS:
        if re.search(pattern, source, re.IGNORECASE):
            scores["linear"] += 1
    for pattern in NEURAL_NET_PATTERNS:
        if re.search(pattern, source, re.IGNORECASE):
            scores["neural_net"] += 1
    for pattern in ENSEMBLE_PATTERNS:
        if re.search(pattern, source, re.IGNORECASE):
            scores["ensemble"] += 1

    if max(scores.values()) == 0:
        return "other"

    return max(scores, key=scores.get)


def _check_patterns(source: str, patterns: list[str]) -> bool:
    """Return True if any pattern matches."""
    for pattern in patterns:
        if re.search(pattern, source, re.IGNORECASE):
            return True
    return False


def extract_features(source_code: str) -> dict:
    """
    Extract structured features from a solution.py source string.

    Returns:
        {
            "libraries_used": ["sklearn", "pandas", ...],
            "model_family": "tree_based" | "linear" | "neural_net" | "ensemble" | "other",
            "uses_cross_validation": bool,
            "uses_feature_engineering": bool,
            "line_count": int,
            "has_hyperparameter_tuning": bool,
        }
    """
    return {
        "libraries_used": _get_top_level_imports(source_code),
        "model_family": _detect_model_family(source_code),
        "uses_cross_validation": _check_patterns(source_code, CV_PATTERNS),
        "uses_feature_engineering": _check_patterns(source_code, FE_PATTERNS),
        "line_count": len(source_code.splitlines()),
        "has_hyperparameter_tuning": _check_patterns(source_code, HP_TUNING_PATTERNS),
    }
