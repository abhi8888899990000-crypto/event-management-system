import os
import json
import joblib
import numpy as np
import pandas as pd
from backend.config import MODELS_DIR, LEVEL_0_BASELINE_MAE, LEVEL_0_DEFAULT_MEAN
from backend.ml.preprocessor import EventPreprocessor
from backend.database import db_session


REFERENCE_VENUE_CAPACITY = 5000.0


def calibrate_prediction_to_capacity(raw_pred, capacity):
    """Scale historical-style attendance prediction proportionally to venue capacity (0..capacity)."""
    base = max(0.0, float(raw_pred))
    if capacity is None:
        return round(base, 1)
    try:
        cap = float(capacity)
    except (TypeError, ValueError):
        return round(base, 1)
    if cap <= 0 or not np.isfinite(cap):
        return round(base, 1)
    scale = min(1.0, cap / REFERENCE_VENUE_CAPACITY)
    return round(min(cap, base * scale), 1)


class MLPredictionService:
    def __init__(self):
        self.pipeline = None
        self.model = None
        self.preprocessor = None
        self.metadata = None
        self.load_latest_model()

    @staticmethod
    def _resolve_model_path(raw_path):
        """Resolve stored metadata paths across Windows and Linux hosts via MODELS_DIR fallback."""
        if not raw_path:
            return None
        if os.path.exists(raw_path):
            return raw_path
        filename = str(raw_path).replace("\\", "/").split("/")[-1]
        if filename:
            candidate = os.path.join(MODELS_DIR, filename)
            if os.path.exists(candidate):
                return candidate
        return raw_path

    def load_latest_model(self):
        meta_file = os.path.join(MODELS_DIR, "latest_model_meta.json")
        if not os.path.exists(meta_file):
            print("[!] No trained model metadata found. Level-0 fallback will be used.")
            return False

        try:
            with open(meta_file, "r") as f:
                self.metadata = json.load(f)

            pipeline_file = self._resolve_model_path(self.metadata.get("pipeline_file"))
            model_file = self._resolve_model_path(self.metadata.get("model_file"))
            prep_file = self._resolve_model_path(self.metadata.get("preprocessor_file"))

            if pipeline_file and os.path.exists(pipeline_file):
                self.pipeline = joblib.load(pipeline_file)
                self.preprocessor = self.pipeline.named_steps.get("preprocessor")
                self.model = self.pipeline.named_steps.get("regressor")
                print(f"[+] Loaded unified pipeline {self.metadata.get('version_name')} successfully.")
                return True

            if model_file and os.path.exists(model_file) and prep_file and os.path.exists(prep_file):
                self.pipeline = None
                self.model = joblib.load(model_file)
                self.preprocessor = EventPreprocessor.load(prep_file)
                print(f"[+] Loaded model {self.metadata.get('version_name')} successfully.")
                return True

            print("[!] Model files referenced in metadata do not exist.")
            return False
        except Exception as e:
            print(f"[!] Error loading model: {e}")
            self.pipeline = None
            self.model = None
            self.preprocessor = None
            return False

    @property
    def is_model_available(self):
        if self.pipeline is not None and self.model is not None:
            return True
        return self.model is not None and self.preprocessor is not None

    def get_model_info(self):
        if self.is_model_available and self.metadata:
            return {
                "status": "ready",
                "version_name": self.metadata.get("version_name", "v1.0"),
                "model_type": self.metadata.get("model_type", "random_forest"),
                "trained_at": self.metadata.get("trained_at"),
                "level_0_mae": self.metadata.get("level_0_baseline_mae", LEVEL_0_BASELINE_MAE),
                "level_1_mae": self.metadata.get("level_1_model_mae"),
                "level_1_r2": self.metadata.get("level_1_r2"),
                "comparison": self.metadata.get("comparison"),
                "train_mean_attendance": self.metadata.get("train_mean_attendance", LEVEL_0_DEFAULT_MEAN),
                "is_fallback": False,
            }
        return {
            "status": "fallback_level_0",
            "version_name": "level_0_mean_baseline",
            "model_type": "mean_predictor",
            "trained_at": None,
            "level_0_mae": LEVEL_0_BASELINE_MAE,
            "level_1_mae": None,
            "level_1_r2": None,
            "comparison": None,
            "train_mean_attendance": LEVEL_0_DEFAULT_MEAN,
            "is_fallback": True,
            "fallback_label": "Level-0 Mean-Attendance Estimate (Fallback)",
        }

    def predict_attendance(self, candidates_df, log_predictions=True):
        """
        Estimate historical-style attendance from event attributes, falling back to
        Level-0 mean attendance when no trained model is available.
        """
        if isinstance(candidates_df, dict):
            candidates_df = pd.DataFrame([candidates_df])
        elif isinstance(candidates_df, list):
            candidates_df = pd.DataFrame(candidates_df)

        n_candidates = len(candidates_df)
        if n_candidates == 0:
            return []

        model_info = self.get_model_info()
        mean_val = model_info.get("train_mean_attendance", LEVEL_0_DEFAULT_MEAN)

        if not self.is_model_available:
            predictions = [
                {
                    "predicted_attendance": round(mean_val, 1),
                    "is_fallback": True,
                    "model_version": "Level-0 Mean Fallback",
                    "explanation": "Historical-style mean estimate (fallback)",
                }
                for _ in range(n_candidates)
            ]
        else:
            try:
                if self.pipeline is not None:
                    preds = self.pipeline.predict(candidates_df)
                else:
                    X = self.preprocessor.transform(candidates_df)
                    preds = self.model.predict(X)
                preds = np.clip(preds, 0, 100000)
                mae_val = model_info.get("level_1_mae")
                mae_note = f" (±{mae_val:.1f} MAE)" if mae_val is not None else ""
                predictions = [
                    {
                        "predicted_attendance": round(float(p), 1),
                        "is_fallback": False,
                        "model_version": self.metadata.get("version_name", "v1.0"),
                        "explanation": f"Historical-style attendance estimate via {self.metadata.get('model_type', 'ML')}{mae_note}",
                    }
                    for p in preds
                ]
            except Exception as e:
                print(f"[!] Inference exception: {e}. Defaulting to Level-0 fallback.")
                predictions = [
                    {
                        "predicted_attendance": round(mean_val, 1),
                        "is_fallback": True,
                        "model_version": "Level-0 Mean Fallback",
                        "explanation": f"Fallback applied due to inference error: {str(e)}",
                    }
                    for _ in range(n_candidates)
                ]

        cap_col = next((c for c in ("capacity", "Capacity") if hasattr(candidates_df, "columns") and c in candidates_df.columns), None)
        if cap_col is not None:
            for pred_data, cap_val in zip(predictions, candidates_df[cap_col].tolist()):
                pred_data["predicted_attendance"] = calibrate_prediction_to_capacity(
                    pred_data["predicted_attendance"],
                    cap_val,
                )

        if log_predictions and hasattr(candidates_df, "columns") and "event_id" in candidates_df.columns:
            try:
                with db_session() as (_conn, cursor):
                    for pred_data, (_, row) in zip(predictions, candidates_df.iterrows()):
                        cursor.execute(
                            """
                            INSERT INTO predictions (event_id, model_version_name, predicted_value)
                            VALUES (?, ?, ?)
                            """,
                            (
                                int(row["event_id"]),
                                pred_data["model_version"],
                                pred_data["predicted_attendance"],
                            ),
                        )
            except Exception as e:
                print(f"[!] Warning: Failed to log predictions: {e}")

        return predictions


ml_service = MLPredictionService()
