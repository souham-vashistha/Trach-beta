// Capture the warden console in three states (1440x900 @2x).
//
//   python -m trach.api --port 8765 &
//   node web/warden/screenshots/capture.js http://127.0.0.1:8765
//
// Runs a fresh placement, so do not point it at a draft you care about.
const { chromium } = require("playwright");
const path = require("path");

const base = process.argv[2] || "http://127.0.0.1:8765";
const shot = (name) => path.join(__dirname, name);
const getJSON = async (p, body) => (await fetch(base + p, body && {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
})).json();

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  const problems = [];
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
  page.on("pageerror", (e) => problems.push(e.message));

  await page.goto(base);
  await page.waitForSelector("#hostel-name:not(:empty)");
  await page.click("#btn-run");
  const confirm = page.locator("#modal-actions .btn-primary");
  if (await confirm.isVisible().catch(() => false)) await confirm.click();
  await page.waitForSelector(".tile");
  await page.waitForTimeout(4600);            // let the toast fade
  await page.screenshot({ path: shot("1-overview.png") });

  // Room card: a triple with something to discuss, else any room that needs a look.
  const state = await getJSON("/api/state");
  const rooms = state.rooms;
  const room = rooms.find((r) => r.capacity === 3 && r.flags.fragile)
    || rooms.find((r) => r.flags.needs_review) || rooms[0];
  await page.click(`.tile[data-room="${room.room_id}"] .plate`);
  await page.waitForSelector(".card-head");
  await page.screenshot({ path: shot("2-room-card.png") });

  // Blocked edit: search for a swap the engine refuses, then make it in the UI.
  const source = room.members[0].id;
  let target = null;
  let fewest = Infinity;
  for (const r of rooms.slice(0, 40)) {          // prefer a short, readable refusal
    if (r.room_id === room.room_id) continue;
    for (const m of r.members) {
      const v = await getJSON("/api/validate", { edit: ["swap", source, m.id] });
      if (!v.allowed && v.reasons.some((x) => x.includes("'s firm limit")) && v.reasons.length < fewest) {
        target = m.id;
        fewest = v.reasons.length;
      }
    }
  }
  if (!target) throw new Error("no blocked swap found");
  await page.click(`[data-edit="${source}"]`);
  await page.click(`[data-target-swap="${target}"]`);
  await page.waitForSelector(".verdict.no");
  await page.screenshot({ path: shot("3-edit-blocked.png") });

  await browser.close();
  if (problems.length) {
    console.error("Browser errors:\n" + problems.join("\n"));
    process.exit(1);
  }
  console.log("saved 3 screenshots to", __dirname);
})().catch((e) => { console.error(e); process.exit(1); });
