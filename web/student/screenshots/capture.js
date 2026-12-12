// Capture the student survey on a phone (Playwright device preset "Pixel 5").
//
//   python -m trach.student_api --port 8766 &
//   node web/student/screenshots/capture.js http://127.0.0.1:8766
//
// Walks one complete survey through the real UI (taps only) and saves a screenshot of each
// kind of screen. Fails if the page logs an error or makes a request to another origin.
const { chromium, devices } = require("playwright");
const path = require("path");

const base = process.argv[2] || "http://127.0.0.1:8766";
const shot = (name) => path.join(__dirname, name);

(async () => {
  const browser = await chromium.launch();
  const context = await browser.newContext({ ...devices["Pixel 5"] });
  const page = await context.newPage();
  const problems = [];
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("request", (r) => { if (!r.url().startsWith(base)) problems.push("external request: " + r.url()); });
  await page.emulateMedia({ reducedMotion: "reduce" });     // stable frames

  const current = () => page.evaluate(async () => {
    const tok = localStorage.getItem("trach.token");
    return (await fetch(`/api/session/${tok}/next`).then((r) => r.json()));
  });
  // park the emulated mouse: desktop Chromium keeps :hover under the last tap (a real phone doesn't)
  const settle = async () => { await page.mouse.move(1, 1); await page.waitForTimeout(150); };
  const waitFor = async (pred) => {
    for (let i = 0; i < 100; i++) {
      const s = await current();
      if (pred(s)) {
        if (s.done) await page.waitForSelector(".rules-card");
        else await page.waitForSelector(`#main[data-item="${s.item.id}"]`);
        await settle();
        return s;
      }
      await page.waitForTimeout(50);
    }
    throw new Error("screen did not change");
  };
  const clickOpt = async (label) => {
    const before = (await current()).item.id;
    await page.locator("#main .opt", { hasText: label }).first().click();
    return waitFor((s) => s.done || s.item.id !== before);
  };
  const next = async () => {
    const before = (await current()).item.id;
    await page.locator("#main .btn").click();
    return waitFor((s) => s.done || s.item.id !== before);
  };

  // 1. intro and consent
  await page.goto(base + "/?roll=24ME0117");
  await page.waitForSelector("h1");
  await settle();
  await page.screenshot({ path: shot("1-intro.png") });
  await page.getByRole("button", { name: "Start", exact: true }).click();
  await page.waitForSelector("text=Before you start");
  await page.check("input[name=age][value=false]");
  await page.check("#agree");
  await settle();
  await page.screenshot({ path: shot("2-consent.png"), fullPage: true });
  await page.getByRole("button", { name: "Agree and start" }).click();
  let s = await waitFor((x) => x.item && x.item.id === "beh:early_alarm");

  // 2. the day, topic by topic (behaviour -> ruler -> promise), then bedtime. One generic
  // walk: each kind of screen is photographed the first time it appears.
  const plan = { "beh:early_alarm": "Before 05:00", "beh:late_activity": "Between 00:30 and 01:30",
    "beh:in_room_audio": "Rarely", "beh:guests": "About once a week", "beh:clutter": "By the next day",
    "beh:food": "Packaged snacks only", "beh:borrowing": "Always ask first", "beh:fan_ac": "Medium" };
  const taken = new Set();
  const once = async (name, opts) => { if (!taken.has(name)) { taken.add(name); await page.screenshot({ path: shot(name), ...(opts || {}) }); } };
  let lastChapter = s.chapter;
  while (!s.done) {
    const it = s.item;
    if (s.chapter !== lastChapter) { await once("5-unlock.png"); lastChapter = s.chapter; }
    if (it.kind === "behaviour") {
      await once("3-behaviour.png");
      s = await clickOpt(plan[it.id] || "Not sure");
    } else if (it.kind === "confirm") {
      await once("4-confirm.png");
      s = await clickOpt(it.options[0].label);
    } else if (it.kind === "tolerance" && it.input === "ruler") {
      if (it.id === "tol:late_activity") {
        await page.locator(".lvl").nth(2).click();              // fine up to 00:30
        await page.locator(".handle").nth(1).click();           // move "OK up to"
        await page.locator(".lvl").nth(3).click();              // OK up to 01:30, after 01:30 not OK
        await settle();
        await once("6-ruler.png");
      } else {
        await page.locator(".lvl").nth(Math.min(2, it.no_limit)).click();
      }
      s = await next();
    } else if (it.kind === "tolerance") {
      await once("7-fan-tolerance.png");
      s = await clickOpt("Up to two steps away");
    } else if (it.kind === "flex") {
      await once("9-promise.png");
      await page.locator("#main .opt").nth(1).click();
      s = await waitFor((x) => x.done || x.item.id !== it.id);
    } else if (it.kind === "bws") {
      await page.locator(".card-row").nth(0).locator(".pick").nth(0).click();
      await page.locator(".card-row").last().locator(".pick").nth(1).click();   // tie-breaks can have 2-4 cards
      await settle();
      await once("8-bws.png");
      s = await next();
    } else if (it.kind === "interests") {
      await page.locator(".chip", { hasText: "cricket" }).click();
      await page.locator(".chip", { hasText: "music" }).click();
      await settle();
      await once("10-interests.png");
      s = await next();
    } else if (it.input === "single") {
      s = await clickOpt(it.options[Math.min(1, it.options.length - 1)].label);
    } else if (it.kind === "firm_resolve") {
      await page.locator("#main input[type=checkbox]").first().check();
      s = await next();
    } else {
      throw new Error("unexpected screen " + it.id);
    }
  }

  // 6. the reveal: house rules card
  await page.waitForSelector(".rules-card");
  await settle();
  await page.screenshot({ path: shot("11-house-rules.png") });
  await page.locator(".rule-more summary").first().click();     // open one topic's details
  await settle();
  await page.screenshot({ path: shot("12-house-rules-full.png"), fullPage: true });

  // edit one line from the card, then come back
  await page.locator(".rule-line", { hasText: "first alarm" }).click();
  await page.waitForSelector("text=Changing an answer");
  await settle();
  await page.screenshot({ path: shot("13-edit-from-card.png") });
  s = await clickOpt("Between 06:00 and 07:00");
  // a changed habit makes the earlier promise meaningless, so it is asked again
  if (!s.done && s.item.kind === "flex") {
    await page.screenshot({ path: shot("14-edit-followup.png") });
    await page.locator("#main .opt").nth(0).click();
  }
  await page.waitForSelector(".rules-card");
  await settle();

  // 7. send and confirmation
  await page.getByRole("button", { name: "Send my answers" }).click();
  await page.waitForSelector("text=Your answers are in");
  await settle();
  await page.screenshot({ path: shot("15-confirmation.png"), fullPage: true });

  // 8. 200% zoom check on the ruler-heavy screen: a fresh session at half the CSS width
  const zoom = await browser.newContext({ ...devices["Pixel 5"], viewport: { width: 196, height: 425 } });
  const zp = await zoom.newPage();
  await zp.emulateMedia({ reducedMotion: "reduce" });
  zp.on("pageerror", (e) => problems.push("zoom: " + e.message));
  await zp.goto(base + "/");
  await zp.waitForSelector("h1");
  await zp.screenshot({ path: shot("16-zoom200-intro.png"), fullPage: true });

  await browser.close();
  if (problems.length) {
    console.error("Problems:\n" + problems.join("\n"));
    process.exit(1);
  }
  console.log("saved screenshots to", __dirname);
})().catch((e) => { console.error(e); process.exit(1); });
