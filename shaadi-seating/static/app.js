const EVENT_ID = "winter-shaadi-2026";
let authToken = "planner-token";
let currentUser = null;
let currentEvent = null;
let currentPlan = null;
let currentExplanation = null;
let selectedTableId = null;

function showStatus(msg, isError = false) {
  const el = document.getElementById("statusBanner");
  el.textContent = msg;
  el.classList.remove("hidden", "error");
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
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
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

function renderFamilyOnlyView(familyData) {
  document.getElementById("eventBadge").textContent = `${familyData.event_name} • Family View (${familyData.family_id})`;
  document.getElementById("kpiGuests").textContent = familyData.seats.length;
  document.getElementById("kpiViolations").textContent = familyData.plan_valid ? "0" : "!";
  document.getElementById("kpiTime").textContent = "—";
  document.getElementById("kpiDisplaced").textContent = "—";

  const container = document.getElementById("floorPlan");
  container.innerHTML = `
    <div style="padding:1.5rem;">
      <h3>Your Family Seating (${familyData.family_id})</h3>
      <p style="color:#94a3b8;font-size:0.85rem;">
        Cedar policy restricts FamilyHead accounts to their own family's table assignment.
        Full guest list and feud constraints are hidden.
      </p>
      <ul>
        ${familyData.seats
          .map(
            (s) =>
              `<li style="margin:0.4rem 0;"><strong>${s.name}</strong> → <strong>${s.table_name}</strong> (${s.zone}, warmth ${s.warmth_score}/10, ${s.near_draught ? "near draught" : "draught-free"})</li>`
          )
          .join("")}
      </ul>
    </div>
  `;
  document.getElementById("tableInspector").textContent = "Family view active — full hall inspector hidden by Cedar policy.";
  document.getElementById("highlightsList").innerHTML = "<li>Scoped via /api/my-family + Cedar FamilyHead policy.</li>";
  document.getElementById("feudList").innerHTML = "";
  document.getElementById("diffList").innerHTML = "";
}

function renderAll(payload) {
  if (payload.event) currentEvent = payload.event;
  if (payload.plan) currentPlan = payload.plan;
  if (payload.explanation) currentExplanation = payload.explanation;

  const badge = document.getElementById("eventBadge");
  badge.textContent = `${currentEvent.name} • Rev ${currentPlan.revision}`;

  document.getElementById("kpiGuests").textContent = currentEvent.guests.length;
  const hardCount = currentExplanation.hard_violations.length;
  const violEl = document.getElementById("kpiViolations");
  violEl.textContent = hardCount;
  violEl.style.color = hardCount === 0 ? "#34d399" : "#f43f5e";

  document.getElementById("kpiTime").textContent = `${currentPlan.solve_time_ms} ms`;
  document.getElementById("kpiDisplaced").textContent = currentPlan.diff ? currentPlan.diff.displaced_count : 0;

  renderFloorPlan();
  renderHighlights();
  if (selectedTableId) inspectTable(selectedTableId);
}

function renderFloorPlan() {
  const container = document.getElementById("floorPlan");
  container.innerHTML = "";

  const changedTables = new Set();
  if (currentPlan.diff) {
    const addedSet = new Set(currentPlan.diff.added_guests);
    for (const [gid, tid] of Object.entries(currentPlan.assignments)) {
      if (addedSet.has(gid)) changedTables.add(tid);
    }
    for (const m of currentPlan.diff.moved_guests) {
      const t = currentEvent.tables.find((x) => x.name === m.to_table || x.name === m.from_table);
      if (t) changedTables.add(t.id);
    }
  }

  const summaryMap = new Map(currentExplanation.table_summaries.map((s) => [s.table_id, s]));
  const guestMap = new Map(currentEvent.guests.map((g) => [g.id, g]));

  for (const tbl of currentEvent.tables) {
    const sum = summaryMap.get(tbl.id);
    const node = document.createElement("div");
    node.className = `table-node zone-${tbl.zone}`;
    if (changedTables.has(tbl.id)) node.classList.add("changed-table");
    if (selectedTableId === tbl.id) node.classList.add("selected");
    node.style.left = `${tbl.x}%`;
    node.style.top = `${tbl.y}%`;

    const hasGp = sum.guest_ids.some((gid) => guestMap.get(gid)?.category === "grandparent");
    const wcTag = sum.wheelchair_used > 0 ? ` ♿${sum.wheelchair_used}` : "";
    const gpTag = hasGp ? " 👵" : "";
    const draughtTag = tbl.near_draught ? " ❄️" : "";

    node.innerHTML = `
      <div class="table-title">${tbl.name}${gpTag}${draughtTag}</div>
      <div class="table-meta">${sum.guest_count}/${sum.effective_capacity} • 🔥${tbl.warmth_score}${wcTag}</div>
    `;
    node.addEventListener("click", () => {
      selectedTableId = tbl.id;
      renderFloorPlan();
      inspectTable(tbl.id);
    });
    container.appendChild(node);
  }
}

function inspectTable(tableId) {
  const tbl = currentEvent.tables.find((t) => t.id === tableId);
  const sum = currentExplanation.table_summaries.find((s) => s.table_id === tableId);
  const guestMap = new Map(currentEvent.guests.map((g) => [g.id, g]));
  const inspector = document.getElementById("tableInspector");
  if (!tbl || !sum) return;

  const pills = sum.guest_ids
    .map((gid) => {
      const g = guestMap.get(gid);
      if (!g) return "";
      const cls = g.rsvp_wave === "late" ? "late" : g.category === "grandparent" ? "gp" : "";
      const icons = `${g.uses_wheelchair ? " ♿" : ""}${g.needs_draught_free ? " 🔥" : ""}`;
      return `<span class="guest-pill ${cls}">${g.name}${icons}</span>`;
    })
    .join("");

  inspector.innerHTML = `
    <div><strong>${tbl.name}</strong> (${tbl.zone.replace("_", " ")})</div>
    <div>Warmth: <strong>${tbl.warmth_score}/10</strong> • Draught: <strong>${tbl.near_draught ? "Yes ❄️" : "No"}</strong></div>
    <div>Seats: <strong>${sum.guest_count}/${sum.effective_capacity}</strong> (Base ${tbl.capacity}, Wheelchairs ${sum.wheelchair_used}/${tbl.wheelchair_spots})</div>
    <div style="margin-top:0.45rem;">${pills || "<em>Empty table</em>"}</div>
  `;
}

function renderHighlights() {
  const ul = document.getElementById("highlightsList");
  ul.innerHTML = currentExplanation.highlights.map((h) => `<li>${h}</li>`).join("");

  const feudDiv = document.getElementById("feudList");
  const feuds = currentExplanation.feud_checks.slice(0, 2);
  feudDiv.innerHTML = feuds
    .map((f) => `<div>${f.separated ? "✅" : "❌"} <strong>${f.reason}:</strong> ${f.placements.join(" | ")}</div>`)
    .join("");

  const diffDiv = document.getElementById("diffList");
  if (currentPlan.diff && currentPlan.diff.moved_guests.length > 0) {
    const rows = currentPlan.diff.moved_guests
      .map((m) => `<li>${m.guest_name}: ${m.from_table} → ${m.to_table}</li>`)
      .join("");
    diffDiv.innerHTML = `<strong>Moved Guests (${currentPlan.diff.displaced_count}):</strong><ul>${rows}</ul>`;
  } else if (currentPlan.diff) {
    diffDiv.innerHTML = `<strong>RSVP Diff:</strong> Added ${currentPlan.diff.added_guests.length} guest(s) with 0 existing guests displaced.`;
  } else {
    diffDiv.innerHTML = "";
  }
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

document.getElementById("tokenSelect").addEventListener("change", async (e) => {
  try {
    await loginAs(e.target.value);
    await loadActiveView();
  } catch (err) {
    showStatus(err.message, true);
  }
});

document.getElementById("btnGenerate").addEventListener("click", async () => {
  try {
    const data = await apiFetch("/api/events/generate", {
      method: "POST",
      body: JSON.stringify({ event_id: EVENT_ID, guest_count: 400 }),
    });
    renderAll(data);
    showStatus("Generated fresh 400-guest winter wedding and solved seating plan (CP-SAT).");
  } catch (err) {
    showStatus(err.message, true);
  }
});

document.getElementById("btnSolve").addEventListener("click", async () => {
  try {
    const data = await apiFetch(`/api/events/${EVENT_ID}/solve?solver=cpsat`, { method: "POST" });
    renderAll(data);
    showStatus("Re-ran CP-SAT optimization.");
  } catch (err) {
    showStatus(err.message, true);
  }
});

document.getElementById("rsvpForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const payload = {
      family_name: document.getElementById("rsvpFamily").value.trim() || "Chopra",
      family_size: Number(document.getElementById("rsvpSize").value),
      wheelchair_count: Number(document.getElementById("rsvpWc").value),
      include_draught_free_elder: document.getElementById("rsvpElder").checked,
      separate_from_uncle: document.getElementById("rsvpUncle").checked,
    };
    const data = await apiFetch(`/api/events/${EVENT_ID}/rsvp`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    renderAll(data);
    showStatus(
      `Seated ${payload.family_name} family (+${payload.family_size}) with ${data.plan.diff.displaced_count} displaced guest(s).`
    );
  } catch (err) {
    showStatus(err.message, true);
  }
});

(async function init() {
  try {
    await loginAs(document.getElementById("tokenSelect").value);
    await loadActiveView();
  } catch (err) {
    showStatus(err.message, true);
  }
})();
