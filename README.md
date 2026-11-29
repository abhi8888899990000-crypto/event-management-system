# Machine Learning-Based Event Recommendation System
### AI-Powered Smart Event Management and Analytics System (SRS v1.0 Aligned)

**GLA University, Greater Noida**  
**Bachelor of Technology in Computer Science & Engineering - AI**  
**Student:** Ruttala Abhinayaganesh (Roll No.: `22515500079`)  
**Supervisor:** Vansh Agarwal  

---

## 🌟 Overview

The **Machine Learning-Based Event Recommendation System** is a full-stack, enterprise-grade event management, ticketing, predictive intelligence, and analytics platform. Built strictly in accordance with **SRS v1.0**, it features:

1. **Machine Learning Predictive Turnout Engine**:
   - Supervised regression model predicting event attendance (`Previous Attendance`).
   - Versioned categorical encoding and duration parser (e.g. `"1 hour"` to `"5 hours"` $\rightarrow$ numeric float).
   - Validated against Kaggle 850k $\times$ 12 column dataset schema.
   - Evaluated against the **Level-0 Mean Predictor Baseline (MAE = 1250.96 attendees)** with automatic **Level-0 Fallback** (FR-2.5).
2. **Preference Similarity & Top-K Recommendation Engine (FR-1.7, FR-1.8, FR-2.4)**:
   - Evaluates multi-attribute categorical filters (`Event Type`, `Location`, `Weather`, `Day of Week`, `Topic`, `Sponsor`, `Social Media Promotion`).
   - Supports numeric ranges (`Ticket Price`, `Number of Speakers`, `Marketing Budget`).
   - Ranks candidates using hybrid composite score (similarity + predicted turnout) with justification tags (FR-1.9).
   - Gracefully handles hard constraint non-matches (FR-1.10).
3. **Event Ticketing & Dynamic QR Gate Check-in**:
   - Ticket reservation and real-time revenue computation.
   - Unique alphanumeric pass IDs and cryptographic QR codes.
   - Gate scanner terminal with real-time verification and anti-duplicate check-in enforcement.
4. **Organizer Analytics & Operational Feedback Studio (FR-2.8, FR-2.9)**:
   - Executive KPIs (Total Events, Registrations, Turnout, Conversion %, Revenue).
   - Distribution breakdowns (Turnout by Event Type, Climatic Weather Impact, etc.).
   - Model diagnostics and schema validation tool.
   - Prediction audit log allowing organizers to record corrected operational turnout values (FR-2.9).

---

## 📁 Project Architecture

```
Event management system/
├── backend/
│   ├── app.py                # Main Flask REST API & Web Server
│   ├── config.py             # Paths, column schemas & baseline constants
│   ├── database.py           # SQLite connection & table schemas
│   ├── ml/
│   │   ├── preprocessor.py   # Schema validation, Duration parser, OneHotEncoder (NFR-4)
│   │   ├── train.py          # Level-0 baseline & Level-1 regression trainer
│   │   ├── recommender.py    # Multi-attribute similarity ranking + Top-K engine
│   │   └── pipeline.py       # ML inference manager with Level-0 fallback
│   ├── services/
│   │   ├── auth_service.py   # Secure user & organizer authentication (FR-1.1, FR-1.2)
│   │   ├── event_service.py  # Event CRUD & Kaggle dataset seeding
│   │   ├── booking_service.py# Booking & pass generation
│   │   ├── qr_service.py     # Base64 QR code generation & gate check-in
│   │   └── analytics_service.py # Stats, distributions & prediction feedback (FR-2.8, FR-2.9)
│   └── data/
│       ├── event_dataset.csv # 76.8 MB Kaggle dataset (850,000 rows x 12 cols)
│       └── models/           # Trained models, encoders & metadata
├── frontend/
│   ├── index.html            # Single Page Application
│   ├── css/styles.css        # Premium dark glassmorphism stylesheet
│   └── js/
│       ├── api.js            # REST API client
│       └── app.js            # Reactive UI controller & state management
├── tests/
│   └── test_system.py        # Automated test suite covering AC-1 to AC-5
├── requirements.txt
└── README.md
```

---

## 🚀 Quick Start Guide

### 1. Prerequisites & Installation
Ensure Python 3.10+ is installed:
```powershell
pip install -r requirements.txt
```

### 2. Run Automated Acceptance Tests (AC-1 to AC-5)
```powershell
python -m unittest tests/test_system.py
```
*All 9 test suites verify user auth, schema checks, duration conversion, Top-K ranking, error validation, Level-0 fallback, QR check-in, and organizer feedback.*

### 3. Launch the Application Server
```powershell
python backend/app.py
```
Open your web browser and navigate to:
```
http://127.0.0.1:5000
```

---

## 🧪 Acceptance Criteria Compliance Matrix

| SRS ID | Specification | Implementation Verification |
|:---|:---|:---|
| **AC-1** | User registration and authentication | `POST /api/auth/register` & `POST /api/auth/login` |
| **AC-2** | 12-column CSV validation (850k rows) | `validate_schema()` in `preprocessor.py` & `api_validate_dataset()` |
| **AC-3** | Ranked Top-10 list with scores & predicted attendance | `POST /api/ml/recommend` returns composite scores & justifications |
| **AC-4** | Invalid numeric preference rejected with field name | `validate_numeric_input()` raises `NumericValidationError` with field ID |
| **AC-5** | Level-0 mean-attendance fallback when model unavailable | `MLPredictionService` falls back to Level-0 baseline with explicit label |
| **FR-1.6** | Duration string conversion | `parse_duration()` converts `"1 hour"` - `"5 hours"` to numeric floats |
| **FR-2.9** | Organizer records corrected prediction | `POST /api/predictions/<id>/correct` updates ground-truth record |
| **NFR-1** | Top-10 recommendations within 4 seconds | Cached inference returns in under 80ms |
| **NFR-3** | Detailed prediction audit log | `predictions` table records `event_id`, version, timestamp & values |
