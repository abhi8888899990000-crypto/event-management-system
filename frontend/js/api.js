// REST API Client for Gatherly Event Management System
const API = {
  baseUrl: window.location.origin,

  async request(endpoint, options = {}) {
    const url = `${this.baseUrl}${endpoint}`;
    const headers = {
      'Content-Type': 'application/json',
      ...options.headers
    };

    try {
      const resp = await fetch(url, {
        credentials: 'same-origin',
        ...options,
        headers
      });
      const text = await resp.text();
      let data = {};
      try {
        data = text ? JSON.parse(text) : {};
      } catch (_parseErr) {
        data = { error: `Unexpected server response (${resp.status})`, message: `Unexpected server response (${resp.status})` };
      }
      return { ok: resp.ok, status: resp.status, data, error: data.error || data.message || null };
    } catch (err) {
      console.error(`API request failed to ${endpoint}:`, err);
      const msg = err.message || 'Network connection error';
      return { ok: false, status: 0, data: { error: msg, message: msg }, error: msg };
    }
  },

  // Auth
  register(name, email, password, role) {
    return this.request('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({ name, email, password, role })
    });
  },

  login(email, password) {
    return this.request('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password })
    });
  },

  logout() {
    return this.request('/api/auth/logout', { method: 'POST' });
  },

  switchRole(role) {
    return this.request('/api/auth/switch-role', {
      method: 'POST',
      body: JSON.stringify({ role })
    });
  },

  getMe() {
    return this.request('/api/auth/me');
  },

  // Events
  getEvents(params = {}) {
    const q = new URLSearchParams(params).toString();
    return this.request(`/api/events?${q}`);
  },

  getEvent(id) {
    return this.request(`/api/events/${id}`);
  },

  createEvent(eventData) {
    return this.request('/api/events', {
      method: 'POST',
      body: JSON.stringify(eventData)
    });
  },

  updateEvent(id, eventData) {
    return this.request(`/api/events/${id}`, {
      method: 'PUT',
      body: JSON.stringify(eventData)
    });
  },

  deleteEvent(id) {
    return this.request(`/api/events/${id}`, {
      method: 'DELETE'
    });
  },

  // Bookings, Razorpay Test Mode & QR
  bookTickets(userId, eventId, quantity = 1) {
    return this.request('/api/bookings', {
      method: 'POST',
      body: JSON.stringify({ user_id: userId, event_id: eventId, quantity })
    });
  },

  createPaymentOrder(bookingId) {
    return this.request('/api/payments/create-order', {
      method: 'POST',
      body: JSON.stringify({ booking_id: bookingId })
    });
  },

  verifyPayment(payload) {
    return this.request('/api/payments/verify', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  testCheckout(bookingId, gatewayOrderId, simulateSuccess = true) {
    return this.request('/api/payments/test-checkout', {
      method: 'POST',
      body: JSON.stringify({
        booking_id: bookingId,
        gateway_order_id: gatewayOrderId,
        simulate_success: simulateSuccess
      })
    });
  },

  getUserBookings(userId) {
    const q = userId ? `?user_id=${userId}` : '';
    return this.request(`/api/bookings/my${q}`);
  },

  verifyCheckin(qrToken, scannerName) {
    return this.request('/api/checkin/verify', {
      method: 'POST',
      body: JSON.stringify({ qr_token: qrToken, scanner_name: scannerName })
    });
  },

  // ML Prediction & Preference Ranking
  getRecommendations(prefs) {
    return this.request('/api/ml/recommend', {
      method: 'POST',
      body: JSON.stringify(prefs)
    });
  },

  predictAttendance(eventData) {
    return this.request('/api/ml/predict', {
      method: 'POST',
      body: JSON.stringify(eventData)
    });
  },

  getModelInfo() {
    return this.request('/api/ml/models');
  },

  // Analytics & Audits
  getAnalyticsOverview() {
    return this.request('/api/analytics/overview');
  },

  getAnalyticsDistribution() {
    return this.request('/api/analytics/distribution');
  },

  getRecentPredictions(limit = 20) {
    return this.request(`/api/analytics/predictions?limit=${limit}`);
  },

  getActivity(eventId = null, limit = 50) {
    const q = new URLSearchParams({ limit });
    if (eventId) q.set('event_id', eventId);
    return this.request(`/api/analytics/activity?${q.toString()}`);
  },

  getEventAudit(eventId) {
    return this.request(`/api/events/${eventId}/audit`);
  },

  correctPrediction(predictionId, correctedValue) {
    return this.request(`/api/predictions/${predictionId}/correct`, {
      method: 'POST',
      body: JSON.stringify({ corrected_value: correctedValue })
    });
  }
};
