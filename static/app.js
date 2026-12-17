const EVENT_ID = "winter-shaadi-2026";
const HALL_W = 1120;
const HALL_H = 900;
const SVG_WC = '<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#icon-wheelchair"></use></svg>';

let authToken = "planner-token";
let currentUser = null;
let currentEvent = null;
let currentPlan = null;
let currentExplanation = null;
let selectedTableId = null;

let prevAssignments = null; // guest id -> table id from the last render, used for movement animations
let builtEventKey = "";
let zoom = 1;
let userZoomed = false;
const tableEls = new Map();
const kpiState = {};
let incidentDraft = { note: "", preview: false };

const $ = (id) => document.getElementById(id);
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/* ---------- helpers ---------- */
function escapeHtml(str) {
  const d = document.createElement("div");
  d.textContent = String(str ?? "");
  return d.innerHTML;
}

function showStatus(msg, isError = false) {
  const el = $("statusBanner");
  el.classList.remove("hidden", "error");
  el.style.animation = "none";
  void el.offsetWidth; // restart the slide-in
  el.style.animation = "";
  el.textContent = msg;
  if (isError) el.classList.add("error");
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${authToken}`,
      ...(options.headers || {}),
    },
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

async function loginAs(token) {
  const res = await fetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token }),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Login failed");
  authToken = data.token;
  currentUser = data.user;
}

/* animated numbers */
function setKpi(id, value, { suffix = "", decimals = 0, color = null } = {}) {
  const el = $(id);
  if (color !== null) el.style.color = color;
  if (typeof value !== "number" || Number.isNaN(value)) {
    el.textContent = value ?? "-";
    kpiState[id] = null;
    return;
  }
  const from = typeof kpiState[id] === "number" ? kpiState[id] : 0;
  kpiState[id] = value;
  if (from === value || reducedMotion) {
    el.textContent = `${value.toFixed(decimals)}${suffix}`;
    return;
  }
  const start = performance.now();
  const dur = 700;
  const ease = (t) => 1 - Math.pow(1 - t, 3);
  const tick = (now) => {
    const t = Math.min(1, (now - start) / dur);
    el.textContent = `${(from + (value - from) * ease(t)).toFixed(decimals)}${suffix}`;
    if (t < 1) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
  el.classList.remove("flash");
  void el.offsetWidth;
  el.classList.add("flash");
}

/* ---------- zoom ---------- */
function applyZoom(z, fromUser = false) {
  zoom = Math.max(0.5, Math.min(1.6, z));
  if (fromUser) userZoomed = true;
  const vp = $("hallViewport");
  vp.style.setProperty("--z", zoom);
  $("floorPlan").style.setProperty("--z", zoom);
  $("hallSizer").style.width = `${HALL_W * zoom}px`;
  $("hallSizer").style.height = `${HALL_H * zoom}px`;
  $("zoomLabel").textContent = `${Math.round(zoom * 100)}%`;
  $("floorPlan").classList.toggle("show-nums", zoom >= 0.95);
}

function fitZoom() {
  const w = $("hallViewport").clientWidth - 2;
  applyZoom(Math.min(1.1, w / HALL_W));
  userZoomed = false;
}

$("zoomIn").addEventListener("click", () => applyZoom(zoom + 0.15, true));
$("zoomOut").addEventListener("click", () => applyZoom(zoom - 0.15, true));
$("zoomFit").addEventListener("click", fitZoom);
let resizeTimer = null;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { if (!userZoomed) fitZoom(); }, 120);
});

/* ---------- seat map ---------- */
function tableNumber(tbl) {
  return tbl.name.replace(/^Table\s*/i, "");
}

function seatInfo(g) {
  if (!g) return "Empty seat";
  const bits = [];
  if (g.uses_wheelchair) bits.push("wheelchair");
  if (g.needs_draught_free) bits.push("draught-sensitive");
  if (g.rsvp_wave === "late") bits.push("late RSVP");
  bits.push(g.category);
  return bits.join(", ");
}

/* Lay out one table's chairs around the ring. A wheelchair guest takes a wider seat
   that also uses the table's clearance slots, so the ring always shows true capacity. */
function buildSeatList(tbl, sum, guestMap) {
  const guests = tbl.available ? sum.guest_ids.map((id) => guestMap.get(id)).filter(Boolean) : [];
  const wc = guests.filter((g) => g.uses_wheelchair);
  const reg = guests.filter((g) => !g.uses_wheelchair);
  const slots = Math.max(tbl.capacity, 1);
  const slotDeg = 360 / slots;
  const penalty = tbl.wheelchair_seat_penalty;
  const seats = [];
  let cursor = 0;
  const place = (g, span, kind) => {
    const mid = (cursor + (span - 1) / 2) * slotDeg;
    cursor += span;
    seats.push({ g, kind, angle: mid, n: seats.length + 1 });
  };
  wc.forEach((g) => place(g, 1 + penalty, "wc"));
  reg.forEach((g) => place(g, 1, "reg"));
  while (cursor < slots) place(null, 1, tbl.available ? "empty" : "blocked");
  return seats;
}

function seatClass(s) {
  if (s.kind === "blocked") return "seat blocked";
  if (s.kind === "empty") return "seat empty";
  const cls = ["seat"];
  if (s.kind === "wc") cls.push("wc");
  if (s.g && s.g.rsvp_wave === "late") cls.push("late");
  else if (s.g && s.g.needs_draught_free) cls.push("elder");
  return cls.join(" ");
}

function renderSeatsHtml(seats, arrivedSet, tIndex, arriveDelay) {
  return seats
    .map((s) => {
      const arrived = s.g && arrivedSet.has(s.g.id);
      const cls = seatClass(s) + (arrived ? " arrive" : "");
      const inner = s.kind === "wc" ? SVG_WC : `<span class="n">${s.n}</span>`;
      const who = s.g ? s.g.name : s.kind === "blocked" ? "Out of use" : "Empty";
      return `<div class="${cls}" style="--a:${s.angle.toFixed(2)}deg;--si:${s.n};--arrive-delay:${arriveDelay}ms" data-seat="${s.n}" data-who="${escapeHtml(who)}" data-info="${escapeHtml(seatInfo(s.g))}" data-kind="${s.kind}"><div class="seat-body">${inner}</div></div>`;
    })
    .join("");
}

function tableTags(tbl, sum, guestMap) {
  const tags = [`<span class="tag warmth">Warmth ${tbl.warmth_score}</span>`];
  if (sum.guest_ids.some((gid) => guestMap.get(gid)?.category === "grandparent")) tags.push('<span class="tag gp">Grandparents</span>');
  if (!tbl.available) tags.push('<span class="tag inc">Out of use</span>');
  else if (tbl.incident === "heater_failed") tags.push('<span class="tag inc">Heater failed</span>');
  else if (tbl.incident === "draught") tags.push('<span class="tag inc">Draught</span>');
  else if (tbl.near_draught) tags.push('<span class="tag draught">Draught</span>');
  return tags.join("");
}

function buildHall() {
  const hall = $("floorPlan");
  hall.innerHTML = `
    <div class="stage-wash"></div>
    <div class="stage">Mandap and hearth heaters</div>
    <div class="edge left">Windows</div>
    <div class="edge right">Windows</div>
    <div class="entrance">Main entrance - draught zone</div>`;
  tableEls.clear();
  currentEvent.tables.forEach((tbl, idx) => {
    const node = document.createElement("div");
    node.className = `tnode zone-${tbl.zone}`;
    node.dataset.id = tbl.id;
    node.style.left = `${(tbl.x / 100) * HALL_W}px`;
    node.style.top = `${(tbl.y / 100) * HALL_H}px`;
    node.style.setProperty("--ti", idx);
    node.innerHTML = `
      <div class="tinner">
        <div class="tring">
          <div class="fx"></div>
          <div class="seats"></div>
          <div class="ttop"><div class="tnum"></div><div class="tcount"></div></div>
        </div>
        <div class="ttags"></div>
      </div>`;
    node.addEventListener("click", () => selectTable(tbl.id));
    hall.appendChild(node);
    tableEls.set(tbl.id, node);
  });
}

function tableCenter(tbl) {
  return { x: (tbl.x / 100) * HALL_W, y: (tbl.y / 100) * HALL_H };
}

function movedGuests(newAssign) {
  if (!prevAssignments) return [];
  const moved = [];
  for (const [gid, tid] of Object.entries(newAssign)) {
    const old = prevAssignments[gid];
    if (old && old !== tid) moved.push({ gid, from: old, to: tid });
  }
  return moved;
}

function flyGuests(moved, tableMap) {
  if (reducedMotion || moved.length === 0) return 0;
  const hall = $("floorPlan");
  const shown = moved.slice(0, 40);
  shown.forEach((m, i) => {
    const a = tableMap.get(m.from);
    const b = tableMap.get(m.to);
    if (!a || !b) return;
    const p = tableCenter(a);
    const q = tableCenter(b);
    const dot = document.createElement("div");
    dot.className = "flyer";
    hall.appendChild(dot);
    const midX = (p.x + q.x) / 2;
    const midY = Math.min(p.y, q.y) - 50 - Math.min(80, Math.abs(p.x - q.x) * 0.12);
    const anim = dot.animate(
      [
        { transform: `translate(${p.x}px, ${p.y}px) scale(0.4)`, opacity: 0 },
        { transform: `translate(${p.x}px, ${p.y - 20}px) scale(1.2)`, opacity: 1, offset: 0.15 },
        { transform: `translate(${midX}px, ${midY}px) scale(1.4)`, opacity: 1, offset: 0.55 },
        { transform: `translate(${q.x}px, ${q.y}px) scale(0.5)`, opacity: 0.2 },
      ],
      { duration: 950, delay: i * 45, easing: "cubic-bezier(0.45, 0, 0.2, 1)", fill: "both" }
    );
    anim.onfinish = () => dot.remove();
  });
  return Math.min(950 + shown.length * 45, 1800);
}

function updateHall(intro) {
  const guestMap = new Map(currentEvent.guests.map((g) => [g.id, g]));
  const summaryMap = new Map(currentExplanation.table_summaries.map((s) => [s.table_id, s]));
  const tableMap = new Map(currentEvent.tables.map((t) => [t.id, t]));

  const moved = movedGuests(currentPlan.assignments);
  const arrivedByTable = new Map();
  moved.forEach((m) => {
    if (!arrivedByTable.has(m.to)) arrivedByTable.set(m.to, new Set());
    arrivedByTable.get(m.to).add(m.gid);
  });
  const addedSet = new Set(currentPlan.diff ? currentPlan.diff.added_guests : []);
  addedSet.forEach((gid) => {
    const tid = currentPlan.assignments[gid];
    if (!tid) return;
    if (!arrivedByTable.has(tid)) arrivedByTable.set(tid, new Set());
    arrivedByTable.get(tid).add(gid);
  });

  const changedTables = new Set();
  moved.forEach((m) => { changedTables.add(m.from); changedTables.add(m.to); });
  addedSet.forEach((gid) => { const t = currentPlan.assignments[gid]; if (t) changedTables.add(t); });
  if (currentPlan.diff) {
    currentPlan.diff.moved_guests.forEach((m) => {
      const t = currentEvent.tables.find((x) => x.name === m.to_table || x.name === m.from_table);
      if (t) changedTables.add(t.id);
    });
  }

  const flightMs = intro ? 0 : flyGuests(moved, tableMap);
  const arriveDelay = Math.max(0, flightMs - 350);

  currentEvent.tables.forEach((tbl, idx) => {
    const node = tableEls.get(tbl.id);
    const sum = summaryMap.get(tbl.id);
    if (!node || !sum) return;

    node.className = `tnode zone-${tbl.zone}`;
    if (tbl.incident !== "none") node.classList.add("incident-table", tbl.incident);
    if (!tbl.available) node.classList.add("out-of-use");
    if (selectedTableId === tbl.id) node.classList.add("selected");
    if (changedTables.has(tbl.id) && !intro) {
      // restart the ripple animation
      node.classList.remove("changed");
      void node.offsetWidth;
    }
    if (changedTables.has(tbl.id)) node.classList.add("changed");

    const eff = sum.effective_capacity;
    node.querySelector(".tnum").textContent = tableNumber(tbl);
    node.querySelector(".tcount").textContent = tbl.available ? `${sum.guest_count}/${eff}` : "closed";
    node.querySelector(".ttags").innerHTML = tableTags(tbl, sum, guestMap);

    const seats = buildSeatList(tbl, sum, guestMap);
    const sig = seats.map((s) => `${s.kind}:${s.g ? s.g.id : "-"}`).join("|") + `|${tbl.incident}|${tbl.available}`;
    if (node.dataset.sig !== sig) {
      node.dataset.sig = sig;
      const arrived = arrivedByTable.get(tbl.id) || new Set();
      node.querySelector(".seats").innerHTML = renderSeatsHtml(seats, intro ? new Set() : arrived, idx, arriveDelay);
    }
    node.dataset.seats = JSON.stringify(seats.map((s) => ({ n: s.n, kind: s.kind, gid: s.g ? s.g.id : null })));
  });

  prevAssignments = { ...currentPlan.assignments };
}

function selectTable(tableId) {
  selectedTableId = tableId;
  tableEls.forEach((node, id) => node.classList.toggle("selected", id === tableId));
  inspectTable(tableId, true);
}

/* ---------- inspector ---------- */
function canReportIncident() {
  return currentUser && (currentUser.role === "WeddingPlanner" || currentUser.role === "Coordinator");
}

function inspectTable(tableId, animate = false) {
  const tbl = currentEvent.tables.find((t) => t.id === tableId);
  const sum = currentExplanation.table_summaries.find((s) => s.table_id === tableId);
  const inspector = $("tableInspector");
  if (!tbl || !sum) return;
  const guestMap = new Map(currentEvent.guests.map((g) => [g.id, g]));
  const seats = buildSeatList(tbl, sum, guestMap);

  const rows = seats
    .map((s, i) => {
      if (s.kind === "blocked") return "";
      const cls = s.kind === "empty" ? "empty" : s.kind === "wc" ? "wc" : s.g.rsvp_wave === "late" ? "late" : s.g.needs_draught_free ? "elder" : "";
      const label = s.kind === "wc" ? SVG_WC : s.n;
      const who = s.g ? `${escapeHtml(s.g.name)} <em>${escapeHtml(seatInfo(s.g))}</em>` : "<em>Empty seat</em>";
      return `<li style="--i:${i}"><span class="sn ${cls}">${label}</span><span class="who">${who}</span></li>`;
    })
    .join("");

  const incidentLine =
    tbl.incident !== "none"
      ? `<div class="incident-note">Incident: <strong>${escapeHtml(tbl.incident.replace(/_/g, " "))}</strong>${tbl.incident_note ? " - " + escapeHtml(tbl.incident_note) : ""}</div>`
      : "";

  inspector.innerHTML = `
    <div class="insp-head"><strong>${escapeHtml(tbl.name)}</strong><span class="insp-zone">${escapeHtml(tbl.zone.replace(/_/g, " "))}</span></div>
    <div class="stat-row">
      <div class="stat"><b>${sum.guest_count}/${sum.effective_capacity}</b><span>Seats taken</span></div>
      <div class="stat"><b>${sum.wheelchair_used}/${tbl.wheelchair_spots}</b><span>Wheelchair</span></div>
      <div class="stat"><b>${tbl.warmth_score}/10</b><span>${tbl.near_draught ? "Warmth, draughty" : "Warmth"}</span></div>
    </div>
    <ul class="seat-list">${rows || "<li><span class='who'><em>No seats available</em></span></li>"}</ul>
    ${incidentLine}
    ${canReportIncident() ? incidentPanelHtml(tbl) : ""}`;
  wireIncidentPanel(tbl);

  if (animate) {
    inspector.classList.remove("swap");
    void inspector.offsetWidth;
    inspector.classList.add("swap");
    const card = $("inspectorCard");
    card.classList.remove("pop");
    void card.offsetWidth;
    card.classList.add("pop");
  }
}

function incidentPanelHtml(tbl) {
  return `
    <div class="incident-panel">
      <div class="incident-title">Day-of incident</div>
      <input type="text" id="incidentNote" maxlength="200" placeholder="Optional note, e.g. heater tripped" value="${escapeHtml(incidentDraft.note)}" />
      <label class="chk"><input type="checkbox" id="incidentPreview" ${incidentDraft.preview ? "checked" : ""} /> Preview only (what-if, nothing saved)</label>
      <div class="incident-buttons">
        <button class="btn btn-primary" data-incident="heater_failed">Heater failed</button>
        <button class="btn btn-primary" data-incident="draught">Draught</button>
        <button class="btn btn-primary" data-incident="out_of_use">Out of use</button>
        <button class="btn btn-outline" data-incident="none" ${tbl.incident === "none" ? "disabled" : ""}>Restore</button>
      </div>
    </div>`;
}

function wireIncidentPanel(tbl) {
  const note = $("incidentNote");
  const prev = $("incidentPreview");
  if (note) note.addEventListener("input", () => (incidentDraft.note = note.value));
  if (prev) prev.addEventListener("change", () => (incidentDraft.preview = prev.checked));
  document.querySelectorAll("#tableInspector [data-incident]").forEach((btn) => {
    btn.addEventListener("click", () => reportIncident(tbl.id, btn.dataset.incident));
  });
}

async function reportIncident(tableId, incident) {
  try {
    const data = await apiFetch(`/api/events/${EVENT_ID}/tables/${tableId}/incident`, {
      method: "POST",
      body: JSON.stringify({ incident, note: incidentDraft.note, preview: incidentDraft.preview }),
    });
    renderAll(data);
    const moved = data.plan.diff ? data.plan.diff.displaced_count : 0;
    showStatus(`${incidentDraft.preview ? "[Preview, not saved] " : ""}${data.plan.diff?.reason || "Incident applied"}: ${moved} guest(s) moved.`);
  } catch (err) {
    showStatus(err.message, true);
  }
}

/* ---------- panels ---------- */
function renderHighlights() {
  $("highlightsList").innerHTML = currentExplanation.highlights.map((h, i) => `<li style="--i:${i}">${escapeHtml(h)}</li>`).join("");

  $("feudList").innerHTML = currentExplanation.feud_checks
    .slice(0, 2)
    .map((f) => `<div>${f.separated ? "OK" : "CONFLICT"} - <strong>${escapeHtml(f.reason)}:</strong> ${escapeHtml(f.placements.join(" | "))}</div>`)
    .join("");

  const diffDiv = $("diffList");
  const diff = currentPlan.diff;
  if (diff && diff.moved_guests.length > 0) {
    const rows = diff.moved_guests
      .map((m, i) => `<li style="--i:${i}">${escapeHtml(m.guest_name)}: ${escapeHtml(m.from_table)} to ${escapeHtml(m.to_table)}</li>`)
      .join("");
    const why = diff.reason ? ` - ${escapeHtml(diff.reason)}` : "";
    diffDiv.innerHTML = `<strong>Moved guests (${diff.displaced_count})${why}:</strong><ul>${rows}</ul>`;
  } else if (diff && diff.reason) {
    diffDiv.innerHTML = `<strong>Incident:</strong> ${escapeHtml(diff.reason)} - 0 guests moved.`;
  } else if (diff) {
    diffDiv.innerHTML = `<strong>RSVP change:</strong> Added ${diff.added_guests.length} guest(s) with 0 existing guests displaced.`;
  } else {
    diffDiv.innerHTML = "";
  }
}

function renderFamilyOnlyView(familyData) {
  $("hallViewport").classList.add("hidden");
  document.querySelector(".hall-toolbar").classList.add("hidden");
  document.querySelector(".zone-legend").classList.add("hidden");
  const fv = $("familyView");
  fv.classList.remove("hidden");
  $("eventName").textContent = familyData.event_name;
  $("eventBadge").textContent = `Family view - ${familyData.family_id}`;
  setKpi("kpiGuests", familyData.seats.length);
  setKpi("kpiViolations", familyData.plan_valid ? 0 : "!");
  setKpi("kpiTime", "-");
  setKpi("kpiGap", "-");
  setKpi("kpiDisplaced", "-");
  fv.innerHTML = `
    <h3>Your family seating (${escapeHtml(familyData.family_id)})</h3>
    <p>Cedar policy restricts FamilyHead accounts to their own family's table assignment. The full guest list and feud constraints are hidden.</p>
    ${familyData.seats
      .map(
        (s, i) => `<div class="family-seat" style="--i:${i}"><strong>${escapeHtml(s.name)}</strong><span>${escapeHtml(s.table_name)} - ${escapeHtml(String(s.zone || "").replace(/_/g, " "))}, warmth ${s.warmth_score}/10, ${s.near_draught ? "near draught" : "draught-free"}</span></div>`
      )
      .join("")}`;
  $("tableInspector").textContent = "Family view active. The full hall inspector is hidden by Cedar policy.";
  $("highlightsList").innerHTML = "<li style='--i:0'>Scoped through /api/my-family and the Cedar FamilyHead policy.</li>";
  $("feudList").innerHTML = "";
  $("diffList").innerHTML = "";
}

function showHall() {
  $("hallViewport").classList.remove("hidden");
  document.querySelector(".hall-toolbar").classList.remove("hidden");
  document.querySelector(".zone-legend").classList.remove("hidden");
  $("familyView").classList.add("hidden");
}

function renderAll(payload) {
  if (payload.event) currentEvent = payload.event;
  if (payload.plan) currentPlan = payload.plan;
  if (payload.explanation) currentExplanation = payload.explanation;
  showHall();

  const key = `${currentEvent.id}:${currentEvent.tables.length}`;
  const intro = key !== builtEventKey || !tableEls.size;
  if (intro) {
    builtEventKey = key;
    prevAssignments = null;
    buildHall();
    const hall = $("floorPlan");
    hall.classList.add("intro");
    setTimeout(() => hall.classList.remove("intro"), 2600);
  }
  if (!userZoomed) fitZoom();

  $("eventName").textContent = currentEvent.name;
  const badge = $("eventBadge");
  badge.textContent = `Revision ${currentPlan.revision}`;
  badge.classList.remove("bump");
  void badge.offsetWidth;
  badge.classList.add("bump");

  const hardCount = currentExplanation.hard_violations.length;
  setKpi("kpiGuests", currentEvent.guests.length);
  setKpi("kpiViolations", hardCount, { color: hardCount === 0 ? "#1ea83c" : "#d9304f" });
  setKpi("kpiTime", Number(currentPlan.solve_time_ms), { suffix: " ms", decimals: currentPlan.solve_time_ms < 10 ? 1 : 0 });
  setKpi("kpiGap", currentPlan.gap_pct == null ? "-" : Number(currentPlan.gap_pct), { suffix: currentPlan.gap_pct == null ? "" : "%", decimals: 2 });
  setKpi("kpiDisplaced", currentPlan.diff ? currentPlan.diff.displaced_count : 0);

  updateHall(intro);
  renderHighlights();
  if (selectedTableId) inspectTable(selectedTableId);
}

async function loadActiveView() {
  if (currentUser && currentUser.role === "FamilyHead") {
    const fam = await apiFetch(`/api/my-family?event_id=${EVENT_ID}`);
    renderFamilyOnlyView(fam);
    showStatus(`Signed in as ${currentUser.label}`);
  } else {
    const data = await apiFetch(`/api/events/${EVENT_ID}`);
    renderAll(data);
  }
}

/* ---------- tooltip ---------- */
const tip = $("seatTip");
$("floorPlan").addEventListener("mouseover", (e) => {
  const seat = e.target.closest(".seat");
  if (!seat) return;
  const table = seat.closest(".tnode");
  const tblName = table ? `Table ${table.querySelector(".tnum").textContent}` : "";
  tip.innerHTML = `<strong>${escapeHtml(seat.dataset.who)}</strong><span>${escapeHtml(tblName)}, seat ${escapeHtml(seat.dataset.seat)} - ${escapeHtml(seat.dataset.info)}</span>`;
  tip.classList.add("show");
});
$("floorPlan").addEventListener("mousemove", (e) => {
  tip.style.left = `${e.clientX}px`;
  tip.style.top = `${e.clientY}px`;
});
$("floorPlan").addEventListener("mouseout", (e) => {
  if (e.target.closest(".seat")) tip.classList.remove("show");
});

/* button sheen follows the pointer */
document.addEventListener("pointermove", (e) => {
  const btn = e.target.closest && e.target.closest(".btn");
  if (!btn) return;
  const r = btn.getBoundingClientRect();
  btn.style.setProperty("--mx", `${((e.clientX - r.left) / r.width) * 100}%`);
  btn.style.setProperty("--my", `${((e.clientY - r.top) / r.height) * 100}%`);
});

/* ---------- actions ---------- */
$("tokenSelect").addEventListener("change", async (e) => {
  try {
    await loginAs(e.target.value);
    selectedTableId = null;
    await loadActiveView();
  } catch (err) {
    showStatus(err.message, true);
  }
});

$("btnGenerate").addEventListener("click", async () => {
  try {
    const data = await apiFetch("/api/events/generate", {
      method: "POST",
      body: JSON.stringify({ event_id: EVENT_ID, guest_count: 400 }),
    });
    prevAssignments = null;
    builtEventKey = ""; // replay the entrance animation on a fresh event
    renderAll(data);
    showStatus("Generated a fresh 400-guest winter wedding and solved the seating plan (CP-SAT).");
  } catch (err) {
    showStatus(err.message, true);
  }
});

$("btnSolve").addEventListener("click", async () => {
  try {
    const data = await apiFetch(`/api/events/${EVENT_ID}/solve?solver=cpsat`, { method: "POST" });
    renderAll(data);
    showStatus("Re-ran CP-SAT optimization.");
  } catch (err) {
    showStatus(err.message, true);
  }
});

$("rsvpForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const payload = {
      family_name: $("rsvpFamily").value.trim() || "Chopra",
      family_size: Number($("rsvpSize").value),
      wheelchair_count: Number($("rsvpWc").value),
      include_draught_free_elder: $("rsvpElder").checked,
      separate_from_uncle: $("rsvpUncle").checked,
    };
    const data = await apiFetch(`/api/events/${EVENT_ID}/rsvp`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    renderAll(data);
    showStatus(`Seated ${payload.family_name} family (+${payload.family_size}) with ${data.plan.diff.displaced_count} displaced guest(s).`);
  } catch (err) {
    showStatus(err.message, true);
  }
});

(async function init() {
  try {
    applyZoom(0.9);
    await loginAs($("tokenSelect").value);
    await loadActiveView();
  } catch (err) {
    showStatus(err.message, true);
  }
})();
