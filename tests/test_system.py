import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
os.environ.setdefault("GATHERLY_USE_SQLITE", "1")

import pandas as pd
import backend.database as database
from backend.app import app
from backend.ml.pipeline import ml_service
from backend.ml.preprocessor import SchemaValidationError, parse_duration, validate_schema
from backend.services.auth_service import seed_default_users
from backend.services.event_service import create_event
from backend.services.payment_service import compute_razorpay_signature


class EventManagementSystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig_db_path = database.DB_PATH
        cls._tmp_dir = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(cls._tmp_dir.name, "test_system_isolated.db")
        database.init_db()
        seed_default_users()
        for price, ev_type in [(100.0, "Conference"), (220.0, "Conference"), (450.0, "Workshop")]:
            create_event({
                "title": f"{ev_type} {int(price)}",
                "event_type": ev_type,
                "location": "Lagos",
                "weather": "Sunny",
                "day_of_week": "Saturday",
                "ticket_price": price,
                "number_of_speakers": 4,
                "duration_hours": 3.0,
                "topic": "Technology",
                "sponsor": "Yes",
                "marketing_budget": 3000.0,
                "social_media_promotion": 1,
                "capacity": 500,
            }, organizer_id=1)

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

    # AC-1: User Registration & Session Authentication
    def test_ac1_user_registration_and_login(self):
        test_email = f"test_{os.urandom(4).hex()}@example.com"
        reg_resp = self.client.post("/api/auth/register", json={
            "name": "Alex Mercer",
            "email": test_email,
            "password": "Password123!",
            "role": "user"
        })
        self.assertEqual(reg_resp.status_code, 201)
        data = reg_resp.get_json()
        self.assertTrue(data["success"])
        self.assertEqual(data["user"]["email"], test_email)

        me_resp = self.client.get("/api/auth/me")
        self.assertTrue(me_resp.get_json()["authenticated"])

        self.client.post("/api/auth/logout")
        self.assertFalse(self.client.get("/api/auth/me").get_json()["authenticated"])

        login_resp = self.client.post("/api/auth/login", json={
            "email": test_email,
            "password": "Password123!"
        })
        self.assertEqual(login_resp.status_code, 200)

        fail_resp = self.client.post("/api/auth/login", json={
            "email": test_email,
            "password": "WrongPassword"
        })
        self.assertEqual(fail_resp.status_code, 401)

    # AC-2: Schema validation and column checks
    def test_ac2_schema_validation(self):
        valid_cols = [
            "Event Type", "Location", "Weather", "Day of Week", "Ticket Price",
            "Number of Speakers", "Duration", "Topic", "Sponsor",
            "Marketing Budget", "Social Media Promotion", "Previous Attendance"
        ]
        df_valid = pd.DataFrame(columns=valid_cols)
        report = validate_schema(df_valid)
        self.assertEqual(report["columns"], 12)

        df_invalid = pd.DataFrame(columns=["Event Type", "Location", "Weather"])
        with self.assertRaises(SchemaValidationError) as ctx:
            validate_schema(df_invalid)
        self.assertIn("Ticket Price", ctx.exception.missing_columns)
        self.assertIn("Previous Attendance", ctx.exception.missing_columns)

    def test_duration_parsing(self):
        self.assertEqual(parse_duration("1 hour"), 1.0)
        self.assertEqual(parse_duration("4 hours"), 4.0)
        self.assertEqual(parse_duration("3.5 hours"), 3.5)
        self.assertEqual(parse_duration(2), 2.0)

    # AC-3: Ranked matches with counts and location breakdown
    def test_ac3_top_k_recommendations(self):
        resp = self.client.post("/api/ml/recommend", json={
            "event_type": "Conference",
            "location": "Lagos",
            "max_ticket_price": 250.0,
            "top_k": 10
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "success")
        self.assertGreaterEqual(data["total_matching"], 1)
        self.assertIn("Lagos", data["location_counts"])
        first = data["recommendations"][0]
        self.assertIn("recommendation_score", first)
        self.assertIn("predicted_attendance", first)
        self.assertIn("justification", first)

    # AC-4: Numeric validation error
    def test_ac4_numeric_validation_error(self):
        resp = self.client.post("/api/ml/recommend", json={
            "min_ticket_price": "invalid_not_a_number",
            "top_k": 10
        })
        self.assertEqual(resp.status_code, 400)
        data = resp.get_json()
        self.assertEqual(data["status"], "validation_error")
        self.assertEqual(data["field"], "min_ticket_price")

    # AC-5: Level-0 fallback when pipeline/model unavailable
    def test_ac5_level_0_fallback(self):
        orig_pipeline = ml_service.pipeline
        orig_model = ml_service.model
        ml_service.pipeline = None
        ml_service.model = None
        try:
            resp = self.client.post("/api/ml/recommend", json={"top_k": 5})
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertTrue(data["is_fallback"])
            self.assertIn("Fallback", data.get("fallback_label", ""))
        finally:
            ml_service.pipeline = orig_pipeline
            ml_service.model = orig_model

    def test_hard_constraint_empty(self):
        resp = self.client.post("/api/ml/recommend", json={
            "min_ticket_price": 999999.0,
            "top_k": 5
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "no_match")
        self.assertEqual(data["total_matching"], 0)

    # Step 5 & Step 6: Booking -> Razorpay Test Order & Signature Verify -> Ticket/QR -> Organizer Check-In
    def test_ticket_booking_payment_and_qr_checkin(self):
        self._login_as("attendee@eventms.com", "User@123")

        # 1. Book creates pending_payment + Razorpay test order
        booking_resp = self.client.post("/api/bookings", json={"event_id": 1, "quantity": 1})
        self.assertEqual(booking_resp.status_code, 201)
        booking = booking_resp.get_json()["booking"]
        self.assertEqual(booking["status"], "pending_payment")
        order_id = booking["razorpay_order"]["order_id"]

        # 2. Verify Razorpay HMAC signature to mark booking paid & issue ticket + QR
        payment_id = "pay_test_ac_verified_1"
        sig = compute_razorpay_signature(order_id, payment_id)
        pay_resp = self.client.post("/api/payments/verify", json={
            "booking_id": booking["booking_id"],
            "gateway_order_id": order_id,
            "gateway_payment_id": payment_id,
            "gateway_signature": sig,
        })
        self.assertEqual(pay_resp.status_code, 200)
        pay_data = pay_resp.get_json()
        self.assertEqual(pay_data["status"], "paid")
        qr_token = pay_data["tickets"][0]["qr_token"]

        # 3. Organizer scans QR pass -> GRANTED first time, REJECTED second time
        self._login_as("organizer@eventms.com", "Admin@123")
        checkin_resp = self.client.post("/api/checkin/verify", json={
            "qr_token": qr_token,
            "scanner_name": "Gate A Scanner"
        })
        self.assertEqual(checkin_resp.status_code, 200)
        self.assertTrue(checkin_resp.get_json()["success"])

        dup_resp = self.client.post("/api/checkin/verify", json={"qr_token": qr_token})
        self.assertEqual(dup_resp.status_code, 400)
        self.assertEqual(dup_resp.get_json()["error_code"], "ALREADY_CHECKED_IN")

    # Step 3 & FR-2.9: Organizer logs in, checks predictions, records corrected actual turnout
    def test_record_corrected_prediction(self):
        self.client.post("/api/ml/recommend", json={"top_k": 1})
        self._login_as("organizer@eventms.com", "Admin@123")

        preds = self.client.get("/api/analytics/predictions?limit=1").get_json()
        self.assertTrue(preds, "Expected logged prediction records to be returned")
        pred_id = preds[0]["prediction_id"]
        corr_resp = self.client.post(f"/api/predictions/{pred_id}/correct", json={
            "corrected_value": 2750.0
        })
        self.assertEqual(corr_resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
