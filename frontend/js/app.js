// Simplified Frontend Logic for Gatherly

const State = {
  currentUser: {
    user_id: null,
    name: "Guest User",
    email: null,
    role: "user",
    authenticated: false
  },
  activeTab: "discover",
  allEvents: [],
  recommendedEvents: [],
  modelInfo: null,
  activeBookingEvent: null,
  activeBookingOrder: null,
  searchDebounceTimer: null
};

// ==================== HELPERS ====================
function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatINR(value) {
  const num = Number(value || 0);
  return `₹${num.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function getErrMsg(res, fallback) {
  return res?.data?.error || res?.data?.message || res?.error || fallback;
}

function showToast(message, type = "info") {
  const container = document.getElementById("toastContainer");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  const icon = type === "success" ? "✓" : type === "error" ? "!" : "i";
  toast.innerHTML = `<strong>${icon}</strong><span>${escapeHtml(message)}</span>`;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    setTimeout(() => toast.remove(), 250);
  }, 3800);
}

async function copyTicketCode(code) {
  try {
    await navigator.clipboard.writeText(code);
    showToast(`Copied ticket code: ${code}`, "success");
  } catch (_err) {
    showToast(`Ticket code: ${code}`, "info");
  }
}

function renderHeroStars() {
  const canvas = document.getElementById("heroStarsCanvas");
  if (!canvas) return;
  const shell = document.getElementById("mainAppShell");
  if (shell && shell.style.display === "none") return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = canvas.clientWidth || 760;
  const h = canvas.clientHeight || 120;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  for (let i = 0; i < 420; i++) {
    const y = Math.pow(Math.random(), 1.6) * h;
    ctx.globalAlpha = 0.15 + Math.random() * 0.75;
    ctx.fillStyle = "#ffffff";
    const size = Math.random() * 1.6 + 0.4;
    ctx.fillRect(Math.random() * w, y, size, size);
  }
  ctx.globalAlpha = 1;
}

// ==================== INITIALIZATION & PAGE ROUTING ====================
const VALID_APP_TABS = new Set(["discover", "tickets", "analytics", "activity", "scanner"]);
const LAST_TAB_STORAGE_KEY = "gatherly_last_tab";

function getDefaultTabForRole(role) {
  return (role === "organizer" || role === "admin") ? "analytics" : "discover";
}

function isTabAllowedForRole(tabName, role) {
  if (!VALID_APP_TABS.has(tabName)) return false;
  const isOrganizer = role === "organizer" || role === "admin";
  if (tabName === "tickets") return !isOrganizer;
  if (tabName === "analytics" || tabName === "activity" || tabName === "scanner") return isOrganizer;
  return true;
}

function resolveTargetTab(requestedTab, role) {
  if (isTabAllowedForRole(requestedTab, role)) return requestedTab;
  return getDefaultTabForRole(role);
}

function saveActiveTab(tabName) {
  if (!VALID_APP_TABS.has(tabName)) return;
  try {
    sessionStorage.setItem(LAST_TAB_STORAGE_KEY, tabName);
  } catch (_err) {
    // Ignore storage errors in restricted browsing modes
  }
}

function getSavedTab() {
  try {
    const saved = sessionStorage.getItem(LAST_TAB_STORAGE_KEY);
    return VALID_APP_TABS.has(saved) ? saved : null;
  } catch (_err) {
    return null;
  }
}

function parseHashRoute() {
  return (window.location.hash || "").replace(/^#/, "").trim().toLowerCase();
}

function setHashRoute(routeName, { replace = false } = {}) {
  if (!routeName) return;
  const targetHash = `#${routeName}`;
  if (window.location.hash === targetHash) return;
  if (replace && window.history && typeof window.history.replaceState === "function") {
    window.history.replaceState(null, "", targetHash);
  } else {
    window.location.hash = targetHash;
  }
}

function enterHomePage(targetTab = null, { updateHash = true, replaceHash = false } = {}) {
  if (!State.currentUser.authenticated) {
    showToast("Please sign in or create an account to enter.", "info");
    openAuthModal();
    return;
  }
  closeAuthModal();
  if (typeof window.stopGatherlySparkles === "function") {
    window.stopGatherlySparkles();
  }
  document.body.classList.remove("landing-active");
  const landing = document.getElementById("landingView");
  const shell = document.getElementById("mainAppShell");
  if (landing) landing.style.display = "none";
  if (shell) shell.style.display = "block";
  updateUserBadge();

  const resolvedTab = resolveTargetTab(
    targetTab || State.activeTab || getSavedTab(),
    State.currentUser.role
  );
  const hashChangedOnFallback = Boolean(targetTab && resolvedTab !== targetTab);
  switchTab(resolvedTab, {
    updateHash,
    replaceHash: replaceHash || hashChangedOnFallback
  });
  window.scrollTo({ top: 0 });
}

function showLandingView({ updateHash = true, replaceHash = false } = {}) {
  document.body.classList.add("landing-active");
  const landing = document.getElementById("landingView");
  const shell = document.getElementById("mainAppShell");
  if (shell) shell.style.display = "none";
  if (landing) landing.style.display = "flex";
  updateUserBadge();
  if (updateHash) {
    setHashRoute("home", { replace: replaceHash });
  }
  if (typeof window.initGatherlySparkles === "function") {
    window.initGatherlySparkles();
  }
  window.scrollTo({ top: 0 });
}

function goToHomePage() {
  saveActiveTab(State.activeTab);
  showLandingView({ updateHash: true });
}
window.goToHomePage = goToHomePage;

function handleLandingAccountClick() {
  updateUserBadge();
  openAuthModal();
}

function setupHashNavigation() {
  window.addEventListener("hashchange", () => {
    const route = parseHashRoute();
    const isOnLanding = document.body.classList.contains("landing-active");
    if (!route || route === "home") {
      if (!isOnLanding) {
        showLandingView({ updateHash: false });
      }
      return;
    }
    if (VALID_APP_TABS.has(route)) {
      if (!State.currentUser.authenticated) {
        showLandingView({ updateHash: true, replaceHash: true });
        showToast("Please sign in to view that page.", "info");
        openAuthModal();
        return;
      }
      if (isOnLanding) {
        enterHomePage(route, { updateHash: false });
      } else if (State.activeTab !== route) {
        switchTab(resolveTargetTab(route, State.currentUser.role), { updateHash: false });
      }
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  setupNavigation();
  setupEventListeners();
  setupModalShortcuts();
  setupHashNavigation();
  await syncAuthSession();

  const initialRoute = parseHashRoute();
  if (State.currentUser.authenticated && VALID_APP_TABS.has(initialRoute)) {
    // Stay on the active page when the browser refreshes
    enterHomePage(initialRoute, { updateHash: true, replaceHash: true });
    await loadModelStatus();
    if (State.activeTab !== "discover") {
      await loadEvents();
    }
    return;
  }

  if (typeof window.initGatherlySparkles === "function") {
    window.initGatherlySparkles();
  }
  updateUserBadge();
  await loadModelStatus();
  await loadEvents();
});

async function syncAuthSession() {
  const res = await API.getMe();
  if (res.ok && res.data.authenticated && res.data.user) {
    State.currentUser = { ...res.data.user, authenticated: true };
  }
}

function setupModalShortcuts() {
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      ["authModal", "eventDetailModal", "bookingModal", "createEventModal"].forEach((id) => {
        document.getElementById(id)?.classList.remove("active");
      });
    }
  });
  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) backdrop.classList.remove("active");
    });
  });
  window.addEventListener("resize", () => {
    if (!document.body.classList.contains("landing-active") && State.activeTab === "discover") {
      renderHeroStars();
    }
  });
}

// ==================== NAVIGATION & ROLE SWITCHING ====================
function applyAuthenticatedSession(user, message, toastType = "success") {
  State.currentUser = { ...user, authenticated: true };
  State.recommendedEvents = [];
  showToast(message, toastType);
  const nextTab = getDefaultTabForRole(user.role);
  enterHomePage(nextTab, { updateHash: true });
  if (nextTab !== "discover") {
    loadEvents();
  }
}

function setupNavigation() {
  const switchRoleBtn = document.getElementById("btnSwitchRole");
  if (!switchRoleBtn) return;

  switchRoleBtn.addEventListener("click", async () => {
    if (!State.currentUser.authenticated) {
      showToast("Please sign in or create an account first.", "info");
      openAuthModal();
      return;
    }

    const targetIsOrganizer = State.currentUser.role !== "organizer" && State.currentUser.role !== "admin";
    const nextRole = targetIsOrganizer ? "organizer" : "user";

    const res = await API.switchRole(nextRole);
    if (res.ok && res.data.success) {
      applyAuthenticatedSession(
        res.data.user,
        targetIsOrganizer ? "Switched to Organizer view." : "Switched to User view.",
        "success"
      );
    } else {
      showToast(getErrMsg(res, "Failed to switch role."), "error");
    }
  });
}

function switchTab(tabName, { updateHash = true, replaceHash = false } = {}) {
  if (!tabName || !VALID_APP_TABS.has(tabName)) return;
  State.activeTab = tabName;
  saveActiveTab(tabName);

  document.querySelectorAll(".nav-tab").forEach((t) => {
    const active = t.dataset.tab === tabName;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", active ? "true" : "false");
  });

  document.querySelectorAll(".view-section").forEach((sec) => {
    const active = sec.id === `view-${tabName}`;
    sec.classList.toggle("active", active);
    sec.style.display = active ? "block" : "none";
  });

  if (updateHash && !document.body.classList.contains("landing-active")) {
    setHashRoute(tabName, { replace: replaceHash });
  }

  window.scrollTo({ top: 0, behavior: "smooth" });

  if (tabName === "tickets") {
    loadUserTickets();
  } else if (tabName === "analytics") {
    loadAnalyticsDashboard();
  } else if (tabName === "activity") {
    loadActivityTimeline();
  } else if (tabName === "discover") {
    requestAnimationFrame(renderHeroStars);
    loadEvents();
  }
}
window.switchTab = switchTab;

function updateUserBadge() {
  const isOrganizer = State.currentUser.role === "organizer" || State.currentUser.role === "admin";
  document.body.classList.remove("role-user", "role-organizer");
  document.body.classList.add(isOrganizer ? "role-organizer" : "role-user");

  const pill = document.getElementById("userRolePill");
  const nameEl = document.getElementById("userNameDisplay");
  const switchBtn = document.getElementById("btnSwitchRole");
  const discoverTitle = document.getElementById("discoverTitle");
  const tabLabel = document.getElementById("tabDiscoverLabel");
  const sessionFooter = document.getElementById("authSessionFooter");
  const signedInLabel = document.getElementById("authSignedInLabel");
  const landingPrimaryBtn = document.getElementById("btnLandingAccount");
  const landingSignOutBtn = document.getElementById("btnLandingSignOut");
  const topbarSignOutBtn = document.getElementById("btnTopbarSignOut");

  if (pill) pill.textContent = isOrganizer ? "Organizer" : "User";
  if (nameEl) nameEl.textContent = State.currentUser.name || "Guest User";
  if (switchBtn) switchBtn.textContent = isOrganizer ? "Switch to User" : "Switch to Organizer";
  if (tabLabel) tabLabel.textContent = isOrganizer ? "Event Catalog" : "Browse Events";
  if (discoverTitle) discoverTitle.textContent = isOrganizer ? "Event Catalog" : "Browse Events";

  if (landingPrimaryBtn) {
    landingPrimaryBtn.textContent = "Sign In";
  }
  if (landingSignOutBtn) {
    landingSignOutBtn.style.display = State.currentUser.authenticated ? "inline-flex" : "none";
  }
  if (topbarSignOutBtn) {
    topbarSignOutBtn.style.display = State.currentUser.authenticated ? "inline-flex" : "none";
  }

  if (sessionFooter && signedInLabel) {
    if (State.currentUser.authenticated) {
      sessionFooter.style.display = "flex";
      signedInLabel.textContent = `Signed in as ${State.currentUser.name} (${isOrganizer ? "Organizer" : "User"})`;
    } else {
      sessionFooter.style.display = "none";
    }
  }
}

// ==================== MODEL STATUS ====================
async function loadModelStatus() {
  const res = await API.getModelInfo();
  if (!res.ok || !res.data) return;
  State.modelInfo = res.data;
}

// ==================== EVENTS & PREFERENCE FILTERING ====================
function toggleMoreFilters() {
  const extra = document.getElementById("moreFiltersRow");
  const btn = document.getElementById("btnToggleMoreFilters");
  if (!extra || !btn) return;
  const isHidden = extra.style.display === "none";
  extra.style.display = isHidden ? "grid" : "none";
  btn.textContent = isHidden ? "- Fewer Filters" : "+ More Filters (Price min, Day, Weather)";
}

async function loadEvents(search = "") {
  const grid = document.getElementById("eventsGrid");
  grid.innerHTML = `<div class="empty-box">Loading events...</div>`;

  const res = await API.getEvents({ search });
  if (res.ok && res.data.events) {
    State.allEvents = res.data.events;
    const summaryBar = document.getElementById("matchSummaryBar");
    if (summaryBar && !search) summaryBar.style.display = "none";
    renderEventsGrid(State.allEvents, false);
  } else {
    grid.innerHTML = `<div class="empty-box">${escapeHtml(getErrMsg(res, "Failed to load events."))}</div>`;
  }
}

function renderEventsGrid(events, isRecommended = false) {
  const grid = document.getElementById("eventsGrid");
  const countEl = document.getElementById("eventsCountHeader");
  countEl.textContent = isRecommended
    ? `${events.length} Matching Events`
    : `Available Events (${events.length})`;

  if (!events || events.length === 0) {
    grid.innerHTML = `
      <div class="empty-box">
        <p style="margin-bottom: 0.75rem;">No events found matching your search or filters.</p>
        <button type="button" class="btn btn-secondary btn-sm" onclick="resetFiltersAndReload()">Show All Events</button>
      </div>`;
    return;
  }

  const isOrganizer = State.currentUser.role === "organizer" || State.currentUser.role === "admin";

  grid.innerHTML = events.map((ev) => {
    const predVal = ev.predicted_attendance != null
      ? Math.round(ev.predicted_attendance)
      : Math.round(ev.previous_attendance || 0);
    const capacity = Number(ev.capacity || 1000);
    const regCount = Number(ev.registrations || 0);
    const remaining = Math.max(0, capacity - regCount);
    const safeTitle = escapeHtml(ev.title);

    const reasons = (ev.justification || []).slice(0, 3).map((j) =>
      `<span class="reason-pill">${escapeHtml(j)}</span>`
    ).join("");

    const actionBtn = isOrganizer
      ? `<button type="button" class="btn btn-danger-outline btn-sm" onclick="deleteEventAction(${ev.event_id})">Delete</button>`
      : `<button type="button" class="btn btn-primary btn-sm" onclick="openBookingModal(${ev.event_id})">Book Ticket</button>`;

    const priceDisplay = Number(ev.ticket_price) <= 0 ? "Free" : formatINR(ev.ticket_price);

    const filledPct = capacity > 0 ? Math.min(100, Math.round((regCount / capacity) * 100)) : 0;

    return `
      <article class="event-card">
        <div>
          <div class="event-card-top">
            <div class="chip-group">
              <span class="chip">${escapeHtml(ev.event_type)}</span>
              <span class="chip chip-topic">${escapeHtml(ev.topic)}</span>
            </div>
            ${isRecommended && ev.recommendation_score ? `<span class="match-badge">${ev.recommendation_score}% Match</span>` : ""}
          </div>

          <h3 class="event-card-title" onclick="openEventDetailModal(${ev.event_id})">${safeTitle}</h3>

          <div class="event-facts">
            <div class="fact-row"><span>Where &amp; when</span><strong>${escapeHtml(ev.location)}, ${escapeHtml(ev.day_of_week)}</strong></div>
            <div class="fact-row"><span>Schedule</span><strong>${escapeHtml(ev.event_date)}</strong></div>
            <div class="fact-row"><span>Details</span><strong>${ev.number_of_speakers} speaker${Number(ev.number_of_speakers) === 1 ? "" : "s"}, ${ev.duration_hours}h, ${escapeHtml(ev.weather)}</strong></div>
          </div>

          <div class="estimate-bar-box">
            <div class="seat-bar-head">
              <span>Predicted <strong>${predVal.toLocaleString()}</strong> of ${capacity.toLocaleString()} seats</span>
              <span>${remaining.toLocaleString()} left${isOrganizer ? ` &middot; ${formatINR(ev.revenue)}` : ""}</span>
            </div>
            <div class="seat-bar"><i style="width: ${filledPct}%"></i></div>
          </div>

          ${isRecommended && reasons ? `<div class="reason-list">${reasons}</div>` : ""}
        </div>

        <div class="event-card-foot">
          <div class="price-block">
            <span class="price-caption">Ticket price</span>
            <span class="price-num">${priceDisplay}</span>
          </div>
          <div class="card-actions">
            <button type="button" class="btn btn-secondary btn-sm" onclick="openEventDetailModal(${ev.event_id})">Details</button>
            ${actionBtn}
          </div>
        </div>
      </article>
    `;
  }).join("");
}

function openEventDetailModal(eventId) {
  const ev = State.allEvents.find((e) => e.event_id === eventId) ||
             State.recommendedEvents.find((e) => e.event_id === eventId);
  if (!ev) return;

  const predVal = ev.predicted_attendance != null
    ? Math.round(ev.predicted_attendance)
    : Math.round(ev.previous_attendance || 0);
  const cap = Number(ev.capacity || 1000);
  const remaining = Math.max(0, cap - Number(ev.registrations || 0));
  const maeText = State.modelInfo?.level_1_mae ? `±${Number(State.modelInfo.level_1_mae).toFixed(1)} MAE` : "Historical estimate";

  document.getElementById("detailEventTitle").textContent = ev.title;
  document.getElementById("eventDetailBody").innerHTML = `
    <div class="event-facts mb-3">
      <div class="fact-row"><span>Category &amp; Topic</span><strong>${escapeHtml(ev.event_type)} &middot; ${escapeHtml(ev.topic)}</strong></div>
      <div class="fact-row"><span>Location</span><strong>${escapeHtml(ev.location)}</strong></div>
      <div class="fact-row"><span>Date &amp; Day</span><strong>${escapeHtml(ev.event_date)} (${escapeHtml(ev.day_of_week)})</strong></div>
      <div class="fact-row"><span>Weather</span><strong>${escapeHtml(ev.weather)}</strong></div>
      <div class="fact-row"><span>Speakers &amp; Duration</span><strong>${ev.number_of_speakers} speakers &middot; ${ev.duration_hours} hours</strong></div>
      <div class="fact-row"><span>Sponsor &amp; Promo</span><strong>${escapeHtml(ev.sponsor)} &middot; ${ev.social_media_promotion ? "Social Promo On" : "Organic"}</strong></div>
    </div>

    <div class="predict-box mb-3">
      <strong>Predicted ${predVal.toLocaleString()} of ${cap.toLocaleString()} seats</strong>
      <div class="table-sub">Historical-style attendance estimate (${maeText}) &middot; ${remaining.toLocaleString()} seats available</div>
    </div>

    <div class="total-bar">
      <span>Ticket Price</span>
      <strong>${formatINR(ev.ticket_price)}</strong>
    </div>

    <div class="modal-actions">
      <button type="button" class="btn btn-secondary" onclick="closeEventDetailModal()">Close</button>
      <button type="button" class="btn btn-primary" onclick="closeEventDetailModal(); openBookingModal(${ev.event_id});">Book Ticket</button>
    </div>
  `;
  document.getElementById("eventDetailModal").classList.add("active");
}

function closeEventDetailModal() {
  document.getElementById("eventDetailModal").classList.remove("active");
}

// ==================== EVENT LISTENERS ====================
function setupEventListeners() {
  const searchInput = document.getElementById("eventSearchInput");
  if (searchInput) {
    searchInput.addEventListener("input", (e) => {
      clearTimeout(State.searchDebounceTimer);
      State.searchDebounceTimer = setTimeout(() => loadEvents(e.target.value), 300);
    });
  }

  document.getElementById("prefForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    await handleGetRecommendations();
  });

  document.getElementById("btnResetFilters")?.addEventListener("click", () => {
    resetFiltersAndReload();
    showToast("Filters cleared.", "info");
  });

  document.getElementById("qrVerifyForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const token = document.getElementById("qrTokenInput").value.trim();
    if (token) await performCheckin(token);
  });

  const createForm = document.getElementById("createEventForm");
  if (createForm) {
    createForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = extractCreateEventPayload(createForm);
      if (!payload) return;

      const btn = document.getElementById("btnSubmitNewEvent");
      btn.disabled = true;
      btn.textContent = "Publishing...";

      const res = await API.createEvent(payload);
      btn.disabled = false;
      btn.textContent = "Publish Event";

      if (res.ok && res.data.event) {
        showToast(`Event "${res.data.event.title}" published.`, "success");
        closeCreateEventModal();
        createForm.reset();
        const prevBox = document.getElementById("createPredictPreview");
        if (prevBox) prevBox.style.display = "none";
        await loadEvents();
        if (State.activeTab === "analytics") await loadAnalyticsDashboard();
      } else {
        showToast(getErrMsg(res, "Failed to create event."), "error");
      }
    });
  }
}

function extractCreateEventPayload(form) {
  const formData = new FormData(form);
  const title = (formData.get("title") || "").trim();
  if (!title) {
    showToast("Please enter an event title.", "error");
    return null;
  }

  const numericRules = [
    ["ticket_price", "Ticket Price", 0],
    ["capacity", "Seat Capacity", 1],
    ["number_of_speakers", "Speakers", 1],
    ["duration_hours", "Duration (Hours)", 0.5],
    ["marketing_budget", "Marketing Budget", 0]
  ];

  const nums = {};
  for (const [key, label, minVal] of numericRules) {
    const raw = (formData.get(key) || "").toString().trim();
    if (!raw || Number.isNaN(Number(raw)) || !Number.isFinite(Number(raw))) {
      showToast(`${label} must be a valid number.`, "error");
      return null;
    }
    const val = Number(raw);
    if (val < minVal) {
      showToast(`${label} must be at least ${minVal}.`, "error");
      return null;
    }
    nums[key] = val;
  }

  return {
    title,
    event_type: formData.get("event_type"),
    location: formData.get("location"),
    topic: formData.get("topic"),
    day_of_week: formData.get("day_of_week"),
    weather: formData.get("weather"),
    sponsor: formData.get("sponsor") || "Yes",
    ticket_price: nums.ticket_price,
    capacity: Math.round(nums.capacity),
    number_of_speakers: Math.round(nums.number_of_speakers),
    duration_hours: nums.duration_hours,
    marketing_budget: nums.marketing_budget,
    social_media_promotion: parseInt(formData.get("social_media_promotion") || "1", 10)
  };
}

async function predictEventTurnoutPreview() {
  const form = document.getElementById("createEventForm");
  const payload = extractCreateEventPayload(form);
  if (!payload) return;

  const btn = document.getElementById("btnPredictEvent");
  const box = document.getElementById("createPredictPreview");
  btn.disabled = true;
  btn.textContent = "Predicting...";

  const res = await API.predictAttendance(payload);
  btn.disabled = false;
  btn.textContent = "Predict Attendance";

  if (res.ok && res.data.success) {
    const mae = res.data.mae != null ? `±${Number(res.data.mae).toFixed(1)} MAE` : "Historical estimate";
    box.style.display = "block";
    box.innerHTML = `
      <div style="display: flex; justify-content: space-between; align-items: center; gap: 0.75rem; flex-wrap: wrap;">
        <div>
          <strong>${escapeHtml(res.data.estimate_summary)}</strong>
          <div class="table-sub">Historical-style estimate (${mae})</div>
        </div>
        <span class="chip">${escapeHtml(res.data.prediction?.model_version || "ML Model")}</span>
      </div>
    `;
  } else {
    showToast(getErrMsg(res, "Prediction failed. Sign in as Organizer."), "error");
  }
}

async function openCreateEventModal() {
  if (!State.currentUser.authenticated || (State.currentUser.role !== "organizer" && State.currentUser.role !== "admin")) {
    showToast("Sign in as Organizer to create events.", "info");
    openAuthModal();
    return;
  }
  const prevBox = document.getElementById("createPredictPreview");
  if (prevBox) prevBox.style.display = "none";
  document.getElementById("createEventModal").classList.add("active");
}

function closeCreateEventModal() {
  document.getElementById("createEventModal").classList.remove("active");
}

async function deleteEventAction(eventId) {
  const ev = State.allEvents.find((e) => e.event_id === eventId) ||
             State.recommendedEvents.find((e) => e.event_id === eventId);
  const label = ev ? `"${ev.title}"` : `#${eventId}`;
  if (!confirm(`Delete event ${label}?`)) return;
  const res = await API.deleteEvent(eventId);
  if (res.ok) {
    showToast(`Event #${eventId} deleted.`, "success");
    State.allEvents = State.allEvents.filter((e) => e.event_id !== eventId);
    State.recommendedEvents = State.recommendedEvents.filter((e) => e.event_id !== eventId);
    renderEventsGrid(
      State.recommendedEvents.length > 0 ? State.recommendedEvents : State.allEvents,
      State.recommendedEvents.length > 0
    );
    if (State.activeTab === "analytics") await loadAnalyticsDashboard();
  } else {
    showToast(getErrMsg(res, "Failed to delete event."), "error");
  }
}

async function handleGetRecommendations(e) {
  if (e?.preventDefault) e.preventDefault();
  clearTimeout(State.searchDebounceTimer);

  const formEl = document.getElementById("prefForm");
  if (!formEl) return;

  const minRaw = (document.getElementById("prefMinPrice")?.value || "").trim();
  const maxRaw = (document.getElementById("prefMaxPrice")?.value || "").trim();
  if (minRaw && (Number.isNaN(Number(minRaw)) || Number(minRaw) < 0)) {
    showToast("Min Price must be 0 or greater.", "error");
    return;
  }
  if (maxRaw && (Number.isNaN(Number(maxRaw)) || Number(maxRaw) < 0)) {
    showToast("Max Price must be 0 or greater.", "error");
    return;
  }
  if (minRaw && maxRaw && Number(minRaw) > Number(maxRaw)) {
    showToast("Min Price cannot exceed Max Price.", "error");
    return;
  }

  const formData = new FormData(formEl);
  const searchVal = (document.getElementById("eventSearchInput")?.value || "").trim();

  const prefs = {
    search: searchVal || null,
    event_type: formData.get("event_type") || "",
    location: formData.get("location") || "",
    weather: formData.get("weather") || "",
    day_of_week: formData.get("day_of_week") || "",
    topic: formData.get("topic") || "",
    min_ticket_price: minRaw || null,
    max_ticket_price: maxRaw || null,
    top_k: 50,
    user_id: State.currentUser.user_id
  };

  const btn = document.getElementById("btnGetRecs");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Searching...";
  }

  const res = await API.getRecommendations(prefs);
  if (btn) {
    btn.disabled = false;
    btn.textContent = "Find Matches";
  }

  const summaryBar = document.getElementById("matchSummaryBar");

  if (!res.ok) {
    if (summaryBar) summaryBar.style.display = "none";
    showToast(getErrMsg(res, "Failed to filter events."), "error");
    return;
  }

  if (res.data.status === "no_match" || res.data.status === "empty") {
    if (summaryBar) summaryBar.style.display = "none";
    State.recommendedEvents = [];
    document.getElementById("eventsCountHeader").textContent = "0 Matching Events";
    document.getElementById("eventsGrid").innerHTML = `
      <div class="empty-box">
        <h3 style="margin-bottom: 0.35rem; color: var(--text-primary);">No events matched your filters</h3>
        <p style="margin-bottom: 0.9rem;">${escapeHtml(res.data.message || "Try widening your city, type, or price filters.")}</p>
        <button type="button" class="btn btn-secondary btn-sm" onclick="resetFiltersAndReload()">Reset Filters</button>
      </div>`;
    showToast("No events matched those filters.", "warning");
    return;
  }

  State.recommendedEvents = res.data.recommendations || [];
  const total = res.data.total_matching ?? State.recommendedEvents.length;
  const locChips = Object.entries(res.data.location_counts || {})
    .map(([city, cnt]) => `<span class="city-chip">${escapeHtml(city)}: ${cnt}</span>`)
    .join("");

  if (summaryBar) {
    summaryBar.style.display = "flex";
    summaryBar.innerHTML = `
      <div>
        <strong>Found ${total} matching event${total === 1 ? "" : "s"}</strong>
        ${locChips ? `<div class="summary-cities">${locChips}</div>` : ""}
      </div>
      <button type="button" class="btn btn-secondary btn-sm" onclick="resetFiltersAndReload()">Show All</button>
    `;
  }

  renderEventsGrid(State.recommendedEvents, true);
  showToast(`Found ${total} matching event${total === 1 ? "" : "s"}.`, "success");
}

function resetFiltersAndReload() {
  clearTimeout(State.searchDebounceTimer);
  document.getElementById("prefForm")?.reset();
  State.recommendedEvents = [];
  const summaryBar = document.getElementById("matchSummaryBar");
  if (summaryBar) summaryBar.style.display = "none";
  loadEvents();
}

// ==================== BOOKING & RAZORPAY CHECKOUT ====================
function setBookingStep(stepNum) {
  [1, 2, 3].forEach((n) => {
    const el = document.getElementById(`bookStep${n}`);
    if (!el) return;
    el.classList.remove("active", "done");
    if (n < stepNum) el.classList.add("done");
    else if (n === stepNum) el.classList.add("active");
  });
}

function openBookingModal(eventId) {
  if (!State.currentUser.authenticated) {
    showToast("Please sign in first to book tickets.", "info");
    openAuthModal();
    return;
  }

  const ev = State.allEvents.find((e) => e.event_id === eventId) ||
             State.recommendedEvents.find((e) => e.event_id === eventId) ||
             State.allEvents[0];
  if (!ev) return;

  State.activeBookingEvent = ev;
  State.activeBookingOrder = null;

  document.getElementById("modalEventTitle").textContent = ev.title;
  document.getElementById("modalEventPrice").textContent = formatINR(ev.ticket_price);
  const qtyEl = document.getElementById("modalTicketQty");
  qtyEl.value = 1;
  document.getElementById("modalTotalAmount").textContent = formatINR(ev.ticket_price);

  qtyEl.oninput = (e) => {
    const qty = Math.max(1, parseInt(e.target.value, 10) || 1);
    document.getElementById("modalTotalAmount").textContent = formatINR(qty * Number(ev.ticket_price));
  };

  setBookingStep(1);
  document.getElementById("bookingSuccessBox").style.display = "none";
  document.getElementById("razorpayCheckoutBox").style.display = "none";
  document.getElementById("bookingFormBox").style.display = "block";
  document.getElementById("bookingModal").classList.add("active");
}

function closeBookingModal() {
  document.getElementById("bookingModal").classList.remove("active");
}

async function confirmBooking() {
  if (!State.activeBookingEvent) return;
  const qty = parseInt(document.getElementById("modalTicketQty").value, 10) || 1;
  const btn = document.getElementById("btnConfirmBooking");
  btn.disabled = true;
  btn.textContent = "Creating Order...";

  const res = await API.bookTickets(State.currentUser.user_id, State.activeBookingEvent.event_id, qty);
  btn.disabled = false;
  btn.textContent = "Continue to Payment";

  if (res.ok && res.data.booking && res.data.booking.razorpay_order) {
    State.activeBookingOrder = res.data.booking;
    renderRazorpayTestCheckout(res.data.booking);
  } else {
    showToast(getErrMsg(res, "Could not create booking order."), "error");
  }
}

function renderRazorpayTestCheckout(booking) {
  setBookingStep(2);
  const order = booking.razorpay_order;
  document.getElementById("bookingFormBox").style.display = "none";
  const rzpBox = document.getElementById("razorpayCheckoutBox");
  rzpBox.style.display = "block";
  rzpBox.innerHTML = `
    <div class="rzp-card">
      <div class="fact-row mb-3">
        <span class="chip">Razorpay Test Mode</span>
        <span class="code-pill">${escapeHtml(order.order_id)}</span>
      </div>
      <div style="font-weight: 700; margin-bottom: 0.25rem;">${escapeHtml(booking.event_title)} (${booking.quantity} ticket${booking.quantity > 1 ? "s" : ""})</div>
      <div style="font-size: 1.5rem; font-weight: 700; color: var(--accent); margin-bottom: 0.5rem;">${formatINR(booking.total_amount)}</div>
      <div class="table-sub">
        Currency: ${escapeHtml(order.currency)} (${order.amount_paise} paise) &middot; Test mode only (no real payment).
      </div>
    </div>

    <div class="modal-actions modal-actions-split">
      <button type="button" class="btn btn-danger-outline btn-sm" onclick="completeRazorpayTestPayment(false)">
        Simulate Failed Payment
      </button>
      <button type="button" class="btn btn-success" id="btnCompleteRzpPay" onclick="completeRazorpayTestPayment(true)">
        Complete Test Payment
      </button>
    </div>
  `;
}

async function completeRazorpayTestPayment(simulateSuccess) {
  if (!State.activeBookingOrder) return;
  const booking = State.activeBookingOrder;
  const order = booking.razorpay_order;

  const btn = document.getElementById("btnCompleteRzpPay");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Verifying...";
  }

  const res = await API.testCheckout(booking.booking_id, order.order_id, simulateSuccess);
  if (res.ok && res.data.success && res.data.tickets) {
    setBookingStep(3);
    showToast("Payment verified and QR ticket issued!", "success");
    const first = res.data.tickets[0];
    const qty = Number(booking.quantity || res.data.tickets.length || 1);
    const code = res.data.ticket_code || first.ticket_code;
    document.getElementById("razorpayCheckoutBox").style.display = "none";
    const successBox = document.getElementById("bookingSuccessBox");
    successBox.style.display = "block";
    successBox.innerHTML = `
      <div style="text-align: center;">
        <span class="status-badge valid mb-3">PAID &middot; ${qty} SEAT${qty === 1 ? "" : "S"}</span>
        <div style="margin: 0.5rem 0;">
          <img src="${first.qr_image}" alt="Ticket QR Code" style="width: 164px; height: 164px; border: 1px solid var(--border); border-radius: var(--radius-md); padding: 0.35rem; background: #fff;">
        </div>
        <div class="ticket-code-box" style="justify-content: center; margin-bottom: 0.75rem;">
          <span class="code-pill">${escapeHtml(code)}</span>
          <button type="button" class="btn btn-secondary btn-sm" onclick="copyTicketCode('${escapeHtml(code)}')">Copy Code</button>
        </div>
        <div class="table-sub mb-4">Payment Ref: ${escapeHtml(res.data.gateway_payment_id)}</div>
        <button type="button" class="btn btn-primary w-full" onclick="closeBookingModal(); switchTab('tickets');">
          View in My Tickets
        </button>
      </div>
    `;
    await loadEvents();
  } else {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Complete Test Payment";
    }
    showToast(getErrMsg(res, "Payment failed. Ticket was not issued."), "error");
    if (!simulateSuccess) closeBookingModal();
  }
}

// ==================== MY TICKETS ====================
async function loadUserTickets() {
  const container = document.getElementById("userTicketsGrid");
  if (!State.currentUser.authenticated) {
    container.innerHTML = `
      <div class="empty-box">
        <p style="margin-bottom: 0.75rem;">Sign in to view your paid tickets and QR codes.</p>
        <button type="button" class="btn btn-primary btn-sm" onclick="openAuthModal()">Sign In</button>
      </div>`;
    return;
  }

  container.innerHTML = `<div class="empty-box">Loading tickets...</div>`;
  const res = await API.getUserBookings(State.currentUser.user_id);

  if (!res.ok || !res.data.bookings || res.data.bookings.length === 0) {
    container.innerHTML = `
      <div class="empty-box">
        <p style="margin-bottom: 0.75rem;">You have no booked tickets yet.</p>
        <button type="button" class="btn btn-primary btn-sm" onclick="switchTab('discover')">Browse Events</button>
      </div>`;
    return;
  }

  const paidBookings = res.data.bookings.filter((b) => b.booking_status === "paid" && b.tickets && b.tickets.length > 0);
  if (paidBookings.length === 0) {
    container.innerHTML = `
      <div class="empty-box">
        <p style="margin-bottom: 0.75rem;">You have unpaid orders. Complete Razorpay checkout to receive QR tickets.</p>
        <button type="button" class="btn btn-primary btn-sm" onclick="switchTab('discover')">Browse Events</button>
      </div>`;
    return;
  }

  container.innerHTML = paidBookings.map((b) => {
    const primary = b.tickets[0];
    const qty = Number(b.quantity || b.tickets.length || 1);
    const code = primary.ticket_code || b.ticket_code;
    const isCheckedIn = Boolean(b.checked_in) || b.tickets.some((t) => t.status === "checked_in");
    const statusCls = isCheckedIn ? "checked_in" : "valid";
    const statusText = isCheckedIn ? "CHECKED IN" : "PAID · VALID";
    return `
      <div class="ticket-card">
        <div>
          <span class="status-badge ${statusCls}">${statusText}</span>
          <span class="chip" style="margin-left: 0.35rem;">${qty} Seat${qty === 1 ? "" : "s"}</span>
          <h3 style="font-size: 1.05rem; margin: 0.5rem 0 0.25rem;">${escapeHtml(b.event_title)}</h3>
          <div class="table-sub">${escapeHtml(b.location)} &middot; ${escapeHtml(b.event_date)}</div>
          <div style="font-size: 0.85rem; font-weight: 600; margin-top: 0.45rem;">Paid: ${formatINR(b.total_amount)} (${qty} member${qty === 1 ? "" : "s"})</div>
          <div class="ticket-code-box">
            <span class="code-pill">${escapeHtml(code)}</span>
            <button type="button" class="btn btn-secondary btn-sm" onclick="copyTicketCode('${escapeHtml(code)}')">Copy Code</button>
          </div>
        </div>
        <div class="ticket-qr-wrap">
          <img src="${primary.qr_image}" alt="QR Code for ${escapeHtml(b.event_title)}">
        </div>
      </div>
    `;
  }).join("");
}

// ==================== GATE CHECK-IN ====================
async function performCheckin(qrToken) {
  const resultContainer = document.getElementById("scanResultDisplay");
  resultContainer.innerHTML = `<div class="empty-box">Checking ticket code...</div>`;

  const res = await API.verifyCheckin(qrToken, "Main Gate Scanner");

  if (res.ok && res.data.success) {
    const t = res.data.ticket;
    const seats = Number(t.quantity || 1);
    const seatLabel = `${seats} member${seats === 1 ? "" : "s"}`;
    resultContainer.innerHTML = `
      <div class="result-banner success">
        <strong>VALID &middot; PAID &middot; CHECKED IN (${seatLabel})</strong>
        <div style="font-size: 1rem; font-weight: 700; margin-top: 0.35rem; color: var(--text-primary);">${escapeHtml(t.attendee_name)}</div>
        <div style="font-size: 0.85rem; margin-top: 0.15rem;">${escapeHtml(t.event_title)} &middot; Code: ${escapeHtml(t.ticket_code)}</div>
        <div style="font-size: 0.78rem; margin-top: 0.35rem;">Checked in at: ${escapeHtml(t.checked_in_at)}</div>
      </div>`;
    showToast(`Checked in: ${t.attendee_name} (${seatLabel})`, "success");
    addScanLog(t.attendee_name, `${t.event_title} (${seatLabel})`, true, `Checked In (${seats})`);
  } else {
    const msg = getErrMsg(res, "Invalid or unpaid ticket code");
    resultContainer.innerHTML = `
      <div class="result-banner error">
        <strong>CHECK-IN REJECTED</strong>
        <div style="font-size: 0.9rem; margin-top: 0.35rem;">${escapeHtml(msg)}</div>
      </div>`;
    showToast(msg, "error");
    addScanLog("Rejected", qrToken.slice(0, 18), false, msg);
  }
}

function addScanLog(name, details, isSuccess, statusText) {
  const logContainer = document.getElementById("scanLogContainer");
  if (!logContainer) return;
  if (logContainer.querySelector("p")) logContainer.innerHTML = "";

  const row = document.createElement("div");
  row.className = "scan-log-row";
  row.innerHTML = `
    <div>
      <strong>${escapeHtml(name)}</strong>
      <div class="table-sub">${escapeHtml(details)}</div>
    </div>
    <span class="status-badge ${isSuccess ? "valid" : "checked_in"}" style="${isSuccess ? "" : "background: var(--danger-bg); color: var(--danger); border-color: var(--danger-border);"}">
      ${escapeHtml(statusText)}
    </span>
  `;
  logContainer.prepend(row);
}

// ==================== ORGANIZER DASHBOARD ====================
async function loadAnalyticsDashboard() {
  const overviewRes = await API.getAnalyticsOverview();
  if (!overviewRes.ok || overviewRes.data.total_events === undefined) {
    showToast(getErrMsg(overviewRes, "Sign in as Organizer to view dashboard."), "warning");
    return;
  }

  const d = overviewRes.data;
  document.getElementById("kpiTotalEvents").textContent = d.total_events.toLocaleString();
  document.getElementById("kpiTotalRegistrations").textContent = d.total_registrations.toLocaleString();
  document.getElementById("kpiTotalRevenue").textContent = formatINR(d.total_revenue);
  document.getElementById("kpiTotalAttendance").textContent = d.total_attendance.toLocaleString();
  document.getElementById("kpiConversion").textContent = `${d.attendance_conversion_rate}%`;

  const emptyEl = document.getElementById("organizerEmptyState");
  if (emptyEl) {
    emptyEl.style.display = Number(d.total_events || 0) === 0 ? "block" : "none";
  }

  const distRes = await API.getAnalyticsDistribution();
  if (distRes.ok && distRes.data.by_event_performance) {
    const myEvents = distRes.data.by_event_performance;
    renderForecastComparisonChart("dvForecastComparison", myEvents);
    renderConversionFunnelChart("dvConversionFunnel", d, myEvents);
    renderRevenueDonutChart("dvRevenueDonut", myEvents);
    renderBarChart("chartEventBookings", myEvents, "title", "registrations", "seat");
    renderBarChart("chartEventRevenue", myEvents, "title", "revenue", "INR", true);
    renderBarChart("chartEventAttendance", myEvents, "title", "actual_attendance", "member");
    renderEventBookingsTable(myEvents);
  }
}

function formatAuditDetails(entry) {
  const obj = entry.details_obj || {};
  if (entry.action === "PREDICTION_RUN") {
    const pred = obj.predicted != null ? Math.round(obj.predicted).toLocaleString() : "-";
    const model = obj.model || "ML model";
    return `Predicted ${pred} seats (${model})`;
  }
  if (entry.action === "EVENT_CREATED") {
    const loc = obj.location || "";
    const cap = obj.capacity != null ? `${Number(obj.capacity).toLocaleString()} seats` : "";
    const price = obj.ticket_price != null ? formatINR(obj.ticket_price) : "";
    return [loc, cap, price].filter(Boolean).join(" · ");
  }
  if (entry.action === "EVENT_UPDATED") {
    const fields = Array.isArray(obj.updated_fields) ? obj.updated_fields.join(", ") : "";
    return fields ? `Updated: ${fields}` : "Event details updated";
  }
  if (entry.action === "CHECK_IN") {
    return `${obj.attendee_name || "Attendee"} checked in (${obj.ticket_code || ""})`;
  }
  if (entry.action === "PREDICTION_CORRECTED") {
    return `Actual updated to ${obj.corrected_value ?? "-"} (predicted ${Math.round(obj.predicted_value || 0)})`;
  }
  if (entry.action === "LOGIN") {
    return `Signed in (${obj.username || obj.email || entry.role})`;
  }
  return entry.details || "-";
}

async function loadActivityTimeline(selectedEventId = null) {
  const filterSelect = document.getElementById("activityEventFilter");
  const tbody = document.getElementById("activityTimelineBody");
  if (!tbody) return;

  if (filterSelect) {
    const currentChoice = selectedEventId !== null ? String(selectedEventId) : filterSelect.value;
    const evRes = await API.getEvents({ limit: 100 });
    if (evRes.ok && Array.isArray(evRes.data.events)) {
      filterSelect.innerHTML = `<option value="">All My Activity</option>` + evRes.data.events.map((ev) =>
        `<option value="${ev.event_id}">${escapeHtml(ev.title)}</option>`
      ).join("");
      filterSelect.value = currentChoice;
    }
  }

  const eventFilterVal = (selectedEventId !== null ? selectedEventId : filterSelect?.value) || null;
  tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;" class="table-sub">Loading activity...</td></tr>`;

  const res = await API.getActivity(eventFilterVal, 50);
  if (!res.ok) {
    tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;" class="table-sub">${escapeHtml(getErrMsg(res, "Sign in to view activity."))}</td></tr>`;
    return;
  }

  const entries = res.data.activity || [];
  if (entries.length === 0) {
    tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;" class="table-sub">No activity recorded yet.</td></tr>`;
    return;
  }

  tbody.innerHTML = entries.map((entry) => `
    <tr>
      <td style="white-space: nowrap;" class="table-sub">${escapeHtml(entry.created_at)}</td>
      <td><span class="action-pill">${escapeHtml(entry.action)}</span></td>
      <td>${escapeHtml(entry.event_title || "—")}</td>
      <td>${escapeHtml(formatAuditDetails(entry))}</td>
    </tr>
  `).join("");
}

function svgDonutArc(cx, cy, radius, pct, strokeWidth, color) {
  const circ = 2 * Math.PI * radius;
  const clamped = Math.max(0, Math.min(100, pct));
  const dash = (clamped / 100) * circ;
  return `
    <circle cx="${cx}" cy="${cy}" r="${radius}" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="${strokeWidth}" />
    <circle cx="${cx}" cy="${cy}" r="${radius}" fill="none" stroke="${color}" stroke-width="${strokeWidth}"
            stroke-linecap="round" stroke-dasharray="${dash.toFixed(2)} ${circ.toFixed(2)}"
            transform="rotate(-90 ${cx} ${cy})" />
  `;
}

function renderForecastComparisonChart(containerId, events) {
  const container = document.getElementById(containerId);
  if (!container) return;
  if (!events || events.length === 0) {
    container.innerHTML = `<p class="table-sub">Create an event to compare ML predicted turnout, paid seats sold, and gate check-ins.</p>`;
    return;
  }

  const rows = events.slice(0, 6);
  const rawMax = Math.max(
    ...rows.flatMap((e) => [
      Math.round(Number(e.predicted_attendance || 0)),
      Math.round(Number(e.registrations || 0)),
      Math.round(Number(e.actual_attendance || 0))
    ]),
    10
  );
  const mag = Math.pow(10, Math.floor(Math.log10(rawMax)));
  const yMax = Math.max(10, Math.ceil(rawMax / mag) * mag);

  const svgW = 760;
  const svgH = 248;
  const padL = 52;
  const padR = 16;
  const padT = 16;
  const padB = 42;
  const plotW = svgW - padL - padR;
  const plotH = svgH - padT - padB;
  const groupW = plotW / rows.length;
  const barW = Math.min(20, Math.max(9, Math.floor(groupW * 0.2)));
  const barGap = 4;

  const gridLines = [0, 0.33, 0.67, 1].map((frac) => {
    const y = padT + plotH * (1 - frac);
    const val = Math.round(yMax * frac);
    const label = val >= 1000 ? `${(val / 1000).toFixed(val % 1000 === 0 ? 0 : 1)}k` : `${val}`;
    return `
      <line x1="${padL}" y1="${y.toFixed(1)}" x2="${svgW - padR}" y2="${y.toFixed(1)}"
            stroke="rgba(255,255,255,0.08)" stroke-dasharray="${frac === 0 ? "0" : "4 4"}" />
      <text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#8D93A1" font-size="11">${label}</text>
    `;
  }).join("");

  const seriesMeta = [
    { key: "predicted_attendance", label: "Predicted", color: "#7A5CFF" },
    { key: "registrations", label: "Paid Sold", color: "#2B9DFF" },
    { key: "actual_attendance", label: "Checked-In", color: "#6EE7B7" }
  ];

  const barsSvg = rows.map((ev, idx) => {
    const cx = padL + groupW * (idx + 0.5);
    const totalGroupW = seriesMeta.length * barW + (seriesMeta.length - 1) * barGap;
    const startX = cx - totalGroupW / 2;
    const rawTitle = String(ev.title || "Event");
    const safeFull = escapeHtml(rawTitle);
    const shortLabel = escapeHtml(rawTitle.length > 13 ? `${rawTitle.slice(0, 12)}…` : rawTitle);

    const rects = seriesMeta.map((s, sIdx) => {
      const val = Math.round(Number(ev[s.key] || 0));
      const h = val > 0 ? Math.max(3, (val / yMax) * plotH) : 0;
      const x = startX + sIdx * (barW + barGap);
      const y = padT + plotH - h;
      return `
        <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW}" height="${h.toFixed(1)}"
              rx="4" fill="${s.color}" opacity="0.92">
          <title>${safeFull} — ${s.label}: ${val.toLocaleString()}</title>
        </rect>
      `;
    }).join("");

    return `
      <g>
        ${rects}
        <text x="${cx.toFixed(1)}" y="${svgH - 16}" text-anchor="middle" fill="#C5CAD6" font-size="11.5" font-weight="600">
          ${shortLabel}
          <title>${safeFull}</title>
        </text>
      </g>
    `;
  }).join("");

  container.innerHTML = `
    <svg class="dv-svg" viewBox="0 0 ${svgW} ${svgH}" role="img" aria-label="Forecast vs Paid Bookings vs Checked-In chart">
      ${gridLines}
      ${barsSvg}
    </svg>
  `;
}

function renderConversionFunnelChart(containerId, overview, events) {
  const container = document.getElementById(containerId);
  if (!container) return;
  if (!events || events.length === 0) {
    container.innerHTML = `<p class="table-sub">No capacity or turnout funnel data yet.</p>`;
    return;
  }

  const totalCap = events.reduce((sum, e) => sum + Number(e.capacity || 0), 0);
  const totalPred = Math.round(events.reduce((sum, e) => sum + Number(e.predicted_attendance || 0), 0));
  const totalSold = Number(overview.total_registrations || 0);
  const totalIn = Number(overview.total_attendance || 0);

  const predPct = totalCap > 0 ? Math.min(100, Math.round((totalPred / totalCap) * 100)) : 0;
  const soldPct = totalCap > 0 ? Math.min(100, Math.round((totalSold / totalCap) * 100)) : 0;
  const inPct = totalSold > 0 ? Math.min(100, Math.round((totalIn / totalSold) * 100)) : 0;

  container.innerHTML = `
    <div class="dv-ring-wrap">
      <svg class="dv-svg" viewBox="0 0 150 150" role="img" aria-label="Attendance funnel utilization ring">
        ${svgDonutArc(75, 75, 60, predPct, 8, "#7A5CFF")}
        ${svgDonutArc(75, 75, 47, soldPct, 8, "#2B9DFF")}
        ${svgDonutArc(75, 75, 34, inPct, 8, "#6EE7B7")}
        <text x="75" y="72" text-anchor="middle" fill="#FFFFFF" font-size="18" font-weight="800">${inPct}%</text>
        <text x="75" y="88" text-anchor="middle" fill="#8D93A1" font-size="10">Check-In</text>
      </svg>
    </div>
    <div class="dv-metrics-list">
      <div class="dv-metric-row">
        <span class="dv-metric-label"><i class="dv-dot" style="background: rgba(255,255,255,0.45);"></i>Total Capacity</span>
        <span class="dv-metric-val">${totalCap.toLocaleString()} seats</span>
      </div>
      <div class="dv-metric-row">
        <span class="dv-metric-label"><i class="dv-dot dv-dot-pred"></i>ML Predicted</span>
        <span class="dv-metric-val">${totalPred.toLocaleString()} (${predPct}%)</span>
      </div>
      <div class="dv-metric-row">
        <span class="dv-metric-label"><i class="dv-dot dv-dot-sold"></i>Paid Seats Sold</span>
        <span class="dv-metric-val">${totalSold.toLocaleString()} (${soldPct}%)</span>
      </div>
      <div class="dv-metric-row">
        <span class="dv-metric-label"><i class="dv-dot dv-dot-in"></i>Checked-In</span>
        <span class="dv-metric-val">${totalIn.toLocaleString()} (${inPct}% of sold)</span>
      </div>
    </div>
  `;
}

function renderRevenueDonutChart(containerId, events) {
  const container = document.getElementById(containerId);
  if (!container) return;
  if (!events || events.length === 0) {
    container.innerHTML = `<p class="table-sub">No revenue data yet.</p>`;
    return;
  }

  const palette = ["#2B9DFF", "#7A5CFF", "#6EE7B7", "#FBBF24", "#F472B6", "#94A3B8"];
  const sorted = [...events]
    .map((e) => ({ label: String(e.title || "Event"), value: Number(e.revenue || 0) }))
    .filter((item) => item.value > 0)
    .sort((a, b) => b.value - a.value);

  const totalRev = sorted.reduce((sum, x) => sum + x.value, 0);
  if (totalRev <= 0) {
    container.innerHTML = `
      <div class="dv-ring-wrap">
        <svg class="dv-svg" viewBox="0 0 150 150" role="img" aria-label="No paid revenue yet">
          <circle cx="75" cy="75" r="54" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="16" />
          <text x="75" y="79" text-anchor="middle" fill="#FFFFFF" font-size="16" font-weight="700">&#8377;0</text>
        </svg>
      </div>
      <div class="dv-metrics-list">
        <p class="table-sub">Complete paid bookings to see revenue share across your events.</p>
      </div>
    `;
    return;
  }

  const top = sorted.slice(0, 5);
  if (sorted.length > 5) {
    const rest = sorted.slice(5).reduce((sum, x) => sum + x.value, 0);
    top.push({ label: "Other Events", value: rest });
  }

  const r = 54;
  const circ = 2 * Math.PI * r;
  let offset = 0;
  const circles = top.map((seg, idx) => {
    const frac = seg.value / totalRev;
    const len = frac * circ;
    const color = palette[idx % palette.length];
    const el = `
      <circle cx="75" cy="75" r="${r}" fill="none" stroke="${color}" stroke-width="16"
              stroke-dasharray="${len.toFixed(2)} ${circ.toFixed(2)}"
              stroke-dashoffset="${(-offset).toFixed(2)}"
              transform="rotate(-90 75 75)">
        <title>${escapeHtml(seg.label)}: ${formatINR(seg.value)} (${Math.round(frac * 100)}%)</title>
      </circle>
    `;
    offset += len;
    return el;
  }).join("");

  const centerText = totalRev >= 100000
    ? `₹${(totalRev / 100000).toFixed(1)}L`
    : totalRev >= 1000
      ? `₹${(totalRev / 1000).toFixed(1)}k`
      : `₹${Math.round(totalRev)}`;

  const legendRows = top.map((seg, idx) => {
    const share = Math.round((seg.value / totalRev) * 100);
    const color = palette[idx % palette.length];
    return `
      <div class="dv-metric-row">
        <span class="dv-metric-label">
          <i class="dv-dot" style="background: ${color};"></i>
          <span class="dv-metric-name" title="${escapeHtml(seg.label)}">${escapeHtml(seg.label)}</span>
        </span>
        <span class="dv-metric-val">₹${Math.round(seg.value).toLocaleString("en-IN")} (${share}%)</span>
      </div>
    `;
  }).join("");

  container.innerHTML = `
    <div class="dv-ring-wrap">
      <svg class="dv-svg" viewBox="0 0 150 150" role="img" aria-label="Revenue share donut chart">
        <circle cx="75" cy="75" r="${r}" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="16" />
        ${circles}
        <text x="75" y="72" text-anchor="middle" fill="#FFFFFF" font-size="16" font-weight="800">${centerText}</text>
        <text x="75" y="88" text-anchor="middle" fill="#8D93A1" font-size="10">Revenue</text>
      </svg>
    </div>
    <div class="dv-metrics-list">${legendRows}</div>
  `;
}

function renderBarChart(containerId, items, labelKey, valKey, unit = "", isCurrency = false) {
  const container = document.getElementById(containerId);
  if (!container) return;
  if (!items || items.length === 0) {
    container.innerHTML = `<p class="table-sub">No events yet.</p>`;
    return;
  }

  const maxVal = Math.max(...items.map((d) => Number(d[valKey] || 0)), 1);
  container.innerHTML = items.slice(0, 20).map((item) => {
    const val = isCurrency ? Number(item[valKey] || 0) : Math.round(item[valKey] || 0);
    const pct = Math.min(Math.round((val / maxVal) * 100), 100);
    const unitText = unit ? (val === 1 ? unit : `${unit}s`) : "";
    const labelVal = isCurrency
      ? `₹${val.toLocaleString("en-IN", { maximumFractionDigits: 0 })}`
      : `${val.toLocaleString()} ${unitText}`.trim();
    return `
      <div>
        <div class="bar-item-head">
          <span class="bar-item-label">${escapeHtml(item[labelKey])}</span>
          <span class="bar-item-val">${labelVal}</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width: ${pct}%;"></div></div>
      </div>
    `;
  }).join("");
}

function renderEventBookingsTable(rows) {
  const tbody = document.getElementById("eventBookingsTableBody");
  if (!tbody) return;
  if (!rows || rows.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;" class="table-sub">No events yet. Create your first event to get a prediction.</td></tr>`;
    return;
  }
  tbody.innerHTML = rows.map((r) => `
    <tr>
      <td><strong>${escapeHtml(r.title)}</strong></td>
      <td>${escapeHtml(r.location)}</td>
      <td><strong>${r.registrations.toLocaleString()}</strong> / ${r.capacity.toLocaleString()}</td>
      <td style="font-weight: 600;">${formatINR(r.revenue)}</td>
      <td><strong>${r.actual_attendance.toLocaleString()}</strong></td>
      <td>${Math.round(r.predicted_attendance).toLocaleString()} seats</td>
    </tr>
  `).join("");
}

// ==================== AUTH MODAL ====================
function openAuthModal() {
  document.getElementById("authModal").classList.add("active");
}

function closeAuthModal() {
  document.getElementById("authModal").classList.remove("active");
}

function switchAuthTab(mode) {
  const loginForm = document.getElementById("loginForm");
  const regForm = document.getElementById("registerForm");
  const tabLogin = document.getElementById("tabSignIn");
  const tabReg = document.getElementById("tabRegister");
  const title = document.getElementById("authModalTitle");

  const isLogin = mode === "login";
  loginForm.style.display = isLogin ? "block" : "none";
  regForm.style.display = isLogin ? "none" : "block";
  tabLogin.classList.toggle("active", isLogin);
  tabReg.classList.toggle("active", !isLogin);
  if (title) title.textContent = isLogin ? "Sign In" : "Create Account";
}

async function handleLoginSubmit(e) {
  if (e?.preventDefault) e.preventDefault();
  const username = (document.getElementById("loginUsername").value || "").trim();
  const password = (document.getElementById("loginPassword").value || "").trim();
  if (!username || !password) {
    showToast("Enter both username and password.", "error");
    return;
  }

  const btn = document.getElementById("btnLoginSubmit");
  btn.disabled = true;
  btn.textContent = "Signing in...";

  const res = await API.login(username, password);
  btn.disabled = false;
  btn.textContent = "Sign In";

  if (res.ok && res.data.success) {
    closeAuthModal();
    applyAuthenticatedSession(res.data.user, `Signed in as ${res.data.user.name}.`, "success");
  } else {
    showToast(getErrMsg(res, "Invalid username or password."), "error");
  }
}

async function handleRegisterSubmit(e) {
  if (e?.preventDefault) e.preventDefault();
  const username = (document.getElementById("regUsername").value || "").trim();
  const password = (document.getElementById("regPassword").value || "").trim();
  const role = "user";

  if (!username || !password) {
    showToast("Username and password are required.", "error");
    return;
  }
  if (password.length < 6) {
    showToast("Password must be at least 6 characters.", "error");
    return;
  }

  const btn = document.getElementById("btnRegisterSubmit");
  btn.disabled = true;
  btn.textContent = "Creating Account...";

  const res = await API.register(username, password, role);
  btn.disabled = false;
  btn.textContent = "Create Account";

  if (res.ok && res.data.success) {
    closeAuthModal();
    applyAuthenticatedSession(res.data.user, `Welcome, ${res.data.user.name}!`, "success");
  } else {
    showToast(getErrMsg(res, "Registration failed."), "error");
  }
}

async function handleLogout() {
  await API.logout();
  State.currentUser = {
    user_id: null,
    name: "Guest User",
    email: null,
    role: "user",
    authenticated: false
  };
  State.recommendedEvents = [];
  try {
    sessionStorage.removeItem(LAST_TAB_STORAGE_KEY);
  } catch (_err) {
    // Ignore storage cleanup error
  }
  closeAuthModal();
  switchTab("discover", { updateHash: false });
  showLandingView({ updateHash: true, replaceHash: true });
  showToast("Signed out. Sign in with your Account to enter.", "info");
}
