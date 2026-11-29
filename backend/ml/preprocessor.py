import math
import re
import pandas as pd
import numpy as np
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.preprocessing import OneHotEncoder
import joblib
import os
from backend.config import REQUIRED_COLUMNS, MODEL_FEATURE_COLUMNS, TARGET_COLUMN

_TRUE_TOKENS = {"true", "1", "1.0", "yes"}
_FALSE_TOKENS = {"false", "0", "0.0", "no"}


def normalize_bool_category(val):
    """Canonicalize boolean representations (True/False, 1/0, Yes/No) to 'True'/'False'."""
    if isinstance(val, (bool, np.bool_)):
        return "True" if val else "False"
    if pd.isna(val):
        return "False"
    token = str(val).strip().lower()
    if token in _TRUE_TOKENS:
        return "True"
    if token in _FALSE_TOKENS:
        return "False"
    return str(val).strip()

class SchemaValidationError(Exception):
    def __init__(self, missing_columns, message=None):
        self.missing_columns = missing_columns
        msg = message or f"Dataset schema validation failed. Missing required columns: {', '.join(missing_columns)}"
        super().__init__(msg)

class NumericValidationError(Exception):
    def __init__(self, field_name, value):
        self.field_name = field_name
        self.value = value
        super().__init__(f"Invalid numeric value '{value}' provided for field '{field_name}'. Must be a valid positive number.")

def parse_duration(val):
    """
    FR-1.6: Convert Duration values such as '1 hour' through '5 hours' into numeric hour values.
    Handles '1 hour', '2 hours', '3.5 hours', numeric ints/floats, etc.
    """
    if pd.isna(val):
        return 1.0
    if isinstance(val, (int, float)):
        return float(val)
    val_str = str(val).strip().lower()
    match = re.search(r"(\d+(\.\d+)?)", val_str)
    if match:
        return float(match.group(1))
    return 1.0

def validate_schema(df):
    """
    FR-1.3, FR-1.4, FR-1.5:
    Validates that df contains all 12 required dataset columns.
    Rejects and names each missing column if any are absent.
    """
    existing_cols = list(df.columns)
    missing_cols = [col for col in REQUIRED_COLUMNS if col not in existing_cols]
    if missing_cols:
        raise SchemaValidationError(missing_cols)
    return {
        "status": "valid",
        "rows": len(df),
        "columns": len(df.columns),
        "columns_list": existing_cols
    }

def validate_numeric_input(field_name, value, allow_none=True, min_val=0.0):
    """
    FR-2.6: Reject non-numeric values entered for numeric preference fields and identify the invalid field.
    """
    if value is None or value == "":
        if allow_none:
            return None
        raise NumericValidationError(field_name, value)
    try:
        num = float(value)
        if math.isnan(num) or math.isinf(num):
            raise NumericValidationError(field_name, value)
        if num < min_val:
            raise NumericValidationError(field_name, f"{value} (must be >= {min_val})")
        return num
    except (ValueError, TypeError):
        raise NumericValidationError(field_name, value)

class EventPreprocessor(BaseEstimator, TransformerMixin):
    """
    NFR-4: A versioned sklearn-compatible preprocessing pipeline so identical categorical
    encoding, boolean normalization, and Duration conversion run in training and inference.
    """
    def __init__(self, version="1.0.0"):
        self.version = version
        self.categorical_cols = [
            "Event Type", "Location", "Weather", "Day of Week", 
            "Topic", "Sponsor", "Social Media Promotion"
        ]
        self.boolean_categorical_cols = {"Sponsor", "Social Media Promotion"}
        self.numeric_cols = [
            "Ticket Price", "Number of Speakers", "Duration", "Marketing Budget"
        ]
        self.encoder = None
        self.feature_names = None

    def _prepare_dataframe(self, df, default_duration=2.0):
        """Normalize durations, numeric fields, and canonical boolean categories identically in fit/transform."""
        df_clean = df.copy()

        if "Duration" in df_clean.columns:
            df_clean["Duration"] = df_clean["Duration"].apply(parse_duration)
        else:
            df_clean["Duration"] = default_duration

        for col in self.numeric_cols:
            if col in df_clean.columns:
                df_clean[col] = pd.to_numeric(df_clean[col], errors="coerce").fillna(0.0)
            else:
                df_clean[col] = 0.0

        bool_cols = getattr(self, "boolean_categorical_cols", {"Sponsor", "Social Media Promotion"})
        for col in self.categorical_cols:
            if col not in df_clean.columns:
                df_clean[col] = "Unknown"
            elif col in bool_cols:
                df_clean[col] = df_clean[col].apply(normalize_bool_category)
            else:
                df_clean[col] = df_clean[col].astype(str)

        return df_clean

    def fit(self, df, y=None):
        missing_features = [c for c in MODEL_FEATURE_COLUMNS if c not in df.columns]
        if missing_features:
            raise SchemaValidationError(missing_features)
        df_clean = self._prepare_dataframe(df, default_duration=1.0)

        # Fit OneHotEncoder
        self.encoder = OneHotEncoder(sparse_output=False, handle_unknown="ignore")
        self.encoder.fit(df_clean[self.categorical_cols])
        
        cat_feature_names = list(self.encoder.get_feature_names_out(self.categorical_cols))
        self.feature_names = self.numeric_cols + cat_feature_names
        return self

    def transform(self, df):
        df_clean = self._prepare_dataframe(df, default_duration=2.0)

        X_num = df_clean[self.numeric_cols].values
        X_cat = self.encoder.transform(df_clean[self.categorical_cols])
        return np.hstack([X_num, X_cat])

    def save(self, filepath):
        joblib.dump({
            "version": self.version,
            "encoder": self.encoder,
            "categorical_cols": self.categorical_cols,
            "numeric_cols": self.numeric_cols,
            "feature_names": self.feature_names
        }, filepath)

    @classmethod
    def load(cls, filepath):
        data = joblib.load(filepath)
        instance = cls(version=data.get("version", "1.0.0"))
        instance.encoder = data["encoder"]
        instance.categorical_cols = data["categorical_cols"]
        instance.numeric_cols = data["numeric_cols"]
        instance.feature_names = data.get("feature_names")
        return instance
