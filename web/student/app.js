/* Trach student survey: one screen per item, driven by trach/student_api.py.
 *
 * No build step, no dependencies, no network requests except to this server.
 * The "day in the hostel" frame (chapters, the room that fills in) follows progress only:
 * nothing here depends on which answer a student picks, and no option is styled as better.
 *
 * Every user-visible string lives in STRINGS so another language can be added by
 * copying the `en` block (question content itself comes from the engine).
 */
"use strict";
(function () {
  // ---------------------------------------------------------------- strings
  const STRINGS = {
    en: {
      langName: "English",
      langLabel: "Language",
      appTitle: "Trach: your hostel room",
      welcomeTitle: "Let's set up your room",
      welcomeBody: "A short walk through a normal day in the hostel: what you usually do, and what you could live with from a roommate.",
      welcomeRules: "Your answers become the starting point for your room's house rules. There are no right answers.",
      welcomeTime: "About {n} minutes. You can go back at any point.",
      rollNo: "Roll no. {roll}",
      start: "Start",
      consentTitle: "Before you start",
      consentUsed: "How your answers are used",
      honestyTitle: "One request",
      ageQuestion: "Are you 18 or older?",
      ageYes: "Yes, I'm 18 or older",
      ageNo: "No, I'm under 18",
      guardianTitle: "A parent or guardian also needs to agree",
      stubTag: "Prototype: this step is a placeholder. No message is sent.",
      agreeStart: "Agree and start",
      optOut: "I'd rather not do the survey",
      needAge: "Please answer whether you're 18 or older.",
      needAgree: "Please tick the box to agree, or choose not to do the survey.",
      optedTitle: "No problem",
      optedBack: "Do the survey after all",
      back: "Back",
      backToSummary: "Back to your house rules",
      chapterOf: "{time}",
      timeLeft: "About {n} min left",
      timeLeftShort: "Under a minute left",
      progressText: "{time}: {title}. {left}",
      times: ["Morning", "Afternoon", "Evening", "Night", "Bedtime"],
      chapterTitles: ["Getting up", "Around the room", "Friends and noise", "Lights out", "Before you sleep"],
      roomReady: "Your room is ready",
      unlocks: ["Morning done. Your bed is in.", "Afternoon done. A desk and a lamp.", "Evening done. A shelf goes up.",
        "Night done. The fan's up.", "All done. Here's your room key."],
      details: "Details",
      firmTag: "firm limit",
      editing: "Changing an answer",
      notSureNote: "",
      next: "Next",
      saving: "Saving…",
      selected: "Selected",
      // ruler
      rulerHow: "Tap the last one that's fine for you.",
      rulerHowOk: "Anything here that's not OK at all? Tap “OK up to”, then the last one you could live with.",
      rulerHowOkActive: "Now tap the last one you could live with. Everything after it becomes “not OK”.",
      handleFine: "Fine up to",
      handleOk: "OK up to",
      noLimit: "No limit",
      notSet: "Not set",
      bandFine: "Fine",
      bandOk: "Rather not, but OK",
      bandNo: "Not OK for me",
      rulerStart: "Nothing chosen yet.",
      rulerAllFine: "All of these are fine with you. No firm limit.",
      rulerNoLimit: "Fine up to {fine}. Anything beyond that is OK. No firm limit.",
      rulerLimit: "Fine up to {fine}, OK up to {ok}, not OK beyond that.",
      rulerLimitNoFine: "OK up to {ok}, not OK beyond that.",
      rulerFirm: "That's a firm limit. You can have up to {n}.",
      rulerOver: "You already have firm limits on {list}. If you keep this one too, you'll be asked to choose {n}.",
      rulerNeedFine: "Tap the last one that's fine for you first, or choose “Not sure”.",
      rulerSliderFine: "Fine up to",
      rulerSliderOk: "OK up to. The last level is no limit.",
      // best-worst
      bwsHow: "Choose one of each, on two different cards.",
      most: "Most",
      least: "Least",
      mostAria: "Bothers me most: {x}",
      leastAria: "Bothers me least: {x}",
      bwsNeed: "Pick one “most” and one “least” (two different cards).",
      // flex
      promiseNote: "Promises show up in your room agreement, in your own words. Only say yes if you could keep it in a normal week.",
      // confirm
      confirmTitle: "Just checking",
      // firm limits
      firmTitle: "Choose your {n} firm limits",
      firmWhy: "Each firm limit rules out some roommates. With too many, there may be nobody left who fits, so everyone gets the same number.",
      firmStaff: "Have a medical or other genuine need? The hostel office handles that separately, and it doesn't use up your firm limits.",
      firmCount: "{k} of {n} chosen",
      firmMax: "You can keep up to {n}. Untick one first.",
      firmLimitTag: "Counts as a firm limit",
      // interests
      // summary
      revealTitle: "Your house rules",
      revealIntro: "Here's what we understood. Tap any line to change it.",
      cardTitle: "My house rules",
      aboutYou: "About you",
      revealFoot: "These become the starting point for your room's agreement. Nobody sees a score or a type, because there isn't one.",
      sendAnswers: "Send my answers",
      change: "Change",
      notEditable: "Comes from your “bothers me most” picks",
      // confirmation
      doneTitle: "Your answers are in",
      doneBody: "Thanks. Here's what happens next.",
      doneEdit: "Need to change something before the survey closes? Ask the hostel office to reopen it.",
      // errors
      errNetwork: "Couldn't reach the server. Check your connection and try again. Your answers so far are saved.",
      errGeneric: "Something went wrong. Please try again.",
      retry: "Try again",
      sessionGone: "Your session has expired, so we've started a fresh one.",
    },
  };
  const LANGS = Object.keys(STRINGS);
  let lang = "en";
  try { lang = localStorage.getItem("trach.lang") || "en"; } catch (e) { /* private mode */ }
  if (!STRINGS[lang]) lang = "en";
  const t = (key, vars) => {
    let s = STRINGS[lang][key];
    if (s === undefined) s = STRINGS.en[key];
    if (typeof s === "string" && vars) s = s.replace(/\{(\w+)\}/g, (_, k) => (vars[k] !== undefined ? vars[k] : ""));
    return s;
  };

  // ---------------------------------------------------------------- icons (inline, stroke = currentColor)
  const svg = (body, cls) => `<svg class="${cls || "ic"}" viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
  const ICONS = {
    late_activity: svg('<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>'),
    early_alarm: svg('<circle cx="12" cy="13" r="7"/><path d="M12 9.5V13l2.5 1.5M4.5 5.5l3-2.5M19.5 5.5l-3-2.5"/>'),
    in_room_audio: svg('<path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/>'),
    guests: svg('<path d="M6 21V4h10v17M4 21h16"/><circle cx="13" cy="12.5" r=".8" fill="currentColor"/>'),
    clutter: svg('<path d="M8 4l-4 3 2 3 2-1v11h8V9l2 1 2-3-4-3c-.5 1.5-2 2.5-4 2.5S8.5 5.5 8 4z"/>'),
    food: svg('<path d="M3.5 8l8.5-4 8.5 4v9L12 21l-8.5-4z"/><path d="M3.5 8L12 12l8.5-4M12 12v9"/>'),
    borrowing: svg('<path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0zM12 16v5"/>'),
    fan_ac: svg('<circle cx="12" cy="12" r="1.6"/><path d="M12 10.4C11 6 13 3.5 15.5 4.5c2 1-0.5 4.5-3.5 5.9zM13.4 12.8c3.4 3 3.4 6.3.8 6.6-2.3.2-2.4-4-2.2-6.6zM10.6 12.6C6.3 14 3.6 12.4 4.5 10c.8-2 4.6-.3 6.1 2.6z"/>'),
    edit: svg('<path d="M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4"/>'),
    tick: svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
    back: svg('<path d="M15 5l-7 7 7 7"/>'),
    sun: svg('<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.2 5.2l1.4 1.4M17.4 17.4l1.4 1.4M5.2 18.8l1.4-1.4M17.4 6.6l1.4-1.4"/>', "ic ic-s"),
    moon: svg('<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>', "ic ic-s"),
  };

  // ---------------------------------------------------------------- the room (line art that fills in with progress)
  // got: number of chapters finished (0..NCH). Unfinished pieces show as faint dashed outlines.
  const NCH = 5;                       // morning, afternoon, evening, night, bedtime (items.STORY)
  const SKY = ["#ffe6a6", "#cfe2fa", "#f7c9a3", "#2e3876", "#2e3876", "#2e3876"];
  function roomSVG(got, sky, cls) {
    const part = (i, body) => `<g class="${got > i ? "got" : "todo"}${got === i + 1 ? " new" : ""}">${body}</g>`;
    const night = sky >= 3;
    const skyBody = night
      ? '<circle cx="35" cy="21" r="4" fill="#f4f1dc" stroke="none"/><circle cx="22" cy="18" r=".9" fill="#f4f1dc" stroke="none"/><circle cx="27" cy="32" r=".7" fill="#f4f1dc" stroke="none"/>'
      : `<circle cx="${[22, 29, 37][sky] || 29}" cy="${[33, 21, 35][sky] || 21}" r="4.5" fill="#fff6d8" stroke="none"/>`;
    return `<svg class="${cls}" viewBox="0 0 120 90" aria-hidden="true" focusable="false" fill="none" stroke-linecap="round" stroke-linejoin="round">
      <g class="frame"><path d="M4 80h112M8 80V8h104v72"/></g>
      <rect x="15" y="14" width="30" height="24" rx="1.5" fill="${SKY[sky]}" stroke="none"/>${skyBody}
      <g class="frame"><rect x="15" y="14" width="30" height="24" rx="1.5"/><path d="M30 14v24M15 26h30"/>
        <rect x="90" y="34" width="18" height="46"/><circle cx="93.5" cy="58" r="1"/></g>
      ${part(0, '<path d="M10 80v-6h44v6M10 74v-8h44v8"/><path d="M13 66v-4c0-1.5 1-2.5 2.5-2.5h7c1.5 0 2.5 1 2.5 2.5v4"/><path d="M27 66c4-2 12-2.5 27-1"/>')}
      ${part(1, '<path d="M60 58h24M62 58v22M82 58v22M64 66h16"/><path d="M78 58v-9l-6-6"/><path d="M68 41l5-3 3 5z"/>')}
      ${part(2, '<path d="M52 30h30"/><path d="M55 30v-9M58 30v-11M61.5 30v-8l2.5-1 2 9"/><path d="M73 30v-4h6v4M76 26c-3-3-2-6 0-7 2 1 3 4 0 7"/>')}
      ${part(3, '<path d="M66 8v5"/><circle cx="66" cy="14.5" r="1.6"/><path d="M53 14.5h11.4M67.6 14.5H79"/>')}
      ${part(4, '<path d="M99 42.5v2.5"/><circle cx="99" cy="47.6" r="2.4"/><path d="M99 50v7M99 54.5h2M99 57h2"/>')}
    </svg>`;
  }

  // ---------------------------------------------------------------- tiny DOM helpers
  const $ = (id) => document.getElementById(id);
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "html") el.innerHTML = v;            // only ever our own constant SVG
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }
  const reduced = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const pause = (ms) => new Promise((r) => setTimeout(r, reduced() ? 0 : ms));
  const store = {
    get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: (k, v) => { try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) { /* ignore */ } },
  };

  // ---------------------------------------------------------------- server
  class ApiError extends Error {
    constructor(message, status, data) { super(message); this.status = status; this.data = data; }
  }
  async function api(path, body) {
    const opts = { method: body === undefined ? "GET" : "POST", headers: { "Content-Type": "application/json" } };
    if (body !== undefined) opts.body = JSON.stringify(body);
    for (let attempt = 0; ; attempt++) {
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), 25000);
      try {
        const res = await fetch(path, { ...opts, signal: ctl.signal });
        let data = {};
        try { data = await res.json(); } catch (e) { /* not JSON */ }
        if (!res.ok) throw new ApiError(data.error || t("errGeneric"), res.status, data);
        return data;
      } catch (e) {
        if (e instanceof ApiError || attempt >= 1) throw e instanceof ApiError ? e : new ApiError(t("errNetwork"), 0, {});
        await new Promise((r) => setTimeout(r, 1500));
      } finally {
        clearTimeout(timer);
      }
    }
  }

  // ---------------------------------------------------------------- state
  const S = { token: store.get("trach.token"), intro: null, screen: null, got: 0, busy: false, last: null };
  const roll = new URLSearchParams(location.search).get("roll");
  const main = $("main");

  function showError(msg, retry) {
    const box = $("error");
    box.replaceChildren(h("span", {}, msg));
    if (retry) box.append(h("button", { type: "button", class: "btn-line", onclick: () => { box.hidden = true; retry(); } }, t("retry")));
    box.hidden = false;
  }
  function clearError() { $("error").hidden = true; }

  async function run(fn) {
    if (S.busy) return;
    S.busy = true;
    S.last = fn;
    document.body.classList.add("busy");
    const slow = setTimeout(() => document.body.classList.add("slow"), 500);
    try {
      clearError();
      await fn();
    } catch (e) {
      if (e.status === 404 && S.token) {         // expired session: start again quietly
        S.token = null; store.set("trach.token", null);
        showError(t("sessionGone"));
        await boot(true);
      } else if (e.status === 409 && e.data && e.data.screen) {
        showScreen(e.data.screen);
      } else {
        showError(e.message || t("errGeneric"), e.status === 0 || e.status >= 500 ? () => run(fn) : null);
      }
    } finally {
      clearTimeout(slow);
      S.busy = false;
      document.body.classList.remove("busy", "slow");
    }
  }

  function paint(nodes, title, focusSel) {
    main.dataset.item = "";
    main.replaceChildren(...[].concat(nodes).filter(Boolean));
    main.classList.remove("enter");
    void main.offsetWidth;
    main.classList.add("enter");
    document.title = title ? `${title} – ${t("appTitle")}` : t("appTitle");
    const target = main.querySelector(focusSel || "h1, h2");
    if (target) { target.setAttribute("tabindex", "-1"); target.focus({ preventScroll: true }); }
    window.scrollTo(0, 0);
  }

  // ---------------------------------------------------------------- header: the day
  function setDay(screen, opts) {
    const day = $("day");
    if (!screen) { day.hidden = true; return; }
    day.hidden = false;
    const ch = Math.min(screen.chapter, NCH - 1);
    const editing = screen.item && screen.item.editing;
    const done = screen.chapter >= NCH;
    const p = screen.progress || {};
    const left = p.seconds_left < 60 ? t("timeLeftShort") : t("timeLeft", { n: p.minutes_left });
    $("chapter").textContent = editing ? t("editing") : done ? t("roomReady") : t("chapterTitles")[ch];
    const sub = $("time-left");
    sub.classList.remove("unlocked");
    sub.textContent = editing || done ? "" : `${t("times")[ch]}. ${left}`;
    $("room-mini").innerHTML = roomSVG(screen.chapter, Math.min(screen.chapter, NCH), "room room-s");
    const track = $("track");
    track.replaceChildren();
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(Math.round((p.fraction || 0) * 100)));
    track.setAttribute("aria-valuetext", done ? t("revealTitle") : t("progressText", { time: t("times")[ch], title: t("chapterTitles")[ch], left }));
    t("times").forEach((name, i) => {
      const fill = done || i < screen.chapter ? 1 : i === screen.chapter ? (p.chapter_fraction || 0) : 0;
      track.append(h("div", { class: "seg" + (i === ch && !done ? " now" : "") },
        h("span", { class: "bar" }, h("span", { class: "fill", style: `width:${Math.round(fill * 100)}%` })),
        h("span", { class: "seg-label" }, i === 0 ? h("span", { html: ICONS.sun }) : null, name, i === NCH - 1 ? h("span", { html: ICONS.moon }) : null)));
    });
    const back = $("back");
    const canBack = editing || screen.can_go_back;
    back.hidden = !canBack || (opts && opts.noBack);
    back.replaceChildren(h("span", { html: ICONS.back }));
    back.setAttribute("aria-label", editing && !screen.can_go_back ? t("backToSummary") : t("back"));
    back.onclick = () => run(async () => {
      const out = editing && !screen.can_go_back
        ? await api(`/api/session/${S.token}/edit`, { cancel: true })
        : await api(`/api/session/${S.token}/back`, {});
      showScreen(out);
    });
    // unlock moment: a chapter finished since we last looked (progress only)
    const unlock = $("unlock");
    if (!editing && screen.chapter > S.got && S.got < NCH) {
      const msg = t("unlocks")[Math.min(screen.chapter, NCH) - 1];
      unlock.textContent = msg;
      sub.replaceChildren(h("span", { html: ICONS.tick }), msg);
      sub.classList.add("unlocked");
    } else if (!(opts && opts.keepUnlock)) {
      unlock.textContent = "";
    }
    if (!editing) S.got = Math.max(S.got, screen.chapter);
  }

  // ---------------------------------------------------------------- flow
  async function boot(fresh) {
    if (!fresh && S.token) {
      try {
        const screen = await api(`/api/session/${S.token}/next`);
        if (screen.submitted) return showConfirmation(await api(`/api/session/${S.token}/submit`, {}));
        S.got = screen.chapter;
        return showScreen(screen);
      } catch (e) {
        S.token = null;
        store.set("trach.token", null);
      }
    }
    const intro = await api("/api/session", roll ? { roll_number: roll } : {});
    S.intro = intro;
    S.token = intro.token;
    S.got = 0;
    store.set("trach.token", S.token);
    showWelcome();
  }

  function langSwitch() {
    const sel = h("select", { id: "lang", onchange: (e) => { lang = e.target.value; store.set("trach.lang", lang); showWelcome(); } },
      LANGS.map((c) => h("option", { value: c, selected: c === lang }, STRINGS[c].langName)));
    return h("div", { class: "lang" }, h("label", { for: "lang" }, t("langLabel")), sel);
  }

  function showWelcome() {
    setDay(null);
    document.documentElement.lang = lang;
    const i = S.intro;
    paint([
      langSwitch(),
      h("div", { class: "hero", html: roomSVG(0, 0, "room room-l") }),
      h("h1", {}, t("welcomeTitle")),
      h("p", { class: "lead" }, t("welcomeBody")),
      h("p", {}, t("welcomeRules")),
      h("p", { class: "soft" }, t("welcomeTime", { n: i.minutes })),
      i.roll_number ? h("p", { class: "soft" }, t("rollNo", { roll: i.roll_number })) : null,
      h("div", { class: "actions" }, h("button", { type: "button", class: "btn", onclick: showConsent }, t("start"))),
    ], t("welcomeTitle"));
  }

  function showConsent() {
    const c = S.intro.consent;
    let adult = null;
    const note = h("div", { class: "guardian", hidden: true },
      h("p", { class: "strong" }, t("guardianTitle")), h("p", {}, c.guardian_note), h("p", { class: "stub" }, t("stubTag")));
    const msg = h("p", { class: "inline-msg", role: "alert" });
    const age = h("fieldset", { class: "choices" }, h("legend", {}, t("ageQuestion")),
      [[true, t("ageYes")], [false, t("ageNo")]].map(([v, label]) => h("label", { class: "opt opt-radio" },
        h("input", { type: "radio", name: "age", value: String(v), onchange: () => { adult = v; note.hidden = v; msg.textContent = ""; } }),
        h("span", {}, label))));
    const agree = h("input", { type: "checkbox", id: "agree", onchange: () => { msg.textContent = ""; } });
    paint([
      h("h1", {}, t("consentTitle")),
      h("h2", { class: "h-small" }, t("consentUsed")),
      h("ul", { class: "points" }, c.how_used.map((x) => h("li", {}, x))),
      h("div", { class: "honesty" }, h("p", { class: "strong" }, t("honestyTitle")), h("p", {}, c.honesty)),
      age, note,
      h("label", { class: "agree", for: "agree" }, agree, h("span", {}, c.agree_label)),
      msg,
      h("div", { class: "actions" },
        h("button", { type: "button", class: "btn", onclick: () => {
          if (adult === null) { msg.textContent = t("needAge"); return; }
          if (!agree.checked) { msg.textContent = t("needAgree"); return; }
          run(async () => showScreen(await api(`/api/session/${S.token}/consent`, { agree: true, adult })));
        } }, t("agreeStart")),
        h("button", { type: "button", class: "btn-text", onclick: () => run(async () => {
          const out = await api(`/api/session/${S.token}/consent`, { agree: false });
          paint([h("h1", {}, t("optedTitle")), h("p", { class: "lead" }, out.message),
            h("div", { class: "actions" }, h("button", { type: "button", class: "btn-line", onclick: showConsent }, t("optedBack")))], t("optedTitle"));
        }) }, t("optOut"))),
    ], t("consentTitle"));
  }

  async function answer(item, value) {
    await run(async () => {
      const out = await api(`/api/session/${S.token}/answer`, { item_id: item.id, value });
      showScreen(out);
    });
  }

  function showScreen(screen) {
    S.screen = screen;
    if (screen.done) return run2(showReveal);
    setDay(screen);
    const it = screen.item;
    const render = { ruler: renderRuler, bws: renderBWS, pick_up_to: renderFirm, multi: renderMulti }[it.input] || renderSingle;
    paint(render(it), it.prompt);
    main.dataset.item = it.id;
  }
  // run() is not re-entrant; showScreen may already be inside one
  function run2(fn) { return S.busy ? fn() : run(fn); }

  // ---------------------------------------------------------------- item screens
  function head(it, extra) {
    const out = [];
    if (it.topic) {
      out.push(h("p", { class: "scene" }, h("span", { class: "scene-ic", html: ICONS[it.topic] || "" }),
        h("span", {}, h("span", { class: "visually-hidden" }, it.topic_label + ". "), it.scene)));
    }
    if (it.kind === "confirm" && !/^just checking/i.test(it.prompt)) out.push(h("p", { class: "kicker" }, t("confirmTitle")));
    if (it.kind === "firm_resolve") out.push(h("p", { class: "kicker" }, t("firmTitle", { n: it.budget })));
    out.push(h("h2", { class: it.kind === "confirm" ? "q q-gentle" : "q", id: "q" }, it.prompt));
    if (extra) out.push(extra);
    return out;
  }

  function optionButton(label, value, it, opts) {
    const prev = it.has_previous && JSON.stringify(it.previous) === JSON.stringify(value);
    const b = h("button", { type: "button", class: "opt" + (prev ? " was" : ""), "aria-pressed": prev ? "true" : "false" },
      h("span", { class: "opt-label" }, label, opts && opts.note ? h("span", { class: "opt-note" }, opts.note) : null),
      h("span", { class: "tick", html: ICONS.tick }));
    b.addEventListener("click", async () => {
      if (S.busy) return;
      main.querySelectorAll(".opt").forEach((x) => { x.classList.remove("chosen", "was"); x.setAttribute("aria-pressed", "false"); });
      b.classList.add("chosen");
      b.setAttribute("aria-pressed", "true");
      await pause(160);
      answer(it, value);
    });
    return b;
  }

  function renderSingle(it) {
    const note = it.kind === "flex" ? h("p", { class: "note" }, t("promiseNote")) : null;
    const list = h("div", { class: "opts", role: "group", "aria-labelledby": "q" },
      it.options.map((o) => optionButton(o.label, o.value, it, { note: o.firm ? t("firmLimitTag") : null })));
    if (it.not_sure) list.append(h("div", { class: "opts-gap" }), optionButton(it.not_sure.label, null, it));
    return [...head(it, note), list];
  }

  function nextButton(onclick, label) {
    return h("div", { class: "actions" }, h("button", { type: "button", class: "btn", onclick }, label || t("next")));
  }

  // Two-handle ruler. The visible rows and handle chips are for touch; two native range
  // inputs (visually hidden, focusable) carry the same state for keyboards and screen readers.
  function renderRuler(it) {
    const L = it.no_limit;
    const lv = it.levels;
    let fine = it.has_previous && it.previous ? it.previous[0] : null;
    let ok = it.has_previous && it.previous ? it.previous[1] : L;
    let active = "fine";
    const msg = h("p", { class: "inline-msg", role: "alert" });
    const how = h("p", { class: "note" });
    const live = h("p", { class: "readback", "aria-live": "polite" });
    const firmNote = h("p", { class: "note firm-note" });
    const chip = (which) => h("button", { type: "button", class: "handle", "aria-hidden": "true", tabindex: "-1",
      onclick: () => { active = which; draw(); } },
      h("span", { class: "handle-name" }, which === "fine" ? t("handleFine") : t("handleOk")), h("span", { class: "handle-val" }));
    const chips = { fine: chip("fine"), ok: chip("ok") };
    const range = (which, label) => {
      const r = h("input", { type: "range", min: "0", max: String(L), step: "1", class: "visually-hidden", "aria-label": label });
      r.addEventListener("focus", () => { active = which; draw(); });
      r.addEventListener("input", () => { set(which, Number(r.value)); });
      return r;
    };
    const ranges = { fine: range("fine", t("rulerSliderFine")), ok: range("ok", t("rulerSliderOk")) };
    ranges.fine.addEventListener("blur", draw);
    ranges.ok.addEventListener("blur", draw);
    const rows = lv.map((label, i) => h("div", { class: "lvl", "data-i": i, onclick: () => set(active, i) },
      h("span", { class: "lvl-label" }, label), h("span", { class: "lvl-band" })));
    const ruler = h("div", { class: "ruler", "aria-hidden": "true" }, rows);

    function set(which, i) {
      msg.textContent = "";
      if (which === "fine") { fine = i; if (ok < fine) ok = fine; } else { ok = i; if (fine !== null && fine > ok) fine = ok; }
      draw(true);
    }
    function sentence() {
      if (fine === null && ok === L) return t("rulerStart");
      if (fine === null) return t("rulerLimitNoFine", { ok: lv[ok] });
      if (ok === L) return fine === L ? t("rulerAllFine") : t("rulerNoLimit", { fine: lv[fine] });
      return t("rulerLimit", { fine: lv[fine], ok: lv[ok] });
    }
    function draw(changed) {
      rows.forEach((r, i) => {
        const band = i > ok ? "no" : fine !== null && i <= fine ? "fine" : fine !== null ? "ok" : "";
        r.className = "lvl" + (band ? " b-" + band : "") + ((active === "fine" ? fine : ok) === i ? " at" : "");
        r.lastChild.textContent = band ? t({ fine: "bandFine", ok: "bandOk", no: "bandNo" }[band]) : "";
      });
      chips.fine.lastChild.textContent = fine === null ? t("notSet") : lv[fine];
      chips.ok.lastChild.textContent = ok === L ? t("noLimit") : lv[ok];
      for (const w of ["fine", "ok"]) {
        chips[w].classList.toggle("active", active === w);
        chips[w].classList.toggle("kb", document.activeElement === ranges[w]);
        chips[w].setAttribute("aria-pressed", String(active === w));
      }
      ranges.fine.value = String(fine === null ? 0 : fine);
      ranges.fine.setAttribute("aria-valuetext", fine === null ? t("notSet") : lv[fine]);
      ranges.ok.value = String(ok);
      ranges.ok.setAttribute("aria-valuetext", ok === L ? t("noLimit") : lv[ok]);
      how.textContent = fine === null && active === "fine" ? t("rulerHow")
        : active === "ok" ? t("rulerHowOkActive") : ok === L ? t("rulerHowOk") : "";
      live.textContent = sentence();
      if (ok < L) {
        const others = it.firm_elsewhere || [];
        firmNote.textContent = others.length >= it.firm_budget
          ? t("rulerOver", { list: others.join(", ").toLowerCase(), n: it.firm_budget })
          : t("rulerFirm", { n: it.firm_budget });
      } else firmNote.textContent = "";
      if (changed) live.classList.remove("pulse"), void live.offsetWidth, live.classList.add("pulse");
    }
    draw();
    const ns = it.not_sure ? optionButton(it.not_sure.label, null, it) : null;
    return [...head(it, how),
      h("div", { class: "handles" }, chips.fine, chips.ok),
      ranges.fine, ranges.ok, ruler, live, firmNote,
      ns ? h("div", { class: "opts" }, ns) : null,
      msg,
      nextButton(() => {
        if (fine === null) { msg.textContent = t("rulerNeedFine"); return; }
        answer(it, [fine, ok]);
      })];
  }

  function renderBWS(it) {
    let most = it.has_previous && it.previous ? it.previous[0] : null;
    let least = it.has_previous && it.previous ? it.previous[1] : null;
    const msg = h("p", { class: "inline-msg", role: "alert" });
    const radios = [];
    const cards = it.options.map((o) => {
      const pick = (kind) => {
        const r = h("input", { type: "radio", name: kind, value: o.value, class: "visually-hidden",
          "aria-label": t(kind === "most" ? "mostAria" : "leastAria", { x: o.label }) });
        r.addEventListener("change", () => {
          if (kind === "most") { most = o.value; if (least === most) least = null; } else { least = o.value; if (most === least) most = null; }
          msg.textContent = "";
          sync();
        });
        radios.push([kind, o.value, r]);
        return h("label", { class: "pick" }, r, h("span", { class: "pick-face" }, h("span", { class: "tick", html: ICONS.tick }), t(kind)));
      };
      return h("div", { class: "card-row" }, pick("most"), h("span", { class: "card-label" }, o.label), pick("least"));
    });
    function sync() {
      for (const [kind, v, r] of radios) {
        r.checked = (kind === "most" ? most : least) === v;
        r.parentElement.classList.toggle("on", r.checked);
      }
    }
    sync();
    return [...head(it, h("p", { class: "note" }, t("bwsHow"))),
      h("div", { class: "cards" }, cards), msg,
      nextButton(() => {
        if (!most || !least) { msg.textContent = t("bwsNeed"); return; }
        answer(it, [most, least]);
      })];
  }

  function checkList(it, max, prevList) {
    const chosen = new Set(prevList || []);
    const count = h("p", { class: "note", "aria-live": "polite" });
    const msg = h("p", { class: "inline-msg", role: "alert" });
    const boxes = it.options.map((o) => {
      const cb = h("input", { type: "checkbox", value: o.value, class: "visually-hidden" });
      cb.checked = chosen.has(o.value);
      cb.addEventListener("change", () => {
        msg.textContent = "";
        if (cb.checked && max && chosen.size >= max) { cb.checked = false; msg.textContent = t("firmMax", { n: max }); return; }
        cb.checked ? chosen.add(o.value) : chosen.delete(o.value);
        sync();
      });
      return h("label", { class: "opt opt-check" + (max ? "" : " chip") }, cb, h("span", { class: "box", html: ICONS.tick }), h("span", { class: "opt-label" }, o.label));
    });
    function sync() {
      boxes.forEach((b) => b.classList.toggle("on", b.querySelector("input").checked));
      if (max) count.textContent = t("firmCount", { k: chosen.size, n: max });
    }
    sync();
    return { chosen, count, msg, boxes };
  }

  function renderFirm(it) {
    const c = checkList(it, it.budget, it.has_previous ? it.previous : null);
    return [...head(it), h("p", { class: "note" }, t("firmWhy")),
      h("div", { class: "opts", role: "group", "aria-labelledby": "q" }, c.boxes), c.count, c.msg,
      h("p", { class: "note staff" }, t("firmStaff")),
      nextButton(() => answer(it, it.options.map((o) => o.value).filter((v) => c.chosen.has(v))))];
  }

  function renderMulti(it) {
    const c = checkList(it, 0, it.has_previous ? it.previous : null);
    return [...head(it),
      h("div", { class: "chips", role: "group", "aria-labelledby": "q" }, c.boxes),
      nextButton(() => answer(it, it.options.map((o) => o.value).filter((v) => c.chosen.has(v))))];
  }

  // ---------------------------------------------------------------- reveal: the house rules card
  async function showReveal() {
    const sum = await api(`/api/session/${S.token}/summary`);
    const firstReveal = S.got < NCH;
    setDay({ chapter: NCH, progress: { fraction: 1 }, item: null, can_go_back: false }, { noBack: true, keepUnlock: firstReveal });
    S.got = NCH;
    // Structured roles from the engine (profile.summary_fields): one compact line per topic
    // (what you usually do), its details - ideal rule, firm limit, promise - behind a tap.
    const groups = [];
    const about = [];
    let most = null;
    for (const f of sum.fields) {
      if (f.topic) {
        let g = groups.find((x) => x.topic === f.topic);
        if (!g) groups.push((g = { topic: f.topic, label: f.label, main: null, details: [] }));
        if (f.role === "self") g.main = f; else g.details.push(f);
      } else if (f.role === "importance") most = f;
      else about.push(f);
    }
    const editBtn = (f, text, cls) => h("button", { type: "button", class: "rule-line" + (cls ? " " + cls : ""),
      onclick: () => run(async () => showScreen(await api(`/api/session/${S.token}/edit`, { field_id: f.field_id }))) },
      h("span", { class: "rule-text" }, h("span", { class: "visually-hidden" }, t("change") + ": "), text),
      h("span", { class: "rule-edit", html: ICONS.edit }));
    const line = (f, text, cls) => f.editable ? h("li", {}, editBtn(f, text, cls))
      : h("li", { class: "rule-line fixed" }, h("span", {}, text), h("span", { class: "fixed-note" }, t("notEditable")));
    const topicBlock = (g) => {
      const firm = g.details.some((d) => d.role === "firm");
      return h("div", { class: "rule" },
        h("h3", { class: "rule-head" }, h("span", { class: "scene-ic", html: ICONS[g.topic] || "" }), g.label,
          firm ? h("span", { class: "firm-tag" }, t("firmTag")) : null),
        h("ul", {}, g.main ? line(g.main, g.main.text) : null),
        g.details.length ? h("details", { class: "rule-more" }, h("summary", {}, t("details")),
          h("ul", {}, g.details.map((d) => line(d, d.text, "sub" + (d.role === "firm" ? " firm" : ""))))) : null);
    };
    const today = new Date().toLocaleDateString(lang === "en" ? "en-IN" : lang, { day: "numeric", month: "short", year: "numeric" });
    const card = h("section", { class: "rules-card" + (firstReveal ? " reveal" : ""), "aria-labelledby": "card-title" },
      h("div", { class: "card-top" },
        h("span", { html: roomSVG(NCH, NCH, "room room-m") }),
        h("div", {}, h("h2", { id: "card-title", class: "card-title" }, t("cardTitle")),
          h("p", { class: "soft small" }, sum.roll_number ? `${t("rollNo", { roll: sum.roll_number })}. ${today}` : today))),
      groups.map(topicBlock),
      most ? h("div", { class: "rule" }, h("ul", {}, line(most, `${most.label}: ${most.text}`))) : null,
      h("div", { class: "rule" }, h("h3", { class: "rule-head" }, t("aboutYou")),
        h("ul", {}, about.map((f) => line(f, `${f.label}: ${f.text}`)))));
    paint([
      h("h1", {}, t("revealTitle")),
      h("p", { class: "lead" }, t("revealIntro")),
      card,
      h("p", { class: "note" }, t("revealFoot")),
      nextButton(() => run(async () => showConfirmation(await api(`/api/session/${S.token}/submit`, {}))), t("sendAnswers")),
    ], t("revealTitle"));
  }

  function showConfirmation(conf) {
    setDay(null);
    $("unlock").textContent = "";
    store.set("trach.token", null);       // a later visit starts fresh; the answers are already sent
    paint([
      h("div", { class: "hero", html: roomSVG(NCH, NCH, "room room-l") }),
      h("h1", {}, t("doneTitle")),
      h("p", { class: "lead" }, t("doneBody")),
      conf.guardian_note ? h("div", { class: "guardian" }, h("p", {}, conf.guardian_note), h("p", { class: "stub" }, t("stubTag"))) : null,
      h("ol", { class: "timeline" }, conf.steps.map((s) => h("li", {},
        h("time", { datetime: s.date.iso }, s.date.label),
        h("div", {}, h("h2", { class: "h-small" }, s.title), h("p", {}, s.text))))),
      h("p", { class: "note" }, t("doneEdit")),
    ], t("doneTitle"), "h1");
  }

  // ---------------------------------------------------------------- go
  document.documentElement.lang = lang;
  run(() => boot(false));
})();
