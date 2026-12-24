import { readdirSync, readFileSync, existsSync, mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import { chromium } from "playwright-core";

const FRONT = fileURLToPath(new URL("..", import.meta.url));
const VIEWPORT = { width: 1366, height: 768 };
const ROUND = 41;
const WARGAME = "w1";
const STEPS = ["waiting", "starting", "running", "ip-lost", "last-minute", "ending", "pending", "judged"];
const DWELL_MS = { waiting: 2_500, starting: 6_500, running: 5_000, "ip-lost": 5_000, "last-minute": 5_000, ending: 7_000, pending: 5_000, judged: 5_000 };
const RESULT_DWELL_MS = 5_000;
const SCORE_RENDER_MS = 800;
const SIDES = [["red", "attack"], ["blue", "defence"]];
const SEATS = ["opener", "joiner"];
const STRINGS = JSON.parse(readFileSync(new URL("../../strings/console.json", import.meta.url), "utf8"));
const START_LABEL = STRINGS["lobby.start"];
const STARTING_LABEL = STRINGS["phase.starting"];
const STARTING_COUNTER = new RegExp(`^${STRINGS["lobby.starting_elapsed"].replace("{seconds}", "\\d+")}$`);
const LABEL_SWITCH_MS = 150;
const START_TAKES_MS = 3_000;

const args = process.argv.slice(2);
const shotsAt = args.includes("--shots") ? args[args.indexOf("--shots") + 1] : "";

function chromiumPath() {
  if (process.env.CR_CHROMIUM) return process.env.CR_CHROMIUM;
  const root = join(homedir(), ".cache", "ms-playwright");
  const shells = existsSync(root) ? readdirSync(root).filter((name) => name.startsWith("chromium_headless_shell-")).sort().reverse() : [];
  for (const shell of shells) {
    const found = join(root, shell, "chrome-headless-shell-linux64", "chrome-headless-shell");
    if (existsSync(found)) return found;
  }
  return undefined;
}

function sampler() {
  const state = { step: "", armed: false, changes: [], last: null, setIn: {}, ready: "", watchFacts: false, watchResult: false, facts: [] };
  const beforeStart = new Set(["waiting", "starting"]);
  window.__layout = state;
  const box = (element, wide) => {
    const rect = element.getBoundingClientRect();
    const parts = wide ? [rect.left, rect.top, rect.width, rect.height] : [rect.top, rect.height];
    return parts.map((value) => Math.round(value)).join(",");
  };
  const consoleSlots = (out) => {
    const header = document.querySelector(".roundbar");
    if (header) out.header = box(header);
    document.querySelectorAll(".rail .rail-btn").forEach((element, index) => { out[`rail ${index}`] = `${box(element)} ${element.innerText.trim()}`; });
    const main = document.querySelector(".console-main");
    if (main) out.main = box(main);
    const memo = document.querySelector(".memo-fab");
    if (memo) out.memo = box(memo, true);
  };
  const headerFacts = () => [...document.querySelectorAll(".roundbar .roundbar-fact")].map((fact) => fact.firstElementChild?.textContent || fact.textContent || "").join(" | ");
  const resultSlots = (out) => {
    const hero = document.querySelector(".hero");
    if (hero) out.hero = box(hero);
    const judge = document.querySelector(".page-body .judge-wait");
    const judgeTop = judge ? judge.getBoundingClientRect().top : Infinity;
    const after = judge?.nextElementSibling;
    const judgeTakes = judge ? (after ? after.getBoundingClientRect().top - judgeTop : judge.getBoundingClientRect().height) : 0;
    const placed = (element, wide) => {
      const rect = element.getBoundingClientRect();
      const top = rect.top >= judgeTop ? rect.top - judgeTakes : rect.top;
      const parts = wide ? [rect.left, top, rect.width, rect.height] : [top, rect.height];
      return parts.map((value) => Math.round(value)).join(",");
    };
    [...document.querySelectorAll(".page-body .notice, .page-body .card, .page-body .task")].filter((element) => !element.closest(".judge-wait"))
      .forEach((element, index) => { out[`block ${index} ${element.className}`] = placed(element); });
    document.querySelectorAll(".page-body table").forEach((table, tableIndex) => {
      table.querySelectorAll("th").forEach((cell, index) => { out[`table ${tableIndex} column ${index}`] = placed(cell, true); });
    });
  };
  const read = () => {
    const out = {};
    if (state.ready === "console") consoleSlots(out);
    if (state.ready === "result") resultSlots(out);
    return out;
  };
  const tick = () => {
    if (state.watchFacts) {
      const facts = headerFacts();
      if (facts && !state.facts.includes(facts)) state.facts.push(facts);
    }
    if (!state.armed) {
      if (document.querySelector(".roundbar")) state.ready = "console";
      if (state.watchResult && document.querySelector(".hero")) state.ready = "result";
      state.armed = state.ready !== "";
    }
    if (state.armed) {
      const now = read();
      if (state.last) {
        const keys = new Set([...Object.keys(state.last), ...Object.keys(now)]);
        const bottomBefore = Math.max(0, ...Object.entries(state.last).filter(([key]) => key.startsWith("block ")).map(([, value]) => value.split(",").map(Number)).map(([top, height]) => top + height));
        const topOf = (key, value) => Number(value.split(",")[key.startsWith("table ") ? 1 : 0]);
        for (const key of keys) {
          const attachedBelow = state.ready === "result" && state.last[key] === undefined && now[key] !== undefined && /^(block|table) /.test(key) && topOf(key, now[key]) >= bottomBefore;
          const firstFill = attachedBelow || (/ card \d+$/.test(key) && (state.last[key] === undefined || state.last[key].endsWith(",0")));
          const was = state.last[key];
          const changedText = / head$/.test(key) && was !== undefined && now[key] !== undefined && !(now[key].startsWith(was) && now[key] !== was);
          const filledAtStart = / head$/.test(key) && was !== undefined && beforeStart.has(state.setIn[key] ?? "") && state.step === "running";
          if (state.last[key] !== now[key] && !firstFill && !changedText && !filledAtStart) state.changes.push({ step: state.step, slot: key, from: state.last[key] ?? "absent", to: now[key] ?? "absent" });
          if (state.last[key] !== now[key]) state.setIn[key] = state.step;
        }
      }
      if (!state.last) for (const key of Object.keys(now)) state.setIn[key] = state.step;
      state.last = now;
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

function signedIn() {
  localStorage.setItem("cr_signed_in", "1");
}

function cameFromTheRangePage({ round, wargame }) {
  localStorage.setItem(`cr.round.glimpse.${round}`, JSON.stringify({ round, phase: "created", matchup: "pvp", wargame, allocation: 12, operated: true }));
  localStorage.setItem(`cr.round.matchup.${round}`, "pvp");
  localStorage.setItem(`cr.wargame.takes_loot.${wargame}`, "1");
}

const FIRST_READS = [/\/(attack|defence)\/state\/$/, /\/versions\/$/, /\/score\/$/, /\/api\/allocations\/\d+\/$/];
const FIRST_READ_DELAYS_MS = [700, 400, 900, 300];
const FIRST_PAINT_WATCH_MS = 3_000;
const FIRST_PAINT_BATCH = 4;

async function slowFirstReads(page) {
  await page.route((url) => FIRST_READS.some((pattern) => pattern.test(url.pathname)), async (route) => {
    const index = FIRST_READS.findIndex((pattern) => pattern.test(new URL(route.request().url()).pathname));
    await new Promise((done) => setTimeout(done, FIRST_READ_DELAYS_MS[index] ?? 500));
    await route.continue().catch(() => undefined);
  });
}

async function watchFirstPaint(page, what) {
  await page.evaluate((watching) => { Object.assign(window.__layout, watching); }, what);
}

async function contextFor(browser, base, variant, sampled = true) {
  const context = await browser.newContext({ viewport: VIEWPORT });
  await context.addCookies([{ name: "mock_variant", value: variant, url: base }]);
  await context.addInitScript(signedIn);
  await context.addInitScript(cameFromTheRangePage, { round: ROUND, wargame: WARGAME });
  if (sampled) await context.addInitScript(sampler);
  return context;
}

async function switchTo(page, base, variant, step) {
  await page.context().addCookies([{ name: "mock_variant", value: variant, url: base }]);
  await page.evaluate((name) => { window.__layout.step = name; }, step);
}

async function shoot(page, name) {
  if (!shotsAt) return;
  mkdirSync(shotsAt, { recursive: true });
  await page.screenshot({ path: join(shotsAt, `${name}.png`) });
}

const SHOTS = {
  "blue joiner waiting": "r38-blue-waiting",
  "blue opener running": "r38-blue-running",
  "red opener ip-lost": "r38-red-two-ips-lost",
};

async function clickStart(page, problems) {
  const button = page.getByRole("button", { name: START_LABEL, exact: true });
  await button.waitFor({ timeout: 5_000 });
  await button.click();
  await page.waitForTimeout(LABEL_SWITCH_MS);
  const idle = await page.locator(".roundbar button").getByText(START_LABEL, { exact: true }).count();
  const counting = await page.locator(".roundbar").getByText(STARTING_COUNTER).count();
  const starting = await page.locator(".roundbar").getByText(STARTING_LABEL).count();
  if (idle || !counting) problems.push(`start: the header did not count the start's seconds within ${LABEL_SWITCH_MS} ms of the click`);
  if (starting) problems.push(`start: the header says "${STARTING_LABEL}"; it holds only the opponent, the time left and the forfeit`);
}

async function consoleRun(browser, base, colour, side, seat) {
  const name = `${colour} ${seat}`;
  const problems = [];
  const context = await contextFor(browser, base, `seq-${seat}-waiting`);
  const page = await context.newPage();
  await slowFirstReads(page);
  await page.route((url) => url.pathname.endsWith("/start/"), async (route) => {
    await new Promise((done) => setTimeout(done, START_TAKES_MS));
    await route.continue().catch(() => undefined);
  });
  await page.goto(`${base}/rounds/${ROUND}/${side}`);
  await page.evaluate(() => { window.__layout.step = "waiting"; });
  for (const step of STEPS) {
    if (step !== "waiting") await switchTo(page, base, `seq-${seat}-${step}`, step);
    if (step === "starting" && seat === "opener") await clickStart(page, problems);
    await page.waitForTimeout(DWELL_MS[step]);
    if (SHOTS[`${name} ${step}`]) await shoot(page, SHOTS[`${name} ${step}`]);
  }
  const changes = await page.evaluate(() => window.__layout.changes);
  await context.close();
  return { name: `${name} console`, problems, changes };
}

function watchResultFromFirstPaint() {
  Object.assign(window.__layout ?? {}, { step: "pending", watchResult: true });
}

async function resultRun(browser, base, colour, side, seat) {
  const context = await contextFor(browser, base, `seq-${seat}-pending`);
  await context.addInitScript(watchResultFromFirstPaint);
  const page = await context.newPage();
  await slowFirstReads(page);
  const scoreRead = page.waitForResponse((response) => response.url().endsWith("/score/"), { timeout: 10_000 }).catch(() => undefined);
  await page.goto(`${base}/rounds/${ROUND}/result?side=${side}`);
  await scoreRead;
  await page.waitForTimeout(SCORE_RENDER_MS);
  if (colour === "red" && seat === "opener") await shoot(page, "r38-result-first-read");
  await page.waitForTimeout(RESULT_DWELL_MS);
  await switchTo(page, base, `seq-${seat}-judged`, "judged");
  await page.waitForTimeout(RESULT_DWELL_MS);
  if (colour === "red" && seat === "opener") await shoot(page, "r38-result-judged");
  const tables = await page.evaluate(() => document.querySelectorAll(".page-body table").length);
  const changes = await page.evaluate(() => window.__layout.changes);
  await context.close();
  return { name: `${colour} ${seat} result`, problems: tables ? [] : ["result: no table rendered"], changes };
}

const FIRST_PAINT_STEPS = ["waiting", "starting", "running", "last-minute"];

async function headerFirstPaint(browser, base, colour, side, seat, step) {
  const context = await contextFor(browser, base, `seq-${seat}-${step}`);
  await context.addInitScript(() => { Object.assign(window.__layout ?? {}, { watchFacts: true, step: "first paint" }); });
  const page = await context.newPage();
  await slowFirstReads(page);
  await page.goto(`${base}/rounds/${ROUND}/${side}`);
  await page.waitForTimeout(FIRST_PAINT_WATCH_MS);
  const facts = await page.evaluate(() => window.__layout.facts);
  await context.close();
  const problems = facts.length > 1 ? [`header: the facts changed after the first paint: ${facts.join("  ->  ")}`] : [];
  return { name: `${colour} ${seat} header first paint ${step}`, problems, changes: [] };
}

async function resultFirstPaint(browser, base) {
  if (!shotsAt) return;
  const context = await contextFor(browser, base, "seq-opener-pending", false);
  const page = await context.newPage();
  await page.route((url) => url.pathname.endsWith("/score/"), async (route) => {
    await new Promise((done) => setTimeout(done, 1_500));
    await route.continue().catch(() => undefined);
  });
  await page.goto(`${base}/rounds/${ROUND}/result?side=attack`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".hero", { timeout: 5_000 }).catch(() => undefined);
  await page.waitForTimeout(200);
  await shoot(page, "r38-result-first-paint");
  await context.close();
}

const CREATE_LABEL = "만들기";
const RANGE_VARIANTS = ["allocation-free", "allocation-starting"];
const RANGE_ASKS = [["?problem=9", START_LABEL, "step"], ["?problem=7", START_LABEL, "step"], ["?matchup=pvp", CREATE_LABEL, "seat"]];

async function rangeRun(browser, base, variant, [search, label, asked]) {
  const context = await contextFor(browser, base, variant, false);
  const page = await context.newPage();
  await page.goto(`${base}/allocations/12${search}`);
  const button = page.getByRole("button", { name: label, exact: true });
  const problems = [];
  await button.waitFor({ timeout: 10_000 }).catch(() => problems.push(`range: no ${label} button`));
  await page.waitForTimeout(1_000);
  const inView = async (locator, what) => {
    const box = await locator.boundingBox({ timeout: 1_000 }).catch(() => null);
    if (!box) problems.push(`range: no ${what}`);
    else if (box.y + box.height > VIEWPORT.height) problems.push(`range: the ${what} ends at y=${Math.round(box.y + box.height)}, below the ${VIEWPORT.height} px view`);
  };
  await inView(button, `${label} button`);
  await inView(page.locator(`input[name=${asked}]`).last(), `last ${asked} choice`);
  await context.close();
  return { name: `range page ${variant} ${search}`, problems, changes: [] };
}

const CHECK_VARIANTS = [["staff-check", "staff-w2-check-open"], ["check-failed", "staff-w2-check-failed"]];
const ATTACK_GROUP = STRINGS["staff.wargame.check_group.attack_alerted"];

function checkPanelFindings(attackGroup) {
  const found = [];
  const wordsOf = (text) => text.split(/\s+/).filter((word) => /[가-힣]{2,}|[A-Za-z]{3,}/.test(word));
  for (const group of document.querySelectorAll("details.check-group")) {
    const title = group.querySelector(".check-group-title")?.textContent?.trim() ?? "";
    const words = new Set(wordsOf(title));
    for (const head of group.querySelectorAll("th")) {
      const text = head.textContent.trim();
      if (wordsOf(text).some((word) => words.has(word))) found.push(`group "${title}": header "${text}" repeats the group's word`);
    }
    for (const cell of group.querySelectorAll("td")) {
      if (cell.scrollWidth > cell.clientWidth + 1) found.push(`group "${title}": "${cell.textContent.trim().slice(0, 40)}" overflows its cell`);
    }
    if (title === attackGroup) {
      for (const row of group.querySelectorAll("tbody tr")) {
        const failed = row.querySelector(".tone-danger") !== null;
        if (!failed && !row.querySelector(".check-alert-name")) found.push(`group "${title}": passed row "${row.cells[0]?.textContent.trim()}" names no alert`);
      }
    }
  }
  for (const name of document.querySelectorAll(".check-alert-name")) {
    if (!/^(IDS|WAF) \S+/.test(name.textContent.trim())) found.push(`an alert row with no engine and rule: "${name.textContent.trim()}"`);
  }
  if (!document.querySelector("details.check-group")) found.push("no check group rendered");
  return found;
}

async function staffCheckRun(browser, base, variant, shot) {
  const context = await contextFor(browser, base, variant, false);
  const page = await context.newPage();
  await page.goto(`${base}/staff/wargames/w2?tab=check`);
  const problems = [];
  await page.waitForSelector("details.check-group", { timeout: 10_000 }).catch(() => problems.push("staff check: no check group within 10 s"));
  await page.evaluate(() => { for (const group of document.querySelectorAll("details.check-group")) group.open = true; });
  await page.waitForTimeout(300);
  problems.push(...await page.evaluate(checkPanelFindings, ATTACK_GROUP));
  const panel = page.locator(".check-groups");
  if (shotsAt && await panel.count()) {
    mkdirSync(shotsAt, { recursive: true });
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(shotsAt, `${shot}.png`), fullPage: true });
  }
  await context.close();
  return { name: `staff wargame check ${variant}`, problems, changes: [] };
}

function report(runs) {
  let failed = false;
  for (const run of runs) {
    const lines = [...run.problems, ...run.changes.map((change) => `${change.step}: ${change.slot} ${change.from} -> ${change.to}`)];
    console.log(`${lines.length ? "FAIL" : "ok  "} ${run.name}`);
    for (const line of lines.slice(0, 40)) console.log(`     ${line}`);
    if (lines.length > 40) console.log(`     ... ${lines.length - 40} more`);
    failed ||= lines.length > 0;
  }
  return failed;
}

const server = await createServer({ root: FRONT, configFile: join(FRONT, "vite.config.ts"), logLevel: "error", server: { port: 0, strictPort: false } });
await server.listen();
const base = (server.resolvedUrls?.local[0] ?? "").replace(/\/$/, "");
const browser = await chromium.launch({ executablePath: chromiumPath() });
let failed = true;
try {
  const runs = await Promise.all([
    ...SIDES.flatMap(([colour, side]) => SEATS.map((seat) => consoleRun(browser, base, colour, side, seat))),
    ...SIDES.flatMap(([colour, side]) => SEATS.map((seat) => resultRun(browser, base, colour, side, seat))),
    ...RANGE_VARIANTS.flatMap((variant) => RANGE_ASKS.map((ask) => rangeRun(browser, base, variant, ask))),
    ...CHECK_VARIANTS.map(([variant, shot]) => staffCheckRun(browser, base, variant, shot)),
    resultFirstPaint(browser, base).then(() => ({ name: "result first paint shot", problems: [], changes: [] })),
  ]);
  const firstPaints = SIDES.flatMap(([colour, side]) => SEATS.flatMap((seat) => FIRST_PAINT_STEPS.map((step) => () => headerFirstPaint(browser, base, colour, side, seat, step))));
  for (let at = 0; at < firstPaints.length; at += FIRST_PAINT_BATCH) {
    runs.push(...await Promise.all(firstPaints.slice(at, at + FIRST_PAINT_BATCH).map((run) => run())));
  }
  failed = report(runs);
} finally {
  await browser.close();
  await server.close();
}
process.exit(failed ? 1 : 0);
