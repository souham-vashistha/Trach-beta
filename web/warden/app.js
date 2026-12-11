// Trach warden console: plain ES module, no build step, no network beyond the local API.
//
// One state object, one render per region. The server is the source of truth: every
// action calls the API and then reloads /api/state.

const STATUS_LABEL = { clear: "Clear", review: "Needs review", fragile: "Fragile" };
const FILTERS = [
  ["all", "All", (r) => true, "rooms"],
  ["review", "Needs review", (r) => r.flags.needs_review, "needs_review"],
  ["fragile", "Fragile", (r) => r.flags.fragile, "fragile"],
  ["triples", "Triples", (r) => r.capacity === 3, "triples"],
  ["locked", "Locked", (r) => r.flags.locked, "locked"],
];
const ACTION_LABEL = {
  run: "Ran placement", rerun: "Reran around locked rooms", apply_edit: "Changed the draft",
  lock: "Locked a room", unlock: "Unlocked a room", propose_swaps: "Looked for swaps",
  apply_swap: "Applied a swap", approve: "Approved the draft", approve_failed: "Approval checks failed",
  assign_room: "Assigned a room number",
};
const STYLE_LABEL = ["Raises things directly", "Tends to hint", "Tends to avoid raising issues"];
const HEAVY = 6; // burden increase that deserves a second look even when allowed

const S = {
  data: null, selected: null, card: null, filter: "all", query: "", tab: "room",
  edit: null, // { source, from, target: edit array, result, pinned, reason }
  swaps: { requesters: [], volunteers: [], proposals: null, chosen: new Set(), skipped: [] },
  busy: false,
};

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (ch) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
const fmt = (x) => (x == null ? "–" : Number(x).toFixed(1));
const signed = (x) => (x > 0 ? `+${fmt(x)}` : x < 0 ? `−${fmt(-x)}` : "0.0");

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { data });
  return data;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), 4200);
}

function banner(html, kind = "ok") {
  const b = $("#banner");
  b.innerHTML = html;
  b.hidden = !html;
  b.dataset.kind = kind;
  document.body.classList.toggle("has-banner", !!html);
}

async function busy(label, fn) {
  if (S.busy) return;
  S.busy = true;
  document.body.classList.add("busy");
  const buttons = [...document.querySelectorAll(".actions .btn:not(.btn-quiet)")];
  buttons.forEach((b) => { b.dataset.wasDisabled = b.disabled; b.disabled = true; });
  if (label) toast(label);
  try {
    return await fn();
  } catch (err) {
    toast(err.message);
  } finally {
    S.busy = false;
    document.body.classList.remove("busy");
    if (label && $("#toast").textContent === label) $("#toast").classList.remove("show");
    buttons.forEach((b) => { b.disabled = b.dataset.wasDisabled === "true"; });
    renderTop();
  }
}

// ---------------------------------------------------------------- data

async function refresh() {
  S.data = await api("/api/state");
  const ids = new Set(S.data.rooms.map((r) => r.room_id));
  if (S.selected && !ids.has(S.selected)) { S.selected = null; S.card = null; }
  if (S.selected) S.card = await api(`/api/room/${encodeURIComponent(S.selected)}`);
  render();
}

async function selectRoom(id) {
  S.selected = id;
  S.card = await api(`/api/room/${encodeURIComponent(id)}`);
  setTab("room");
  renderGrid();
  renderCard();
}

const frozen = () => !!S.data?.approval;
const roomOf = (sid) => S.data.rooms.find((r) => r.members.some((m) => m.id === sid));

// ---------------------------------------------------------------- render

function render() {
  renderTop();
  renderQueue();
  renderFilters();
  renderGrid();
  renderEditBar();
  if (S.tab === "room") renderCard(); else renderSwaps();
}

function renderTop() {
  const d = S.data;
  if (!d) return;
  $("#hostel-name").textContent = d.hostel.name;
  const sv = d.hostel.survey;
  const sizes = d.hostel.rooms_by_size;
  $("#hostel-sub").textContent = `${sizes["2"] || 0} doubles, ${sizes["3"] || 0} triples`;
  $("#t-survey").innerHTML = `${Math.round(sv.completion * 100)}%`;
  $("#t-survey").title = `${sv.submitted} of ${sv.invited} students submitted the survey`;
  const has = d.rooms.length > 0;
  $("#t-placed").innerHTML = has ? `${d.placed}<small> / ${d.hostel.students}</small>` : "–";
  $("#t-beds").textContent = d.hostel.beds;
  $("#t-exceptions").textContent = has ? d.exception_count : "–";
  $("#t-version").textContent = has ? `v${d.version}` : "none";
  if (!S.busy) {
    $("#btn-run").disabled = frozen();
    $("#btn-rerun").disabled = !has || frozen();
    $("#btn-approve").disabled = !has || frozen();
    $("#run-mode").disabled = frozen();
  }
  $("#btn-approve").textContent = frozen() ? "Approved" : "Approve…";
}

function renderQueue() {
  const el = $("#queue");
  const d = S.data;
  if (!d.rooms.length) {
    el.innerHTML = `<p class="empty">Run a placement to see who could not be placed.</p>`;
    return;
  }
  if (!d.exceptions.length) {
    el.innerHTML = `<p class="empty">Everyone is placed.</p>`;
    return;
  }
  el.innerHTML = d.exceptions.map((g) => `
    <section class="xgroup" aria-labelledby="xg-${esc(g.code.replace(/\W/g, ""))}">
      <h3 id="xg-${esc(g.code.replace(/\W/g, ""))}">${esc(g.label)}
        <span class="n">${g.students.length} ${g.students.length === 1 ? "student" : "students"}</span></h3>
      <p class="why">${esc(g.explanation)}</p>
      <div class="xaction"><b>What to do</b>${esc(g.action)}</div>
      <ul class="xlist">
        ${g.students.map((s) => `
          <li><span class="sid">${esc(s.id)}</span>
            ${frozen() ? "" : `<button class="btn btn-small" data-place="${esc(s.id)}"
              aria-label="Place ${esc(s.id)} manually">Place manually</button>`}</li>`).join("")}
      </ul>
    </section>`).join("");
}

function renderFilters() {
  const c = S.data.counts;
  $("#filters").innerHTML = FILTERS.map(([key, label, , count]) => `
    <button role="radio" data-filter="${key}" aria-checked="${S.filter === key}"
      tabindex="${S.filter === key ? 0 : -1}">${label}<span class="c">${c[count] ?? 0}</span></button>`).join("");
}

const LOCK_SVG = (locked) => `<svg viewBox="0 0 11 12" aria-hidden="true">
  <rect x="1" y="5" width="9" height="7" rx="1" fill="currentColor"/>
  <path d="M3 5V3.5a2.5 2.5 0 0 1 5 0${locked ? "V5" : "V3"}" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>`;

function visibleRooms() {
  const pred = FILTERS.find((f) => f[0] === S.filter)[2];
  const q = S.query.trim().toLowerCase();
  return S.data.rooms.filter((r) => pred(r) && (!q || r.room_id.toLowerCase().includes(q) ||
    (r.room_number || "").toLowerCase().includes(q) || r.members.some((m) => m.id.toLowerCase().includes(q))));
}

function tileHTML(r) {
  const e = S.edit;
  const f = r.flags;
  const target = e && e.target && (e.target[0] === "move" ? e.target[2] === r.room_id :
    r.members.some((m) => m.id === e.target[2]));
  const cls = ["tile", S.selected === r.room_id && !e ? "selected" : "",
    target && e.result ? (e.result.allowed ? "target-ok" : "target-no") : ""].join(" ");
  const member = (m) => {
    const label = `<span>${esc(m.id)}</span><span class="b" title="Burden">${fmt(m.burden)}</span>`;
    if (!e) return `<li>${label}</li>`;
    if (m.id === e.source) return `<li><button class="m source" aria-pressed="true" data-cancel>${label}</button></li>`;
    return `<li><button class="m" data-target-swap="${esc(m.id)}"
      aria-label="Swap ${esc(e.source)} with ${esc(m.id)}">${label}</button></li>`;
  };
  const free = Array.from({ length: r.free_beds }, () => e
    ? `<li><button class="m" data-target-move="${esc(r.room_id)}" aria-label="Move ${esc(e.source)} to the free bed in ${esc(r.room_id)}"><span class="free">Free bed</span></button></li>`
    : `<li><span class="free">Free bed</span></li>`).join("");
  const tags = [f.edited ? "Edited" : "", f.unknown_answers ? `${f.unknown_answers} unknown` : ""].filter(Boolean);
  const plate = r.room_number
    ? `${esc(r.room_number)}<small>${r.size === "triple" ? "Triple" : "Double"}</small>`
    : `${esc(r.room_id)}<small>No room yet</small>`;
  return `
    <div class="${cls}" data-room="${esc(r.room_id)}">
      <button class="plate ${r.room_number ? "" : "pending"}" data-select="${esc(r.room_id)}"
        aria-label="Room ${esc(r.room_id)}, ${r.size}, ${STATUS_LABEL[f.status]}${f.locked ? ", locked" : ""}"
        aria-current="${S.selected === r.room_id}">${plate}</button>
      <ul class="members">${r.members.map(member).join("")}${free}</ul>
      <div class="tile-foot">
        <span><span class="status ${f.status}">${STATUS_LABEL[f.status]}</span>
          ${tags.length ? `<span class="tags">&nbsp;${tags.map(esc).join(", ")}</span>` : ""}</span>
        <button class="lock" data-lock="${esc(r.room_id)}" aria-pressed="${f.locked}" ${frozen() ? "disabled" : ""}
          aria-label="${f.locked ? "Unlock" : "Lock"} room ${esc(r.room_id)}">${LOCK_SVG(f.locked)}${f.locked ? "Locked" : "Lock"}</button>
      </div>
    </div>`;
}

function renderGrid() {
  const el = $("#grid");
  if (!S.data.rooms.length) {
    el.innerHTML = `<div class="none"><h3>No draft yet</h3>
      <p>Run a placement to group students into rooms. It takes a few seconds.</p></div>`;
    return;
  }
  const rooms = visibleRooms();
  if (!rooms.length) {
    el.innerHTML = `<p class="none">No rooms match this filter.</p>`;
    return;
  }
  const triples = rooms.filter((r) => r.capacity === 3);
  const doubles = rooms.filter((r) => r.capacity !== 3);
  const section = (title, list) => list.length
    ? `<h3 class="section">${title} <span class="hint">(${list.length})</span></h3>${list.map(tileHTML).join("")}` : "";
  el.innerHTML = section("Triples", triples) + section("Doubles", doubles);
}

// ---------------------------------------------------------------- room card

function listBlock(title, items, emptyText) {
  return `<section class="block"><h3>${title}</h3>${items.length
    ? `<ul>${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`
    : `<p class="none">${emptyText}</p>`}</section>`;
}

function renderCard() {
  const el = $("#pane-room");
  const r = S.card;
  if (!r) {
    el.innerHTML = `<div class="placeholder"><h3>No room selected</h3>
      <p>Choose a room to see how its students fit, what they agreed to, and where to look first.</p></div>`;
    return;
  }
  const f = r.flags;
  const c = r.card;
  const maxB = Math.max(6, ...r.members.map((m) => m.burden));
  const notes = [];
  if (f.review) notes.push(`<b>Unknown answers.</b> This room only works if ${f.unknown_answers} missing answer(s) turn out benign. Chase them before move-in.`);
  if (f.high_burden) notes.push(`<b>Heavy compromise.</b> One student carries ${fmt(r.max_burden)} units of compromise. Check that the commitments below are realistic.`);
  if (f.two_against_one) notes.push(`<b>Two against one.</b> Two similar students and a more distant third.`);
  const callouts = [
    notes.length ? `<div class="callout review">${notes.join("<br>")}</div>` : "",
    f.fragile ? `<div class="callout fragile"><b>Fragile.</b> Fails in ${Math.round(f.fragility * 100)}% of plausible
      readings of these answers (small misreports, a broken commitment). Confirm the commitments at move-in.</div>` : "",
  ].join("");
  const canEdit = !frozen() && !f.locked;
  const freeSameSize = S.data.free_rooms.filter((x) => x.capacity >= r.members.length)
    .sort((x, y) => (x.capacity !== r.members.length) - (y.capacity !== r.members.length)).map((x) => x.room_id);
  el.innerHTML = `
    <div class="card-head">
      <div class="plate ${r.room_number ? "" : "pending"}">${esc(r.room_number || r.room_id)}<small>${r.size === "triple" ? "Triple" : "Double"}</small></div>
      <div class="meta">
        <h2 class="visually-hidden">Room ${esc(r.room_id)}</h2>
        <p>${r.members.length} of ${r.capacity} beds filled${f.edited ? ", edited by you" : ""}</p>
        <span class="status ${f.status}">${STATUS_LABEL[f.status]}</span>
        <p>Check-in: ${c.early_check_in === "standard" ? "standard schedule" : "prioritise in week 2"}</p>
      </div>
      <button class="lock" data-lock="${esc(r.room_id)}" aria-pressed="${f.locked}" ${frozen() ? "disabled" : ""}
        aria-label="${f.locked ? "Unlock" : "Lock"} room ${esc(r.room_id)}">${LOCK_SVG(f.locked)}${f.locked ? "Locked" : "Lock"}</button>
    </div>
    ${!r.room_number && !frozen() ? `<div class="assign"><label for="assign-sel">Assign a room</label>
      <select id="assign-sel">${freeSameSize.map((x) => `<option>${esc(x)}</option>`).join("")}</select>
      <button class="btn btn-small" data-assign="${esc(r.room_id)}">Assign</button></div>` : ""}
    ${callouts}
    <section class="block"><h3>Students</h3>
      <ul class="people">${r.members.map((m) => `
        <li><span class="sid">${esc(m.id)}</span>
          <span class="style">${STYLE_LABEL[m.raises_issues]}</span>
          <span class="act">
            <span class="burdenbar" title="Compromise this student carries">
              <span class="bar"><i style="width:${Math.min(100, (m.burden / maxB) * 100)}%"></i></span>${fmt(m.burden)}
              ${m.since_run ? `<span class="hint">(${signed(m.since_run)} since run)</span>` : ""}</span>
            ${canEdit ? `<button class="btn btn-small" data-edit="${esc(m.id)}">Move or swap</button>` : ""}
          </span></li>`).join("")}
      </ul>
      <p class="hint">Burden is the compromise each student carries, in rule units: 0 means nothing changes for them.</p>
    </section>
    <section class="block"><h3>Already aligned</h3>${c.aligned.length
      ? `<div class="chips">${c.aligned.map((x) => `<span class="chip">${esc(x)}</span>`).join("")}</div>`
      : `<p class="none">No topic where everyone already agrees.</p>`}</section>
    ${listBlock("Commitments", c.commitments, "Nobody needs to change a habit.")}
    ${listBlock("Adapts", c.adaptations, "Nobody accepts a less-preferred norm.")}
    ${listBlock("Talk about first", c.talk_about_first, "Nothing to raise first.")}
    <section class="block agreement"><h3>Agreement draft for the students</h3>
      <ol>${r.agreement.map((x) => `<li>${esc(x)}</li>`).join("")}</ol></section>
    <p class="disclaimer">${esc(c.note)} The students never see each other's answers, only the agreed norms.</p>`;
}

// ---------------------------------------------------------------- editing

function startEdit(sid) {
  if (frozen()) return;
  const room = roomOf(sid);
  S.edit = { source: sid, from: room ? room.room_id : null, target: null, result: null, pinned: false, reason: null };
  renderGrid();
  renderEditBar();
  $("#edit-input")?.focus();
}

function cancelEdit() {
  S.edit = null;
  renderGrid();
  renderEditBar();
}

let previewSeq = 0;
async function check(target, pin) {
  const e = S.edit;
  if (!e || (e.pinned && !pin)) return;
  const seq = ++previewSeq;
  e.target = target;
  e.pinned = pin;
  e.result = null;
  e.reason = null;
  renderEditBar();
  try {
    const res = await api("/api/validate", { edit: target });
    if (seq !== previewSeq || S.edit !== e) return;
    e.result = res;
  } catch (err) {
    e.result = { allowed: false, reasons: [err.message], burden_delta: {} };
  }
  renderEditBar();
  markTargets();
}

function markTargets() {
  document.querySelectorAll(".tile.target-ok, .tile.target-no")
    .forEach((t) => t.classList.remove("target-ok", "target-no"));
  const e = S.edit;
  if (!e?.target || !e.result) return;
  const id = e.target[0] === "move" ? e.target[2] : roomOf(e.target[2])?.room_id;
  const tile = id && document.querySelector(`.tile[data-room="${CSS.escape(id)}"]`);
  tile?.classList.add(e.result.allowed ? "target-ok" : "target-no");
}

function describe(edit) {
  return edit[0] === "swap" ? `Swap ${edit[1]} with ${edit[2]}` : `Move ${edit[1]} to ${edit[2]}`;
}

function renderEditBar() {
  const bar = $("#editbar");
  const e = S.edit;
  bar.hidden = !e;
  if (!e) { bar.innerHTML = ""; return; }
  const intro = e.from
    ? `Choose a student to swap with, or a free bed. Hover or focus a student to check it.`
    : `${e.source} is not placed. Choose a room with a free bed.`;
  let verdict = "";
  if (e.target && !e.result) {
    verdict = `<div class="verdict wait"><h3>${esc(describe(e.target))}</h3>Checking…</div>`;
  } else if (e.result) {
    const r = e.result;
    const deltas = Object.entries(r.burden_delta || {});
    const heavy = deltas.filter(([, d]) => d >= HEAVY).map(([s]) => s);
    verdict = r.allowed ? `
      <div class="verdict ok"><h3>Allowed: ${esc(describe(e.target))}</h3>
        <span>No firm limit is crossed. Change in burden for each student affected:</span>
        <div class="deltas">${deltas.map(([s, d]) => `<span class="${d > 0 ? "up" : ""} ${d >= HEAVY ? "heavy" : ""}">${esc(s)} ${signed(d)}</span>`).join("")}</div>
        ${heavy.length ? `<p class="deltas heavy">Allowed, but ${heavy.map(esc).join(", ")} would carry a lot more compromise.</p>` : ""}
        ${r.reasons.filter((x) => !x.startsWith("OK")).map((x) => `<p>${esc(x)}</p>`).join("")}
      </div>` : `
      <div class="verdict no"><h3>Not allowed: ${esc(describe(e.target))}</h3>
        <ul>${r.reasons.slice(0, 3).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        ${r.reasons.length > 3 ? `<details><summary>${r.reasons.length - 3} more reason${r.reasons.length === 4 ? "" : "s"}</summary>
          <ul>${r.reasons.slice(3).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : ""}</div>`;
    if (r.allowed && e.pinned) {
      const codes = S.data.reason_codes;
      verdict += `
        <fieldset class="reasons"><legend>Why are you making this change?</legend>
          ${Object.entries(codes).map(([k, label]) => `<label><input type="radio" name="reason" value="${k}"
            ${e.reason === k ? "checked" : ""}>${esc(label)}</label>`).join("")}
        </fieldset>
        <div class="row" style="margin-top:10px">
          <button class="btn btn-primary" id="btn-apply" ${e.reason ? "" : "disabled"}>Apply change</button>
          <span class="hint">${e.reason ? "" : "Pick a reason to apply. Reasons are logged and reviewed."}</span>
        </div>`;
    } else if (r.allowed) {
      verdict += `<p class="hint" style="margin-top:6px">Click the student or bed to choose it.</p>`;
    }
  }
  bar.innerHTML = `
    <div class="row">
      <span class="what">Editing ${esc(e.source)}${e.from ? ` in ${esc(e.from)}` : ""}</span>
      <span class="hint intro">${intro}</span>
      <label style="margin-left:auto"><span class="visually-hidden">Student or room to check</span>
        <input id="edit-input" placeholder="Type a student or room" autocomplete="off"></label>
      <button class="btn btn-small" id="btn-edit-check">Check</button>
      <button class="btn btn-small btn-quiet" id="btn-edit-cancel">Cancel (Esc)</button>
    </div>${verdict}`;
}

async function applyEdit() {
  const e = S.edit;
  if (!e?.result?.allowed || !e.reason) return;
  await busy(null, async () => {
    const res = await api("/api/apply", { edit: e.target, reason_code: e.reason, version: S.data.version });
    const label = S.data.reason_codes[e.reason];
    const to = e.target[0] === "move" ? e.target[2] : roomOf(e.target[2])?.room_id;
    S.edit = null;
    toast(`${describe(e.target)}: applied (${label.toLowerCase()}). Draft v${res.version}.`);
    S.selected = to || S.selected;
    await refresh();
  });
}

// ---------------------------------------------------------------- swap exchange

function renderSwaps() {
  const el = $("#pane-swaps");
  const sw = S.swaps;
  if (!S.data.rooms.length) {
    el.innerHTML = `<div class="placeholder"><h3>No draft yet</h3><p>Run a placement first.</p></div>`;
    return;
  }
  const picker = (key, title, help) => `
    <div class="picker">
      <label for="pick-${key}">${title}</label>
      <p class="hint">${help}</p>
      <div class="row" style="margin-top:6px">
        <input id="pick-${key}" list="students" placeholder="Student id" autocomplete="off">
        <button class="btn btn-small" data-add="${key}">Add</button>
      </div>
      <div class="picked">${sw[key].map((s) => `<button data-remove="${key}" data-sid="${esc(s)}"
        aria-label="Remove ${esc(s)}">${esc(s)}<span aria-hidden="true">×</span></button>`).join("")
        || `<span class="hint">None yet.</span>`}</div>
    </div>`;
  const props = sw.proposals;
  let results = "";
  if (props) {
    results = props.length ? `
      <h3 style="margin:6px 0 10px">${props.length} swap${props.length === 1 ? "" : "s"} found</h3>
      ${props.map((p) => `
        <div class="cycle">
          <label><input type="checkbox" data-choose="${p.index}" ${sw.chosen.has(p.index) ? "checked" : ""}>
            ${p.cycle.length === 2 ? "Swap" : "Three-way swap"} between ${p.cycle.map((c) => esc(c.from_room)).join(", ")}
            <span class="hint">(total gain ${signed(p.total_gain)})</span></label>
          <table><thead><tr><th>Student</th><th>Change</th><th class="num">Burden gain</th></tr></thead><tbody>
          ${Object.entries(p.gains).map(([s, g]) => {
            const step = p.cycle.find((c) => c.student === s);
            const what = step ? `${step.from_room} to ${step.to_room}${step.requested ? " (asked)" : " (volunteer)"}` : "Stays";
            return `<tr><td>${esc(s)}</td><td>${esc(what)}</td><td class="num">${signed(g)}</td></tr>`;
          }).join("")}</tbody></table>
        </div>`).join("")}
      <button class="btn btn-primary" id="btn-swaps-apply" ${sw.chosen.size && !frozen() ? "" : "disabled"}>
        Apply ${sw.chosen.size || ""} selected swap${sw.chosen.size === 1 ? "" : "s"}</button>`
      : `<p class="empty">No swap helps these students without making someone else worse off or crossing a firm limit.
         A fresh draft is already settled this way; swaps appear once rooms change through edits or after move-in.
         Adding volunteers widens the search.</p>`;
    if (sw.skipped.length) results += `<p class="hint" style="margin-top:8px">Left out (locked room or not placed): ${sw.skipped.map(esc).join(", ")}</p>`;
  }
  const ids = S.data.rooms.flatMap((r) => r.members.map((m) => m.id));
  el.innerHTML = `
    <h2>Swap requests</h2>
    <p class="hint" style="margin:4px 0 16px">After move-in, students who want to move enter a pool. Proposed swaps
      help every student who asked, never make a volunteer or a staying roommate worse off, and never cross a firm limit.</p>
    <datalist id="students">${ids.map((s) => `<option value="${esc(s)}">`).join("")}</datalist>
    ${picker("requesters", "Students asking to move", "Each must gain from the move.")}
    ${fromEdits().worse.length && !frozen() ? `<p style="margin:-6px 0 14px"><button class="linkish" id="btn-add-worse">Add the
      ${fromEdits().worse.length} student${fromEdits().worse.length === 1 ? "" : "s"} your edits left worse off</button><br>
      <span class="hint">Their edited-room roommates join as volunteers.</span></p>` : ""}
    ${picker("volunteers", "Volunteers (optional)", "Willing to move if it does not make things worse for them.")}
    <button class="btn" id="btn-find-swaps" ${sw.requesters.length && !frozen() ? "" : "disabled"}>Find swaps</button>
    <div style="margin-top:18px">${results}</div>`;
}

// ---------------------------------------------------------------- dialogs

function modal(title, bodyHTML, actions) {
  const dlg = $("#modal");
  $("#modal-h").textContent = title;
  $("#modal-body").innerHTML = bodyHTML;
  const box = $("#modal-actions");
  box.innerHTML = "";
  return new Promise((resolve) => {
    actions.forEach(([label, value, cls]) => {
      const b = document.createElement("button");
      b.className = `btn ${cls || ""}`;
      b.textContent = label;
      b.onclick = () => { dlg.close(); resolve(value); };
      box.appendChild(b);
    });
    dlg.onclose = () => resolve(null);
    dlg.showModal();
    box.lastChild?.focus();
  });
}

async function openLog() {
  const { events } = await api("/api/events");
  const codes = S.data.reason_codes;
  const detail = (ev) => {
    const p = ev.payload;
    switch (ev.action) {
      case "run": return `${p.mode} mode: ${p.placed} placed, ${p.unplaced} not placed, ${p.seconds} s`;
      case "rerun": return `${p.rooms_changed} room(s) changed, ${p.students_moved.length} student(s) moved${p.locked_kept ? ", locked rooms kept" : ""}`;
      case "apply_edit": return describe(p.edit) + (p.note ? `. Note: ${p.note}` : "");
      case "lock": case "unlock": return `${p.room_id} (${p.members.join(", ")})`;
      case "propose_swaps": return `${p.requesters.length} asking, ${p.volunteers.length} volunteering: ${p.proposed} swap(s) found`;
      case "apply_swap": return `${p.movers.join(", ")} between ${p.rooms.join(", ")}`;
      case "approve": case "approve_failed": return `Draft v${p.version}: ${p.checks.filter((c) => c.ok).length} of ${p.checks.length} checks passed`;
      case "assign_room": return `${p.room_id} to ${p.room_number}`;
      default: return JSON.stringify(p);
    }
  };
  $("#log-body").innerHTML = events.length ? events.slice().reverse().map((ev) => `
    <div class="event">
      <div class="when">${new Date(ev.ts).toLocaleString()} by ${esc(ev.actor)}</div>
      <div><span class="what">${esc(ACTION_LABEL[ev.action] || ev.action)}</span>
        ${ev.payload.reason_code ? `<span class="reason">${esc(codes[ev.payload.reason_code])}</span>` : ""}</div>
      <div class="detail">${esc(detail(ev))}</div>
    </div>`).join("") : `<p class="empty">Nothing has happened yet.</p>`;
  $("#log").showModal();
}

// ---------------------------------------------------------------- actions

async function run() {
  const d = S.data;
  const mode = $("#run-mode").value;
  if (d.rooms.length) {
    const edits = d.rooms.filter((r) => r.flags.edited).length;
    const ok = await modal("Run a fresh placement?",
      `<p>This replaces draft v${d.version}${edits || d.counts.locked ? `, including ${edits} edited and ${d.counts.locked} locked room(s)` : ""}.
       To keep your changes and locks, use <b>Rerun</b> instead: it keeps locked rooms and changes as little as possible.</p>`,
      [["Cancel", false, "btn-quiet"], ["Run fresh placement", true, "btn-primary"]]);
    if (!ok) return;
  }
  await busy("Running placement…", async () => {
    const res = await api("/api/run", { mode });
    S.edit = null;
    banner(`<strong>Placed ${res.placed} of ${d.hostel.students} students</strong> in ${res.rooms} rooms
      (${res.seconds} s). ${res.unplaced} need your attention in the exception queue.`);
    await refresh();
  });
}

async function rerun() {
  await busy("Rerunning around locked rooms…", async () => {
    const res = await api("/api/rerun", {});
    S.edit = null;
    banner(`<strong>Rerun changed ${res.rooms_changed} room${res.rooms_changed === 1 ? "" : "s"}</strong>
      and kept ${res.rooms_kept}${res.locked_kept ? ", including every locked room" : ""}.
      ${res.students_moved.length} student(s) moved${res.changed_rooms.length ? `: rooms ${res.changed_rooms.map(esc).join(", ")}` : ""}.`);
    await refresh();
  });
}

async function approve() {
  const d = S.data;
  const go = await modal("Approve this draft?",
    `<p>Final checks run first: capacity, duplicates, room numbers and feasibility of every room.
     If they pass, draft v${d.version} is frozen and recorded.</p>
     ${d.exception_count ? `<p style="margin-top:8px">${d.exception_count} student(s) are still in the exception queue and will not be in the export.</p>` : ""}`,
    [["Cancel", false, "btn-quiet"], ["Run checks and approve", true, "btn-primary"]]);
  if (!go) return;
  const res = await busy(null, async () => {
    const out = await api("/api/approve", {});
    if (out.approved) {
      const a = out.approval;
      banner(`<strong>Approved draft v${a.version}</strong> on ${new Date(a.ts).toLocaleString()}:
        ${a.placed} students in ${a.rooms} rooms. Record ${esc(a.sha256.slice(0, 12))}.
        <a href="/api/export.csv" download>Download room list (CSV)</a>`);
    }
    await refresh();
    return out;
  });
  if (!res) return;
  const list = `<ul class="checks">${res.checks.map((c) => `
    <li class="${c.ok ? "pass" : "fail"}"><span class="mark">${c.ok ? "Pass" : "Fail"}</span>
      <span>${esc(c.check)}${c.detail?.length ? `: ${c.detail.map(esc).join(", ")}` : ""}</span></li>`).join("")}</ul>`;
  await modal(res.approved ? "Draft approved" : "Not approved yet", list +
    (res.approved ? `<p style="margin-top:12px"><a href="/api/export.csv" download>Download room list (CSV)</a></p>` : ""),
    [["Close", true, "btn-primary"]]);
}

function setTab(tab) {
  S.tab = tab;
  for (const [t, pane] of [["room", "pane-room"], ["swaps", "pane-swaps"]]) {
    const b = $(`#tab-${t}`);
    b.setAttribute("aria-selected", String(t === tab));
    b.tabIndex = t === tab ? 0 : -1;
    $(`#${pane}`).hidden = t !== tab;
  }
  if (tab === "swaps") renderSwaps(); else renderCard();
}

// ---------------------------------------------------------------- events

function wire() {
  $("#btn-run").onclick = run;
  $("#btn-rerun").onclick = rerun;
  $("#btn-approve").onclick = approve;
  $("#btn-log").onclick = openLog;
  $("#log").addEventListener("click", (ev) => {
    if (ev.target.matches("[data-close]") || ev.target === $("#log")) $("#log").close();
  });

  $("#find").addEventListener("input", (ev) => { S.query = ev.target.value; renderGrid(); });

  $("#filters").addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-filter]");
    if (!b) return;
    S.filter = b.dataset.filter;
    renderFilters();
    renderGrid();
    $(`[data-filter="${S.filter}"]`).focus();
  });
  $("#filters").addEventListener("keydown", (ev) => {
    if (!["ArrowLeft", "ArrowRight"].includes(ev.key)) return;
    const keys = FILTERS.map((f) => f[0]);
    const i = keys.indexOf(S.filter) + (ev.key === "ArrowRight" ? 1 : -1);
    S.filter = keys[(i + keys.length) % keys.length];
    renderFilters();
    renderGrid();
    $(`[data-filter="${S.filter}"]`).focus();
  });

  document.querySelector(".tabs").addEventListener("click", (ev) => {
    const b = ev.target.closest("[role=tab]");
    if (b) setTab(b.id === "tab-swaps" ? "swaps" : "room");
  });
  document.querySelector(".tabs").addEventListener("keydown", (ev) => {
    if (["ArrowLeft", "ArrowRight"].includes(ev.key)) {
      setTab(S.tab === "room" ? "swaps" : "room");
      $(`#tab-${S.tab}`).focus();
    }
  });

  // Room grid: selection, locks, and edit targets.
  const grid = $("#grid");
  grid.addEventListener("click", async (ev) => {
    const lock = ev.target.closest("[data-lock]");
    if (lock) return toggleLock(lock.dataset.lock, lock.getAttribute("aria-pressed") !== "true");
    const swap = ev.target.closest("[data-target-swap]");
    if (swap) return check(["swap", S.edit.source, swap.dataset.targetSwap], true);
    const move = ev.target.closest("[data-target-move]");
    if (move) return check(["move", S.edit.source, move.dataset.targetMove], true);
    if (ev.target.closest("[data-cancel]")) return cancelEdit();
    const tile = ev.target.closest("[data-room]");
    if (tile && !S.edit) selectRoom(tile.dataset.room);
  });
  let hoverTimer;
  const preview = (ev) => {
    const swap = ev.target.closest("[data-target-swap]");
    const move = ev.target.closest("[data-target-move]");
    if (!S.edit || S.edit.pinned || (!swap && !move)) return;
    clearTimeout(hoverTimer);
    const target = swap ? ["swap", S.edit.source, swap.dataset.targetSwap] : ["move", S.edit.source, move.dataset.targetMove];
    hoverTimer = setTimeout(() => check(target, false), 120);
  };
  grid.addEventListener("mouseover", preview);
  grid.addEventListener("focusin", preview);

  // Room card actions.
  $("#pane-room").addEventListener("click", async (ev) => {
    const ed = ev.target.closest("[data-edit]");
    if (ed) return startEdit(ed.dataset.edit);
    const lock = ev.target.closest("[data-lock]");
    if (lock) return toggleLock(lock.dataset.lock, lock.getAttribute("aria-pressed") !== "true");
    const as = ev.target.closest("[data-assign]");
    if (as) {
      await busy(null, async () => {
        await api("/api/assign", { room_id: as.dataset.assign, room_number: $("#assign-sel").value });
        await refresh();
      });
    }
  });

  // Exception queue: place a student manually.
  $("#queue").addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-place]");
    if (b) startEdit(b.dataset.place);
  });

  // Edit bar.
  const bar = $("#editbar");
  bar.addEventListener("click", (ev) => {
    if (ev.target.id === "btn-edit-cancel") return cancelEdit();
    if (ev.target.id === "btn-apply") return applyEdit();
    if (ev.target.id === "btn-edit-check") return checkTyped();
  });
  bar.addEventListener("change", (ev) => {
    if (ev.target.name === "reason") {
      S.edit.reason = ev.target.value;
      renderEditBar();
      bar.querySelector(`input[value="${S.edit.reason}"]`)?.focus();
    }
  });
  bar.addEventListener("keydown", (ev) => {
    if (ev.target.id === "edit-input" && ev.key === "Enter") checkTyped();
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && S.edit && !document.querySelector("dialog[open]")) cancelEdit();
  });

  // Swap exchange.
  const pane = $("#pane-swaps");
  pane.addEventListener("click", async (ev) => {
    const sw = S.swaps;
    const add = ev.target.closest("[data-add]");
    if (add) return addPick(add.dataset.add);
    const rm = ev.target.closest("[data-remove]");
    if (rm) {
      sw[rm.dataset.remove] = sw[rm.dataset.remove].filter((s) => s !== rm.dataset.sid);
      sw.proposals = null;
      return renderSwaps();
    }
    if (ev.target.id === "btn-add-worse") {
      const { worse, others } = fromEdits();
      if (!worse.length) toast("Nobody is worse off than the last run left them.");
      sw.requesters = [...new Set([...sw.requesters, ...worse])];
      sw.volunteers = [...new Set([...sw.volunteers, ...others])].filter((s) => !sw.requesters.includes(s));
      sw.proposals = null;
      return renderSwaps();
    }
    if (ev.target.id === "btn-find-swaps") {
      return busy("Looking for swaps…", async () => {
        const res = await api("/api/swaps", { requesters: sw.requesters, volunteers: sw.volunteers });
        sw.proposals = res.proposals;
        sw.skipped = res.skipped;
        sw.chosen = new Set(res.proposals.map((p) => p.index));
        renderSwaps();
      });
    }
    if (ev.target.id === "btn-swaps-apply") {
      return busy(null, async () => {
        const res = await api("/api/swaps/apply", { indices: [...sw.chosen] });
        toast(`Applied ${res.applied} swap(s). Draft v${res.version}.`);
        S.swaps = { requesters: [], volunteers: [], proposals: null, chosen: new Set(), skipped: [] };
        await refresh();
      });
    }
  });
  pane.addEventListener("change", (ev) => {
    const c = ev.target.closest("[data-choose]");
    if (!c) return;
    const i = Number(c.dataset.choose);
    if (c.checked) S.swaps.chosen.add(i); else S.swaps.chosen.delete(i);
    const btn = $("#btn-swaps-apply");
    const n = S.swaps.chosen.size;
    btn.disabled = !n;
    btn.textContent = `Apply ${n || ""} selected swap${n === 1 ? "" : "s"}`;
  });
  pane.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && ev.target.id?.startsWith("pick-")) addPick(ev.target.id.slice(5));
  });
}

// Students whose burden rose by >= 0.5 since the last run, and the other students in
// edited rooms (the natural volunteers for undoing an override). Locked rooms excluded.
function fromEdits() {
  const rooms = S.data.rooms.filter((r) => !r.flags.locked);
  const worse = rooms.flatMap((r) => r.members).filter((m) => m.since_run >= 0.5).map((m) => m.id);
  const others = rooms.filter((r) => r.flags.edited).flatMap((r) => r.members)
    .map((m) => m.id).filter((id) => !worse.includes(id));
  return { worse, others };
}

function addPick(key) {
  const input = $(`#pick-${key}`);
  const sid = input.value.trim().toUpperCase();
  const known = S.data.rooms.some((r) => r.members.some((m) => m.id === sid));
  if (!known) { toast(sid ? `${sid} is not in a room in this draft.` : "Type a student id first."); return; }
  if (!S.swaps[key].includes(sid)) S.swaps[key].push(sid);
  S.swaps.proposals = null;
  renderSwaps();
  $(`#pick-${key}`).focus();
}

function checkTyped() {
  const v = $("#edit-input").value.trim().toUpperCase();
  if (!v || !S.edit) return;
  const room = S.data.rooms.find((r) => r.room_id.toUpperCase() === v || (r.room_number || "").toUpperCase() === v);
  check(room ? ["move", S.edit.source, room.room_id] : ["swap", S.edit.source, v], true);
}

async function toggleLock(id, locked) {
  await busy(null, async () => {
    await api("/api/lock", { room_id: id, locked });
    toast(`${id} ${locked ? "locked: reruns will keep it as it is" : "unlocked"}.`);
    await refresh();
  });
}

wire();
refresh().catch((err) => banner(`Could not load the console: ${esc(err.message)}. Check that the server is running.`, "error"));
