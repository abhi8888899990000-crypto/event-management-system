import json
import os
import sys
import time
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

# Ensure backend package can be imported
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from backend.config import (
    DATASET_PATH,
    LEVEL_0_BASELINE_MAE,
    MODELS_DIR,
    TARGET_COLUMN,
)
from backend.database import db_session
from backend.ml.preprocessor import EventPreprocessor, validate_schema


def evaluate_level_0_baseline(y_train, y_test):
    """
    Level 0 baseline: predict the training-set mean for every test row on 80/20 split seed 42.
    """
    train_mean = float(np.mean(y_train))
    y_pred_baseline = np.full_like(y_test, fill_value=train_mean, dtype=np.float64)
    baseline_mae = float(mean_absolute_error(y_test, y_pred_baseline))
    return train_mean, baseline_mae


def _build_regressor(model_type):
    if model_type == "random_forest":
        return RandomForestRegressor(n_estimators=80, max_depth=16, n_jobs=-1, random_state=42)
    if model_type == "hist_gb":
        return HistGradientBoostingRegressor(
            max_iter=200, learning_rate=0.08, max_leaf_nodes=63, random_state=42
        )
    if model_type == "linear":
        return LinearRegression()
    return Ridge(alpha=1.0, random_state=42)


def _record_model_version(version_name, mae, level_0_mae, file_path):
    try:
        with db_session() as (conn, cursor):
            cursor.execute(
                """
                INSERT INTO model_versions (version_name, mae, level_0_mae, file_path)
                VALUES (?, ?, ?, ?)
                """,
                (version_name, mae, level_0_mae, file_path),
            )
    except Exception as e:
        print(f"[!] Warning: Could not record model_version in DB: {e}")


def train_and_save_pipeline(
    csv_path=DATASET_PATH,
    max_rows=None,
    model_type="ridge",
    version_name="v1.0-ridge",
    models_dir=MODELS_DIR,
):
    """
    Train a single sklearn Pipeline(preprocessor + regressor) on an 80/20 seed-42 split,
    validate against Level-0 baseline, and save artifacts + metadata.
    """
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"Dataset CSV not found at {csv_path}")

    start_time = time.time()
    print(f"[*] Loading dataset from {csv_path} (max_rows={max_rows})...")
    df = pd.read_csv(csv_path, nrows=max_rows) if max_rows else pd.read_csv(csv_path)

    validation_result = validate_schema(df)
    total_rows = validation_result["rows"]
    print(f"[+] Dataset validation passed: {total_rows} rows x {validation_result['columns']} columns.")

    # Split raw dataframe 80/20 with seed=42 BEFORE fitting preprocessor to prevent leakage
    y = df[TARGET_COLUMN].values
    X_raw = df.drop(columns=[TARGET_COLUMN])
    X_train_raw, X_test_raw, y_train, y_test = train_test_split(
        X_raw, y, test_size=0.20, random_state=42
    )

    train_mean, level_0_mae = evaluate_level_0_baseline(y_train, y_test)
    print(f"[+] Level-0 Mean Baseline: Mean={train_mean:.2f}, MAE={level_0_mae:.2f}")

    preprocessor = EventPreprocessor(version=version_name)
    regressor = _build_regressor(model_type)
    full_pipeline = Pipeline([
        ("preprocessor", preprocessor),
        ("regressor", regressor),
    ])

    print(f"[*] Fitting unified Pipeline ({model_type})...")
    full_pipeline.fit(X_train_raw, y_train)

    y_pred = full_pipeline.predict(X_test_raw)
    level_1_mae = float(mean_absolute_error(y_test, y_pred))
    level_1_r2 = float(r2_score(y_test, y_pred))
    print(
        f"[+] {model_type} MAE: {level_1_mae:.2f} | R2: {level_1_r2:.4f} "
        f"(Baseline MAE={level_0_mae:.2f}, SRS Target < 1250.96)"
    )

    os.makedirs(models_dir, exist_ok=True)
    pipeline_file = os.path.join(models_dir, f"pipeline_{version_name}.joblib")
    model_file = os.path.join(models_dir, f"model_{version_name}.joblib")
    prep_file = os.path.join(models_dir, f"preprocessor_{version_name}.joblib")
    meta_file = os.path.join(models_dir, "latest_model_meta.json")

    fitted_preprocessor = full_pipeline.named_steps["preprocessor"]
    fitted_regressor = full_pipeline.named_steps["regressor"]
    joblib.dump(full_pipeline, pipeline_file)
    joblib.dump(fitted_regressor, model_file)
    fitted_preprocessor.save(prep_file)

    meta = {
        "version_name": version_name,
        "model_type": model_type,
        "trained_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "training_duration_seconds": round(time.time() - start_time, 2),
        "total_rows_trained": total_rows,
        "train_mean_attendance": train_mean,
        "level_0_baseline_mae": level_0_mae,
        "level_1_model_mae": level_1_mae,
        "level_1_r2": round(level_1_r2, 4),
        "beat_baseline": bool(level_1_mae < level_0_mae and level_1_mae < 1250.96),
        "pipeline_file": pipeline_file,
        "model_file": model_file,
        "preprocessor_file": prep_file,
    }

    with open(meta_file, "w") as f:
        json.dump(meta, f, indent=2)

    _record_model_version(version_name, level_1_mae, level_0_mae, pipeline_file)
    return meta


def train_and_select_best_model(
    csv_path=DATASET_PATH,
    max_rows=50000,
    models_dir=MODELS_DIR,
    candidates=("linear", "random_forest"),
):
    """
    Plan Step 1: Compare Linear Regression and Random Forest on the fixed 80/20 (seed=42) split,
    confirm winner beats 1250.96 MAE, and persist the winning pipeline as active.
    """
    results = {}
    for model_type in candidates:
        ver = f"v1.0-{model_type}"
        results[model_type] = train_and_save_pipeline(
            csv_path=csv_path,
            max_rows=max_rows,
            model_type=model_type,
            version_name=ver,
            models_dir=models_dir,
        )

    best_type = min(results.keys(), key=lambda m: results[m]["level_1_model_mae"])
    best_meta = dict(results[best_type])
    best_meta["comparison"] = {
        m: {
            "mae": round(results[m]["level_1_model_mae"], 2),
            "r2": results[m]["level_1_r2"],
        }
        for m in results
    }

    # Ensure latest_model_meta.json points to the winning pipeline
    meta_file = os.path.join(models_dir, "latest_model_meta.json")
    with open(meta_file, "w") as f:
        json.dump(best_meta, f, indent=2)

    print(
        f"[+] Selected winner: {best_type} (MAE={best_meta['level_1_model_mae']:.2f}, "
        f"R2={best_meta['level_1_r2']}, comparison={best_meta['comparison']})"
    )
    return best_meta


if __name__ == "__main__":
    sample_size = 50000 if len(sys.argv) < 2 else int(sys.argv[1])
    if sample_size == 0:
        sample_size = None
    train_and_select_best_model(max_rows=sample_size)
