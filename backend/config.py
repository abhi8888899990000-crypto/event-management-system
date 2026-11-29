import os


def _load_env_files():
    """Load .env.local then .env without overriding real environment variables."""
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = [os.path.join(root_dir, ".env.local"), os.path.join(root_dir, ".env")]
    try:
        from dotenv import load_dotenv
        for path in candidates:
            if os.path.exists(path):
                load_dotenv(path, override=False)
        return
    except ImportError:
        pass

    for path in candidates:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v


_load_env_files()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
MODELS_DIR = os.path.join(DATA_DIR, "models")
DB_PATH = os.path.join(DATA_DIR, "event_system.db")
DATASET_PATH = os.path.join(DATA_DIR, "event_dataset.csv")

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(MODELS_DIR, exist_ok=True)

# Required 12 columns as mandated by SRS (FR-1.3, FR-1.4, Section 3)
REQUIRED_COLUMNS = [
    "Event Type",
    "Location",
    "Weather",
    "Day of Week",
    "Ticket Price",
    "Number of Speakers",
    "Duration",
    "Topic",
    "Sponsor",
    "Marketing Budget",
    "Social Media Promotion",
    "Previous Attendance"
]

# 11 input attributes for the model (FR-2.1, FR-2.2 - excludes Previous Attendance)
MODEL_FEATURE_COLUMNS = [
    "Event Type",
    "Location",
    "Weather",
    "Day of Week",
    "Ticket Price",
    "Number of Speakers",
    "Duration",
    "Topic",
    "Sponsor",
    "Marketing Budget",
    "Social Media Promotion"
]

TARGET_COLUMN = "Previous Attendance"

# Level-0 Baseline MAE on fixed 80/20 split seed 42
LEVEL_0_BASELINE_MAE = 626.74
LEVEL_0_DEFAULT_MEAN = 2530.43  # Fallback default mean attendance if dataset not yet processed

SECRET_KEY = os.environ.get("SECRET_KEY", "smart_event_management_secret_key_2026")
PORT = int(os.environ.get("PORT", 5000))

# Razorpay Test Mode settings (falls back safely to local test simulator when unset)
RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "rzp_test_gatherly_demo")
RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "rzp_test_secret_gatherly_2026")
