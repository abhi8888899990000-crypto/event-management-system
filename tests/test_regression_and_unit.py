import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("GATHERLY_USE_SQLITE", "1")

import numpy as np
import pandas as pd
import backend.database as database
from backend.app import app
from backend.ml.pipeline import ml_service
from backend.ml.preprocessor import (
    EventPreprocessor,
    NumericValidationError,
    parse_duration,
    validate_numeric_input,
)
from backend.ml.recommender import (
    calculate_event_similarity,
    parse_preference_filters,
    recommend_events,
)
from backend.migrate_isolation_and_audit import migrate_database
from backend.ml.train import train_and_select_best_model
from backend.services.auth_service import seed_default_users
from backend.services.booking_service import create_booking
from backend.services.event_service import create_event
from backend.services.payment_service import compute_razorpay_signature, verify_razorpay_payment
from backend.services.qr_service import generate_qr_base64, verify_and_checkin_ticket


class RegressionAndUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_db_path = database.DB_PATH
        cls._tmp_dir = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(cls._tmp_dir.name, "test_isolated.db")
        database.init_db()
        seed_default_users()

        sample_events = [
            {
                "title": "Budget Tech Meetup",
                "event_type": "Workshop",
                "location": "Lagos",
                "weather": "Sunny",
                "day_of_week": "Saturday",
                "ticket_price": 120.0,
                "number_of_speakers": 2,
                "duration_hours": 2.0,
                "topic": "Technology",
                "sponsor": "Yes",
                "marketing_budget": 1500.0,
                "social_media_promotion": 1,
                "previous_attendance": 1200,
                "capacity": 500,
            },
            {
                "title": "Mid-Tier Design Forum",
                "event_type": "Seminar",
                "location": "Abuja",
                "weather": "Cloudy",
                "day_of_week": "Sunday",
                "ticket_price": 600.0,
                "number_of_speakers": 4,
                "duration_hours": 3.0,
                "topic": "Art",
                "sponsor": "No",
                "marketing_budget": 3000.0,
                "social_media_promotion": 0,
                "previous_attendance": 1600,
                "capacity": 300,
            },
            {
                "title": "Enterprise Cloud Summit",
                "event_type": "Conference",
                "location": "Lagos",
                "weather": "Sunny",
                "day_of_week": "Friday",
                "ticket_price": 200.0,
                "number_of_speakers": 6,
                "duration_hours": 5.0,
                "topic": "Technology",
                "sponsor": "Yes",
                "marketing_budget": 9000.0,
                "social_media_promotion": 1,
                "previous_attendance": 3400,
                "capacity": 1000,
            },
            {
                "title": "Luxury Founder Gala",
                "event_type": "Conference",
                "location": "Lagos",
                "weather": "Rainy",
                "day_of_week": "Saturday",
                "ticket_price": 1500.0,
                "number_of_speakers": 5,
                "duration_hours": 4.0,
                "topic": "Business",
                "sponsor": "Yes",
                "marketing_budget": 8000.0,
                "social_media_promotion": 1,
                "previous_attendance": 2700,
                "capacity": 250,
            },
        ]
        for ev in sample_events:
            create_event(ev, organizer_id=1)

    @classmethod
    def tearDownClass(cls):
        database.DB_PATH = cls._orig_db_path
        cls._tmp_dir.cleanup()

    def setUp(self):
        self.client = app.test_client()

    def _login_as(self, email, password):
        resp = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(resp.status_code, 200)
        return resp.get_json()["user"]

    # ==================== STEP 2: AUTH & ROLE ROUTE PROTECTION ====================
    def test_auth_decorators_block_anonymous_and_wrong_role_access(self):
        """Plan Step 2: Protected routes reject unauthenticated (401) and non-organizer (403)."""
        self.assertEqual(self.client.post("/api/events", json={"title": "X"}).status_code, 401)
        self.assertEqual(self.client.post("/api/ml/predict", json={}).status_code, 401)
        self.assertEqual(self.client.post("/api/bookings", json={"event_id": 1}).status_code, 401)
        self.assertEqual(self.client.get("/api/analytics/overview").status_code, 401)
        self.assertEqual(self.client.post("/api/checkin/verify", json={"qr_token": "abc"}).status_code, 401)

        # Sign in as regular user
        self._login_as("attendee@eventms.com", "User@123")
        self.assertEqual(self.client.post("/api/events", json={"title": "X"}).status_code, 403)
        self.assertEqual(self.client.post("/api/ml/predict", json={}).status_code, 403)
        self.assertEqual(self.client.delete("/api/events/1").status_code, 403)
        self.assertEqual(self.client.get("/api/analytics/overview").status_code, 403)
        self.assertEqual(self.client.post("/api/checkin/verify", json={"qr_token": "abc"}).status_code, 403)

    # ==================== P0 REGRESSION TESTS ====================
    def test_filtered_recommendations_log_exact_predictions_without_index_error(self):
        """Filtered recommendation logging preserves exact event_id alignment without IndexError or DB lock."""
        with database.db_session() as (_c, cur):
            cur.execute("DELETE FROM predictions")
            cur.execute("DELETE FROM recommendation_results")
            cur.execute("DELETE FROM recommendation_requests")

        res = recommend_events({"max_ticket_price": 250.0, "top_k": 5}, user_id=1)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["total_matching"], 2)

        with database.db_session() as (_c, cur):
            rows = cur.execute("SELECT event_id, predicted_value FROM predictions ORDER BY event_id ASC").fetchall()
            req_count = cur.execute("SELECT COUNT(*) FROM recommendation_requests").fetchone()[0]

        self.assertEqual(req_count, 1)
        self.assertEqual(len(rows), 2)
        rec_by_id = {r["event_id"]: r["predicted_attendance"] for r in res["recommendations"]}
        for row in rows:
            self.assertAlmostEqual(row["predicted_value"], rec_by_id[row["event_id"]], places=1)

    # ==================== STEP 3: ORGANIZER PREDICT + VALIDATION + CRUD ====================
    def test_organizer_predict_validates_text_and_create_saves_prediction(self):
        """Plan Step 3: Numeric fields reject text; /predict returns X of Y seats; POST /api/events saves prediction."""
        self._login_as("organizer@eventms.com", "Admin@123")

        bad_pred = self.client.post("/api/ml/predict", json={"ticket_price": "free_text", "capacity": 500})
        self.assertEqual(bad_pred.status_code, 400)
        self.assertFalse(bad_pred.get_json()["success"])

        pred_3500 = self.client.post("/api/ml/predict", json={
            "event_type": "Concert",
            "location": "Lagos",
            "weather": "Sunny",
            "day_of_week": "Saturday",
            "ticket_price": 300,
            "number_of_speakers": 2,
            "duration_hours": 2,
            "topic": "Fun",
            "sponsor": "Yes",
            "marketing_budget": 5500,
            "social_media_promotion": 1,
            "capacity": 3500,
        })
        self.assertEqual(pred_3500.status_code, 200)
        d3500 = pred_3500.get_json()
        self.assertIn("of 3,500 seats", d3500["estimate_summary"])
        self.assertGreater(d3500["predicted_attendance"], 0)
        self.assertLessEqual(d3500["predicted_attendance"], 3500)

        pred_900 = self.client.post("/api/ml/predict", json={
            "event_type": "Concert",
            "location": "Lagos",
            "weather": "Sunny",
            "day_of_week": "Saturday",
            "ticket_price": 300,
            "number_of_speakers": 2,
            "duration_hours": 2,
            "topic": "Fun",
            "sponsor": "Yes",
            "marketing_budget": 5500,
            "social_media_promotion": 1,
            "capacity": 900,
        })
        self.assertEqual(pred_900.status_code, 200)
        d900 = pred_900.get_json()
        self.assertIn("of 900 seats", d900["estimate_summary"])
        self.assertGreater(d900["predicted_attendance"], 0)
        self.assertLessEqual(d900["predicted_attendance"], 900)
        self.assertLess(d900["predicted_attendance"], d3500["predicted_attendance"])

        create_resp = self.client.post("/api/events", json={
            "title": "Lagos Live Concert",
            "event_type": "Concert",
            "location": "Lagos",
            "topic": "Fun",
            "ticket_price": 300.0,
            "number_of_speakers": 2,
            "duration_hours": 2,
            "capacity": 900,
            "marketing_budget": 5500.0,
            "social_media_promotion": 1,
        })
        self.assertEqual(create_resp.status_code, 201)
        ev = create_resp.get_json()["event"]
        self.assertEqual(ev["organizer_id"], 1)
        self.assertIsNotNone(ev["predicted_attendance"])
        self.assertLessEqual(ev["predicted_attendance"], 900)

        rec_res = recommend_events({"location": "Lagos", "top_k": 10})
        for rec in rec_res.get("recommendations", []):
            self.assertLessEqual(rec["predicted_attendance"], rec["capacity"])

        del_resp = self.client.delete(f"/api/events/{ev['event_id']}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(self.client.get(f"/api/events/{ev['event_id']}").status_code, 404)

    # ==================== STEP 4: USER FILTERS & RANKING ====================
    def test_user_preference_filtering_location_count_and_ranges(self):
        """Plan Step 4: Filters narrow by location/type/topic cleanly and report count + where."""
        res = recommend_events({"location": "Abuja", "top_k": 10})
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["total_matching"], 1)
        self.assertEqual(res["location_counts"], {"Abuja": 1})
        self.assertEqual(res["recommendations"][0]["location"], "Abuja")

        high_match, reasons = calculate_event_similarity({"Ticket Price": 1500.0}, {"min_ticket_price": 1000.0})
        below_min, _ = calculate_event_similarity({"Ticket Price": 600.0}, {"min_ticket_price": 1000.0})
        self.assertGreater(high_match, below_min)
        self.assertTrue(any("1500" in r for r in reasons))

        with self.assertRaises(NumericValidationError):
            parse_preference_filters({"min_ticket_price": 500, "max_ticket_price": 100})

    # ==================== STEP 5 & 6: RAZORPAY TEST PAYMENT + CHECK-IN ====================
    def test_booking_capacity_payment_verification_and_unpaid_checkin_rejection(self):
        """
        Plan Steps 5 & 6:
        - Enforce event capacity.
        - Reject tampered Razorpay signatures.
        - Reject unpaid tickets at gate check-in (UNPAID_TICKET).
        - Accept paid tickets once, update revenue/registrations/checked_in.
        """
        limited_ev = create_event({"title": "VIP Salon", "ticket_price": 500.0, "capacity": 5}, organizer_id=1)
        with self.assertRaises(ValueError):
            create_booking(user_id=2, event_id=limited_ev["event_id"], quantity=6)

        pending = create_booking(user_id=2, event_id=limited_ev["event_id"], quantity=2)
        order_id = pending["razorpay_order"]["order_id"]

        # Unpaid check-in is blocked even if ticket_code is queried before payment -> INVALID or UNPAID
        self.assertFalse(verify_and_checkin_ticket(pending["ticket_code"])["success"])

        # Bad signature must fail cleanly
        with self.assertRaises(ValueError):
            verify_razorpay_payment(pending["booking_id"], order_id, "pay_bad", "forged_sig")

        # Valid HMAC-SHA256 verification pays booking & issues valid tickets
        pay_id = "pay_test_valid_99"
        sig = compute_razorpay_signature(order_id, pay_id)
        paid = verify_razorpay_payment(pending["booking_id"], order_id, pay_id, sig)
        self.assertTrue(paid["success"])
        self.assertEqual(paid["status"], "paid")
        self.assertEqual(len(paid["tickets"]), 2)

        # Gate check-in accepts paid ticket using either ticket_code or qr_token
        checkin = verify_and_checkin_ticket(paid["tickets"][0]["ticket_code"])
        self.assertTrue(checkin["success"])

        # Subsequent unpaid pending booking with pre-created ticket check (forced state check)
        pending2 = create_booking(user_id=2, event_id=limited_ev["event_id"], quantity=1)
        with database.db_session() as (_c, cur):
            cur.execute(
                "INSERT INTO tickets (booking_id, event_id, ticket_code, qr_token, status) VALUES (?, ?, 'EVT-UNPAID', 'QR-UNPAID', 'valid')",
                (pending2["booking_id"], limited_ev["event_id"]),
            )
        unpaid_res = verify_and_checkin_ticket("QR-UNPAID")
        self.assertFalse(unpaid_res["success"])
        self.assertEqual(unpaid_res["error_code"], "UNPAID_TICKET")

        self.assertEqual(verify_and_checkin_ticket(None)["error_code"], "INVALID_TOKEN")
        self.assertTrue(generate_qr_base64("QR-SAMPLE").startswith("data:image/png;base64,"))

    def test_unknown_api_route_and_invalid_query_params_return_json_400_404(self):
        """API error handling returns JSON 400/404 cleanly instead of HTML or 500."""
        self.assertEqual(self.client.get("/api/does/not/exist").status_code, 404)
        self.assertEqual(self.client.get("/api/events?limit=bad").status_code, 400)
        self._login_as("organizer@eventms.com", "Admin@123")
        self.assertEqual(self.client.get("/api/analytics/predictions?limit=abc").status_code, 400)

        ov = self.client.get("/api/analytics/overview").get_json()
        dist = self.client.get("/api/analytics/distribution").get_json()
        self.assertGreaterEqual(ov["total_events"], 4)
        self.assertIn("by_event_performance", dist)

    # ==================== STEP 1: ML PIPELINE QUALITY & PREPROCESSOR ====================
    def test_validate_numeric_input_rejects_nan_and_inf(self):
        for bad in ["nan", "NaN", "inf", "-inf", float("nan"), float("inf")]:
            with self.assertRaises(NumericValidationError):
                validate_numeric_input("min_ticket_price", bad)

    def test_preprocessor_normalizes_sponsor_and_promotion_formats(self):
        train_df = pd.DataFrame([
            {
                "Event Type": "Concert", "Location": "Lagos", "Weather": "Sunny",
                "Day of Week": "Saturday", "Ticket Price": 50.0, "Number of Speakers": 5,
                "Duration": "4 hours", "Topic": "Music", "Sponsor": True,
                "Marketing Budget": 8000.0, "Social Media Promotion": True,
                "Previous Attendance": 3500,
            },
            {
                "Event Type": "Birthday", "Location": "Kano", "Weather": "Rainy",
                "Day of Week": "Monday", "Ticket Price": 150.0, "Number of Speakers": 1,
                "Duration": "1 hour", "Topic": "Fun", "Sponsor": False,
                "Marketing Budget": 1200.0, "Social Media Promotion": False,
                "Previous Attendance": 500,
            },
        ])
        prep = EventPreprocessor(version="bool-test").fit(train_df)
        bool_row = train_df.drop(columns=["Previous Attendance"]).iloc[[0]].copy()
        db_style_row = bool_row.copy()
        db_style_row["Sponsor"] = "Yes"
        db_style_row["Social Media Promotion"] = "yes"
        np.testing.assert_allclose(prep.transform(bool_row), prep.transform(db_style_row))

        save_path = os.path.join(self._tmp_dir.name, "prep.joblib")
        prep.save(save_path)
        loaded = EventPreprocessor.load(save_path)
        self.assertEqual(loaded.transform(db_style_row).shape[0], 1)

    def test_active_model_beats_baseline_and_select_best_compares_linear_vs_rf(self):
        """Plan Step 1: Active pipeline beats 1250.96 & training compares LinearRegression vs RandomForest."""
        info = ml_service.get_model_info()
        self.assertFalse(info["is_fallback"])
        self.assertLess(info["level_1_mae"], 1250.96)
        self.assertLess(info["level_1_mae"], info["level_0_mae"] * 0.6)

        candidates = pd.DataFrame([
            {
                "Event Type": "Concert", "Location": "Lagos", "Weather": "Sunny",
                "Day of Week": "Saturday", "Ticket Price": 40.0, "Number of Speakers": 8,
                "Duration": 4.0, "Topic": "Music", "Sponsor": "Yes",
                "Marketing Budget": 9500.0, "Social Media Promotion": True,
            },
            {
                "Event Type": "Concert", "Location": "Lagos", "Weather": "Sunny",
                "Day of Week": "Saturday", "Ticket Price": 40.0, "Number of Speakers": 8,
                "Duration": 4.0, "Topic": "Music", "Sponsor": "No",
                "Marketing Budget": 9500.0, "Social Media Promotion": True,
            },
            {
                "Event Type": "Birthday", "Location": "Birnin-Kebbi", "Weather": "Rainy",
                "Day of Week": "Monday", "Ticket Price": 190.0, "Number of Speakers": 1,
                "Duration": 1.0, "Topic": "Politics", "Sponsor": "No",
                "Marketing Budget": 1000.0, "Social Media Promotion": False,
            },
        ])
        preds = ml_service.predict_attendance(candidates, log_predictions=False)
        self.assertGreater(preds[0]["predicted_attendance"] - preds[2]["predicted_attendance"], 1500.0)
        self.assertGreater(preds[0]["predicted_attendance"] - preds[1]["predicted_attendance"], 150.0)

        # Verify LinearRegression vs RandomForest selection on isolated sample in tmp dir
        tmp_models_dir = os.path.join(self._tmp_dir.name, "models")
        best_meta = train_and_select_best_model(max_rows=5000, models_dir=tmp_models_dir)
        self.assertIn("linear", best_meta["comparison"])
        self.assertIn("random_forest", best_meta["comparison"])
        self.assertTrue(os.path.exists(best_meta["pipeline_file"]))
        self.assertTrue(best_meta["beat_baseline"])
        self.assertEqual(parse_duration("unknown"), 1.0)

    # ==================== BUILD SPEC: ORGANIZER ISOLATION & AUDIT LOG ====================
    def test_organizer_isolation_empty_dashboard_activity_and_403_enforcement(self):
        """
        Spec Acceptance Criteria #1-#5, #7:
        - New organizer sees 0 KPIs, empty dashboard/events/activity, and dataset benchmark only.
        - Prediction adds PREDICTION_RUN; creation adds EVENT_CREATED.
        - Organizer A gets 403 on Organizer B's events, bookings, predictions, check-in, and audit history.
        - Turnout rate = checked-in paid bookings / paid bookings * 100.
        """
        import json as _json

        # Insert a dataset benchmark row with whitespace to test Task A & Task F
        with database.db_session() as (_c, cur):
            cur.execute(
                """
                INSERT INTO events (
                    organizer_id, source, title, event_type, location, weather, day_of_week,
                    ticket_price, number_of_speakers, duration_hours, topic, sponsor,
                    marketing_budget, social_media_promotion, previous_attendance, capacity,
                    registrations, attendance, revenue, event_date
                ) VALUES (NULL, 'dataset', 'Dataset Conference Benchmark', ' conference ', 'Kano', 'Sunny', 'Saturday',
                          900.0, 4, 3.0, 'Technology', 'Yes', 5000.0, 1, 2400, 3000, 999, 50, 9999.0, '2026-12-20 10:00')
                """
            )
            dataset_ev_id = cur.lastrowid

        org_b_email = f"orgb_{os.urandom(4).hex()}@example.com"
        org_b_client = app.test_client()
        reg = org_b_client.post("/api/auth/register", json={
            "name": "Organizer Beta",
            "email": org_b_email,
            "password": "Password123!",
            "role": "organizer",
        })
        self.assertEqual(reg.status_code, 201)

        # AC #1 & #5: Empty KPIs, empty events/predictions, empty activity, dataset excluded
        ov = org_b_client.get("/api/analytics/overview").get_json()
        self.assertEqual(ov["total_events"], 0)
        self.assertEqual(ov["total_registrations"], 0)
        self.assertEqual(ov["total_bookings"], 0)
        self.assertEqual(ov["total_revenue"], 0.0)
        self.assertEqual(ov["total_attendance"], 0)
        self.assertEqual(ov["attendance_conversion_rate"], 0.0)

        dist = org_b_client.get("/api/analytics/distribution").get_json()
        self.assertEqual(dist["by_event_performance"], [])
        self.assertTrue(any(row["event_type"].lower() == "conference" and row["avg_attendance"] == 2400 for row in dist["dataset_benchmark"]))

        act_initial = org_b_client.get("/api/analytics/activity").get_json()
        self.assertEqual(act_initial["activity"], [])
        self.assertEqual(org_b_client.get("/api/events").get_json()["count"], 0)

        # AC #3: Prediction logs PREDICTION_RUN with inputs, predicted value, and model version
        pred_resp = org_b_client.post("/api/ml/predict", json={
            "event_type": "Workshop",
            "location": "Lagos",
            "ticket_price": 250.0,
            "capacity": 100,
            "marketing_budget": 4000.0,
        })
        self.assertEqual(pred_resp.status_code, 200)

        # AC #2: Create event logs EVENT_CREATED with timestamp
        ev_resp = org_b_client.post("/api/events", json={
            "title": "Beta Private Workshop",
            "event_type": "Workshop",
            "location": "Lagos",
            "ticket_price": 400.0,
            "capacity": 50,
            "marketing_budget": 2000.0,
            "social_media_promotion": 1,
        })
        self.assertEqual(ev_resp.status_code, 201)
        ev_b = ev_resp.get_json()["event"]
        ev_b_id = ev_b["event_id"]

        act_rows = org_b_client.get("/api/analytics/activity").get_json()["activity"]
        actions = [a["action"] for a in act_rows]
        self.assertIn("EVENT_CREATED", actions)
        self.assertIn("PREDICTION_RUN", actions)
        pred_entry = next(a for a in act_rows if a["action"] == "PREDICTION_RUN")
        pred_details = _json.loads(pred_entry["details"])
        self.assertIn("inputs", pred_details)
        self.assertIn("predicted", pred_details)
        self.assertIn("model", pred_details)
        ev_entry = next(a for a in act_rows if a["action"] == "EVENT_CREATED")
        self.assertTrue(ev_entry["created_at"])

        b_preds = org_b_client.get("/api/analytics/predictions?limit=5").get_json()
        self.assertEqual(len(b_preds), 1)
        pred_b_id = b_preds[0]["prediction_id"]

        # Book two separate paid tickets on Organizer B's event as Demo Attendee
        user_client = app.test_client()
        user_client.post("/api/auth/login", json={"email": "attendee@eventms.com", "password": "User@123"})
        tokens = []
        for idx in range(2):
            bk = user_client.post("/api/bookings", json={"event_id": ev_b_id, "quantity": 1}).get_json()["booking"]
            order_id = bk["razorpay_order"]["order_id"]
            pay_id = f"pay_iso_{idx}"
            sig = compute_razorpay_signature(order_id, pay_id)
            paid = user_client.post("/api/payments/verify", json={
                "booking_id": bk["booking_id"],
                "gateway_order_id": order_id,
                "gateway_payment_id": pay_id,
                "gateway_signature": sig,
            }).get_json()
            tokens.append(paid["tickets"][0]["qr_token"])

        # Ensure user audit log recorded BOOKING_CREATED & PAYMENT_SUCCESS without leaking secrets
        user_act = user_client.get("/api/analytics/activity").get_json()["activity"]
        self.assertIn("BOOKING_CREATED", [a["action"] for a in user_act])
        self.assertIn("PAYMENT_SUCCESS", [a["action"] for a in user_act])
        self.assertNotIn(sig, str(user_act))

        # AC #4: Organizer A cannot read/edit/check-in/audit Organizer B's data (403)
        self._login_as("organizer@eventms.com", "Admin@123")
        self.assertEqual(self.client.get(f"/api/events/{ev_b_id}").status_code, 403)
        self.assertEqual(self.client.put(f"/api/events/{ev_b_id}", json={"title": "Hijacked"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/events/{ev_b_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/api/events/{ev_b_id}/bookings").status_code, 403)
        self.assertEqual(self.client.get(f"/api/events/{ev_b_id}/audit").status_code, 403)
        self.assertEqual(self.client.get(f"/api/analytics/activity?event_id={ev_b_id}").status_code, 403)
        self.assertEqual(self.client.post(f"/api/predictions/{pred_b_id}/correct", json={"corrected_value": 10}).status_code, 403)
        self.assertEqual(self.client.post("/api/checkin/verify", json={"qr_token": tokens[0]}).status_code, 403)

        # AC #7: Organizer B checks in 1 of 2 paid bookings -> turnout rate = 50.0%, revenue = 800.0
        chk = org_b_client.post("/api/checkin/verify", json={"qr_token": tokens[0]})
        self.assertEqual(chk.status_code, 200)
        ov_after = org_b_client.get("/api/analytics/overview").get_json()
        self.assertEqual(ov_after["total_events"], 1)
        self.assertEqual(ov_after["total_bookings"], 2)
        self.assertEqual(ov_after["total_revenue"], 800.0)
        self.assertEqual(ov_after["total_attendance"], 1)
        self.assertEqual(ov_after["attendance_conversion_rate"], 50.0)
        self.assertEqual(org_b_client.get(f"/api/events/{ev_b_id}/bookings").get_json()["count"], 2)
        self.assertGreaterEqual(len(org_b_client.get(f"/api/events/{ev_b_id}/audit").get_json()["audit"]), 2)

        # Multi-ticket booking checks in ALL seats of the booking together (2 seats -> 2 members, 8 seats -> 8 members)
        multi_bk = user_client.post("/api/bookings", json={"event_id": ev_b_id, "quantity": 2}).get_json()["booking"]
        m_order = multi_bk["razorpay_order"]["order_id"]
        m_sig = compute_razorpay_signature(m_order, "pay_iso_multi")
        m_paid = user_client.post("/api/payments/verify", json={
            "booking_id": multi_bk["booking_id"],
            "gateway_order_id": m_order,
            "gateway_payment_id": "pay_iso_multi",
            "gateway_signature": m_sig,
        }).get_json()
        self.assertEqual(len(m_paid["tickets"]), 2)

        chk_multi = org_b_client.post("/api/checkin/verify", json={"qr_token": m_paid["tickets"][0]["ticket_code"]})
        self.assertEqual(chk_multi.status_code, 200)
        self.assertEqual(chk_multi.get_json()["ticket"]["quantity"], 2)
        ov_mid = org_b_client.get("/api/analytics/overview").get_json()
        self.assertEqual(ov_mid["total_registrations"], 4)
        self.assertEqual(ov_mid["total_revenue"], 1600.0)
        self.assertEqual(ov_mid["total_attendance"], 3)
        self.assertEqual(ov_mid["attendance_conversion_rate"], 75.0)
        self.assertEqual(org_b_client.get("/api/analytics/distribution").get_json()["by_event_performance"][0]["actual_attendance"], 3)

        # Duplicate check-in on 2nd pass of same already-checked-in booking is rejected cleanly
        dup_chk = org_b_client.post("/api/checkin/verify", json={"qr_token": m_paid["tickets"][1]["qr_token"]})
        self.assertEqual(dup_chk.status_code, 400)
        self.assertEqual(dup_chk.get_json()["error_code"], "ALREADY_CHECKED_IN")

        # 8-seat booking -> 1 scan checks in 8 members
        eight_bk = user_client.post("/api/bookings", json={"event_id": ev_b_id, "quantity": 8}).get_json()["booking"]
        e_order = eight_bk["razorpay_order"]["order_id"]
        e_sig = compute_razorpay_signature(e_order, "pay_iso_eight")
        eight_paid = user_client.post("/api/payments/verify", json={
            "booking_id": eight_bk["booking_id"],
            "gateway_order_id": e_order,
            "gateway_payment_id": "pay_iso_eight",
            "gateway_signature": e_sig,
        }).get_json()
        self.assertEqual(eight_paid["ticket_code"], eight_bk["ticket_code"])
        chk_8 = org_b_client.post("/api/checkin/verify", json={"qr_token": eight_paid["ticket_code"]})
        self.assertEqual(chk_8.status_code, 200)
        self.assertEqual(chk_8.get_json()["ticket"]["quantity"], 8)
        ov_final = org_b_client.get("/api/analytics/overview").get_json()
        dist_final = org_b_client.get("/api/analytics/distribution").get_json()
        self.assertEqual(ov_final["total_registrations"], 12)
        self.assertEqual(ov_final["total_attendance"], 11)
        self.assertEqual(dist_final["by_event_performance"][0]["actual_attendance"], 11)

        with database.db_session() as (_c, cur):
            cur.execute("DELETE FROM events WHERE event_id = ?", (dataset_ev_id,))

    def test_audit_logs_append_only_triggers_and_safe_migration_rerun(self):
        """AC #6 & Constraint: audit_logs blocks UPDATE/DELETE and migration script is idempotent."""
        import sqlite3
        from backend.services.audit_service import log_action

        row_id = log_action("LOGIN", entity_type="user", entity_id=1, details={"email": "organizer@eventms.com"}, user_id=1, role="organizer")
        self.assertIsNotNone(row_id)

        with database.db_session() as (_c, cur):
            with self.assertRaises(sqlite3.DatabaseError) as upd_ctx:
                cur.execute("UPDATE audit_logs SET action = 'TAMPERED' WHERE id = ?", (row_id,))
            self.assertIn("audit_logs is append-only", str(upd_ctx.exception))

            with self.assertRaises(sqlite3.DatabaseError) as del_ctx:
                cur.execute("DELETE FROM audit_logs WHERE id = ?", (row_id,))
            self.assertIn("audit_logs is append-only", str(del_ctx.exception))

        # Test migration script idempotency + backup on an isolated copy
        mig_db = os.path.join(self._tmp_dir.name, "migrate_check.db")
        orig = database.DB_PATH
        database.DB_PATH = mig_db
        try:
            database.init_db()
            seed_default_users()
            with database.db_session() as (_c, cur):
                cur.execute(
                    """
                    INSERT INTO events (organizer_id, title, event_type, location, weather, day_of_week,
                                        ticket_price, number_of_speakers, duration_hours, topic, sponsor,
                                        marketing_budget, social_media_promotion, previous_attendance, capacity, event_date)
                    VALUES (1, 'Seeded DS Row', 'Workshop', 'Lagos', 'Sunny', 'Saturday', 200.0, 2, 2.0, 'Tech', 'Yes', 1000.0, 1, 1500, 1000, '2026-12-01'),
                           (1, 'Custom Org Event', 'Conference', 'Abuja', 'Cloudy', 'Friday', 500.0, 3, 3.0, 'Tech', 'Yes', 2000.0, 1, 0, 200, '2026-12-02')
                    """
                )
                cur.execute(
                    "INSERT INTO bookings (user_id, event_id, quantity, total_amount, status, checked_in) VALUES (2, 2, 1, 500.0, 'confirmed', 0)"
                )
        finally:
            database.DB_PATH = orig

        first_res = migrate_database(mig_db, create_backup=True, seeded_cutoff_id=1)
        self.assertTrue(first_res["backup_path"] and os.path.exists(first_res["backup_path"]))
        self.assertEqual(first_res["payments_backfilled"], 1)

        second_res = migrate_database(mig_db, create_backup=False, seeded_cutoff_id=1)
        self.assertEqual(second_res["legacy_bookings_upgraded"], 0)
        self.assertEqual(second_res["payments_backfilled"], 0)

        conn = sqlite3.connect(mig_db)
        conn.row_factory = sqlite3.Row
        evs = conn.execute("SELECT event_id, organizer_id, source FROM events ORDER BY event_id").fetchall()
        pays = conn.execute("SELECT amount, status FROM payments").fetchall()
        conn.close()
        self.assertEqual((evs[0]["source"], evs[0]["organizer_id"]), ("dataset", None))
        self.assertEqual((evs[1]["source"], evs[1]["organizer_id"]), ("organizer", 1))
        self.assertEqual(len(pays), 1)
        self.assertEqual((pays[0]["amount"], pays[0]["status"]), (500.0, "paid"))

    def test_switch_role_preserves_registered_user_name_and_isolation(self):
        """Switching role keeps the user's own account name and isolated organizer scope."""
        c = app.test_client()
        self.assertEqual(c.post("/api/auth/switch-role", json={"role": "organizer"}).status_code, 401)

        email = f"priya_{os.urandom(4).hex()}@example.com"
        reg = c.post("/api/auth/register", json={
            "name": "Priya Nair",
            "email": email,
            "password": "Password123!",
            "role": "user",
        })
        self.assertEqual(reg.status_code, 201)
        self.assertEqual(c.get("/api/analytics/overview").status_code, 403)

        sw_org = c.post("/api/auth/switch-role", json={"role": "organizer"})
        self.assertEqual(sw_org.status_code, 200)
        org_user = sw_org.get_json()["user"]
        self.assertEqual(org_user["name"], "Priya Nair")
        self.assertEqual(org_user["role"], "organizer")
        self.assertEqual(c.get("/api/analytics/overview").get_json()["total_events"], 0)

        sw_back = c.post("/api/auth/switch-role", json={"role": "user"})
        self.assertEqual(sw_back.status_code, 200)
        back_user = sw_back.get_json()["user"]
        self.assertEqual(back_user["name"], "Priya Nair")
        self.assertEqual(back_user["role"], "user")

    def test_username_and_password_only_registration_and_login(self):
        """Users can register and sign in using only username and password without email."""
        c = app.test_client()
        uname = f"abhi_{os.urandom(4).hex()}"

        reg = c.post("/api/auth/register", json={
            "username": uname,
            "password": "Secret123",
            "role": "user",
        })
        self.assertEqual(reg.status_code, 201)
        u_obj = reg.get_json()["user"]
        self.assertEqual(u_obj["name"], uname)
        self.assertEqual(u_obj["username"], uname)

        dup = app.test_client().post("/api/auth/register", json={
            "username": uname,
            "password": "AnotherPassword",
        })
        self.assertEqual(dup.status_code, 400)

        c.post("/api/auth/logout")
        bad_login = c.post("/api/auth/login", json={
            "username": uname,
            "password": "WrongPassword",
        })
        self.assertEqual(bad_login.status_code, 401)

        ok_login = c.post("/api/auth/login", json={
            "username": uname,
            "password": "Secret123",
        })
        self.assertEqual(ok_login.status_code, 200)
        self.assertEqual(ok_login.get_json()["user"]["username"], uname)

    def test_postgres_sql_translation_and_health_endpoint(self):
        """Health check returns OK and Postgres SQL translator handles placeholders, RETURNING, and OR IGNORE."""
        from backend.database import _translate_sql_for_postgres

        health = app.test_client().get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json()["status"], "ok")

        pg_insert, pk = _translate_sql_for_postgres(
            "INSERT INTO users (name, email, password_hash, role) VALUES (?, ?, ?, ?)"
        )
        self.assertEqual(pk, "user_id")
        self.assertIn("%s", pg_insert)
        self.assertTrue(pg_insert.endswith("RETURNING user_id"))

        pg_literal, _ = _translate_sql_for_postgres(
            "SELECT * FROM events WHERE title = 'Why?' AND location = ?"
        )
        self.assertIn("'Why?'", pg_literal)
        self.assertIn("location = %s", pg_literal)

        pg_ignore, pk_ignore = _translate_sql_for_postgres(
            "INSERT OR IGNORE INTO attendance (ticket_id, event_id, checked_in_at, checkin_by) VALUES (?, ?, ?, ?)"
        )
        self.assertIsNone(pk_ignore)
        self.assertIn("ON CONFLICT DO NOTHING", pg_ignore)

    def test_model_path_resolution_handles_windows_paths_on_linux(self):
        """Windows-recorded metadata paths resolve cleanly against MODELS_DIR for Render Linux."""
        resolved = ml_service._resolve_model_path(
            r"C:\Users\abhi8\OneDrive\Desktop\Event management system\backend\data\models\pipeline_v1.0-linear.joblib"
        )
        self.assertIsNotNone(resolved)
        self.assertTrue(os.path.exists(resolved))
        self.assertTrue(ml_service.is_model_available)

    def test_dataset_ticket_prices_normalized_to_199_299_399(self):
        """Seeded and migrated catalog ticket prices normalize cleanly to 199, 299, or 399."""
        from backend.services.event_service import (
            normalize_dataset_ticket_price,
            normalize_existing_dataset_ticket_prices,
        )

        self.assertEqual(normalize_dataset_ticket_price(37.50), 199.0)
        self.assertEqual(normalize_dataset_ticket_price(76.54), 299.0)
        self.assertEqual(normalize_dataset_ticket_price(164.25), 399.0)

        with database.db_session() as (_conn, cur):
            cur.execute(
                """
                INSERT INTO events (
                    organizer_id, source, title, event_type, location, weather, day_of_week,
                    ticket_price, number_of_speakers, duration_hours, topic, sponsor,
                    marketing_budget, social_media_promotion, previous_attendance, predicted_attendance,
                    capacity, registrations, attendance, cancellations, revenue, event_date
                ) VALUES (NULL, 'dataset', 'Legacy Decimal Event', 'Workshop', 'Lagos', 'Sunny', 'Friday',
                          76.54, 2, 2.0, 'Music', 'Yes', 1000.0, 1, 500, 500.0, 1000, 0, 0, 0, 0.0, '2026-12-31 20:00')
                """
            )
            legacy_id = cur.lastrowid

        updated_cnt = normalize_existing_dataset_ticket_prices()
        self.assertGreaterEqual(updated_cnt, 1)
        with database.db_session() as (_conn, cur):
            row = cur.execute("SELECT ticket_price FROM events WHERE event_id = ?", (legacy_id,)).fetchone()
        self.assertEqual(float(row["ticket_price"]), 299.0)


if __name__ == "__main__":
    unittest.main()
