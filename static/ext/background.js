// Kairo Fill - "Apply to all" in YOUR Chrome (your internet, your browser).
// Phase 1 (2026-11-10): Greenhouse, Lever, Ashby and simple one-page career sites. Workday comes in phase 2.
// Several jobs run at once, each in its own tab of one Kairo window. For each job (already approved by the supervisor):
// open the form, wait for it to load, fill it with Kairo's answers, submit when every required field is filled, type an
// emailed security code read from Gmail. When it gets stuck (a CAPTCHA, a question it cannot answer from your records, a
// form error) it does NOT close the tab: the filled form stays open, labelled with the company and role and what is left
// for you, a notification pops up, and the popup lists it. You finish that one thing and press Submit; Kairo sees the
// employer's confirmation and records it as submitted.
const ORIGIN = "__ORIGIN__";
const PARALLEL = 3;                                            // jobs filled at the same time (different companies)
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const rand = (a, b) => a + Math.random() * (b - a);
let stopFlag = false, running = false, winId = null;
const waiting = new Map();                                     // tabId -> {job, need, since, t0}

async function api(path, opts = {}) {
  const r = await fetch(ORIGIN + path, { credentials: "include", headers: { "Content-Type": "application/json" }, ...opts });
  const d = await r.json().catch(() => ({}));
  if (r.status === 401) throw new Error("not signed in to Kairo in this Chrome - open Kairo, sign in, then try again");
  if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "HTTP " + r.status);
  return d;
}
let runState = {};
async function setRun(patch) {
  runState = { ...runState, ...patch, at: Date.now(),
    waiting: [...waiting.entries()].map(([tabId, w]) => ({ tabId, company: w.job.company, title: w.job.title, need: w.need, since: w.since, job: w.job, t0: w.t0 })) };
  await chrome.storage.local.set({ run: runState });
  const n = waiting.size;
  chrome.action.setBadgeText({ text: n ? String(n) : "" });
  chrome.action.setBadgeBackgroundColor({ color: "#ff8a3d" });
  return runState;
}
async function inMain(tabId, func, args = []) {
  await chrome.scripting.executeScript({ target: { tabId }, files: ["core.js"], world: "MAIN" });
  const [r] = await chrome.scripting.executeScript({ target: { tabId }, world: "MAIN", func, args });
  return r ? r.result : undefined;
}
function waitLoad(tabId, ms = 45000) {
  return new Promise((res) => {
    let done = false;
    const finish = () => { if (!done) { done = true; chrome.tabs.onUpdated.removeListener(l); res(); } };
    const l = (id, info) => { if (id === tabId && info.status === "complete") finish(); };
    chrome.tabs.onUpdated.addListener(l);
    chrome.tabs.get(tabId).then((t) => { if (t.status === "complete") finish(); }).catch(finish);
    setTimeout(finish, ms);
  });
}
const filled = (f) => {
  const v = f.value;
  if (f.kind === "combobox") return !!v && !/^(select|choose)\.*$/i.test(String(v).trim());
  if (Array.isArray(v)) return v.length > 0;
  if (typeof v === "boolean") return v;
  return !!String(v ?? "").trim();
};
async function scan(tabId) {
  const fields = (await inMain(tabId, () => JarvisFillCore.scan())) || [];
  for (const f of fields) if (f.kind === "combobox" && !(f.options || []).length)
    f.options = (await inMain(tabId, (id) => JarvisFillCore.comboOptions(id), [f.id])) || [];
  return fields;
}
async function scanUntilForm(tabId, seconds = 30) {            // Ashby & co. show "Fetching application form..." first
  let fields = [];
  for (let i = 0; i < seconds / 2.5; i++) {
    try { fields = await scan(tabId); } catch (e) { fields = []; }
    if (fields.length >= 2) return fields;
    await sleep(2500);
  }
  return fields;
}
let shotLock = Promise.resolve();
async function shot(tabId) {                                   // one screenshot at a time (it needs the tab in front)
  const run = shotLock.then(async () => {
    try {
      const t = await chrome.tabs.get(tabId);
      await chrome.tabs.update(tabId, { active: true });
      await sleep(500);
      const url = await chrome.tabs.captureVisibleTab(t.windowId, { format: "jpeg", quality: 45 });
      return url.split(",")[1];
    } catch (e) { return null; }
  });
  shotLock = run.catch(() => null);
  return run;
}
async function kairoWindow() {
  if (winId !== null) { try { await chrome.windows.get(winId); return winId; } catch (e) { winId = null; } }
  const w = await chrome.windows.create({ url: "about:blank", focused: false, width: 1280, height: 900 });
  winId = w.id;
  return winId;
}
async function report(job, state, reason, extra = {}) {
  try { await api("/api/fill/result", { method: "POST", body: JSON.stringify({ key: job.key, state, reason, url: job.url, ...extra }) }); } catch (e) {}
}

// ---------------------------------------------------------------- hand-off: the filled tab waits for you
async function banner(tabId, text) {
  try {
    await chrome.scripting.executeScript({ target: { tabId }, world: "MAIN", args: [text], func: (msg) => {
      let b = document.getElementById("kairo-handoff");
      if (!b) {
        b = document.createElement("div"); b.id = "kairo-handoff";
        b.style.cssText = "position:fixed;z-index:2147483647;left:12px;right:12px;top:12px;padding:12px 16px;border-radius:12px;" +
          "background:#ff8a3d;color:#1a0d00;font:600 15px system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.35)";
        document.documentElement.appendChild(b);
      }
      b.textContent = msg;
      if (!document.title.startsWith("⚠ ")) document.title = "⚠ " + document.title;
    } });
  } catch (e) {}
}
async function handOff(tabId, job, need, t0, used) {
  waiting.set(tabId, { job, need, since: Date.now(), t0 });
  await banner(tabId, `Kairo: ${job.company} - ${job.title}. Everything else is filled. Your part: ${need}, then press Submit.`);
  await report(job, "needs_you", `waiting for you in Kairo's Chrome window: ${need}`, { answers_used: used, elapsed_s: Math.round((Date.now() - t0) / 1000), shot: await shot(tabId) });
  try {
    chrome.notifications.create("kairo-" + tabId, { type: "basic", iconUrl: "icon.png", title: `Kairo needs you: ${job.company}`,
      message: `${job.title} - ${need}. Everything else is filled.`, priority: 2 });
  } catch (e) {}
  await setRun({});
}
async function watchWaiting() {                                // sees when you submitted a handed-off tab
  for (const [tabId, w] of [...waiting.entries()]) {
    let s = null;
    try { s = (await inMain(tabId, () => JarvisFillCore.signals())) || {}; } catch (e) {
      try { await chrome.tabs.get(tabId); continue; } catch (e2) {                  // tab closed by you
        waiting.delete(tabId);
        await report(w.job, "needs_you", "you closed the tab before it was submitted");
        continue;
      }
    }
    if (s && s.success) {
      waiting.delete(tabId);
      await report(w.job, "submitted", "submitted by you after Kairo filled it (" + w.need + ")", { elapsed_s: Math.round((Date.now() - w.t0) / 1000), shot: await shot(tabId) });
      const r = (runState.results || []).find((x) => x.key === w.job.key);
      if (r) { r.state = "submitted"; r.reason = "you finished it"; }
      setTimeout(() => chrome.tabs.remove(tabId).catch(() => {}), 4000);
    } else if (s && s.code_needed && !w.codeTried) {           // a code was emailed after your Submit
      w.codeTried = true;
      const c = await api(`/api/fill/code?since=${w.since / 1000 - 30}`, { method: "POST" }).catch(() => ({}));
      if (c.code) { await inMain(tabId, (code) => JarvisFillCore.enterCode(code), [c.code]); await sleep(1000); await inMain(tabId, () => JarvisFillCore.clickSubmit()); }
    } else {
      await banner(tabId, `Kairo: ${w.job.company} - ${w.job.title}. Everything else is filled. Your part: ${w.need}, then press Submit.`);
    }
  }
  await setRun({});
}
chrome.storage.local.get("run").then(({ run = {} }) => {      // the worker restarted: pick up the tabs still waiting for you
  runState = run;
  for (const w of run.waiting || []) if (w.job) waiting.set(w.tabId, { job: w.job, need: w.need, since: w.since, t0: w.t0 || w.since });
  if (run.running) runState.running = false;
});
chrome.alarms.create("kairo-watch", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((a) => { if (a.name === "kairo-watch" && waiting.size) watchWaiting(); });
chrome.notifications.onClicked.addListener((id) => {
  const tabId = Number(id.replace("kairo-", ""));
  chrome.tabs.get(tabId).then((t) => { chrome.windows.update(t.windowId, { focused: true }); chrome.tabs.update(tabId, { active: true }); }).catch(() => {});
});

// ---------------------------------------------------------------- one job
async function applyOne(job, auto) {
  const t0 = Date.now();
  const w = await kairoWindow();
  const tab = await chrome.tabs.create({ windowId: w, url: job.url, active: false });
  let used = [];
  const elapsed = () => Math.round((Date.now() - t0) / 1000);
  const done = async (state, reason, keep = false) => {
    const pic = await shot(tab.id);
    await report(job, state, reason, { answers_used: used, elapsed_s: elapsed(), shot: pic });
    if (!keep) { try { await chrome.tabs.remove(tab.id); } catch (e) {} }
    return { key: job.key, company: job.company, title: job.title, state, reason, elapsed_s: elapsed() };
  };
  const wait = async (need) => {                              // keep the filled tab open for you
    await handOff(tab.id, job, need, t0, used);
    return { key: job.key, company: job.company, title: job.title, state: "waiting_you", reason: need, elapsed_s: elapsed(), tabId: tab.id };
  };
  const siteOk = async () => {                               // Kairo guard: act only on the employer's ATS / careers site
    try { const h = new URL((await chrome.tabs.get(tab.id)).url).hostname.toLowerCase();
      return (job.allowed || []).some((a) => h === a || h.endsWith("." + a)); } catch (e) { return false; }
  };
  try {
    await waitLoad(tab.id); await sleep(2500);
    if (!(await siteOk())) return done("needs_you", "blocked by Kairo guard: the page moved to a site that is not the employer's application");
    let fields = await scanUntilForm(tab.id, 12);
    if (fields.length < 2) {                                  // job pages that show the form only after "Apply" / "Application"
      const clicked = await inMain(tab.id, () => {
        const b = [...document.querySelectorAll("a,button,[role=tab]")].find((x) => /^\s*(apply|apply now|apply for this (job|position|role)|application|i'?m interested|submit application)\s*$/i.test(x.innerText || ""));
        if (b) { b.click(); return true; } return false;
      });
      if (clicked) { await sleep(2000); await waitLoad(tab.id); fields = await scanUntilForm(tab.id, 30); }
    }
    if (fields.length < 2) {                                  // the form sits in an iframe from the applicant-tracking site
      const src = await inMain(tab.id, () => { const f = [...document.querySelectorAll("iframe")].find((x) => /greenhouse|lever\.co|ashbyhq|smartrecruiters|workable|icims/i.test(x.src || "")); return f ? f.src : null; });
      if (src) { await chrome.tabs.update(tab.id, { url: src }); await waitLoad(tab.id); fields = await scanUntilForm(tab.id, 30); }
    }
    const sig0 = (await inMain(tab.id, () => JarvisFillCore.signals())) || {};
    if (sig0.closed) return done("closed", "the posting is closed");
    if (fields.length < 2) return sig0.password ? wait("sign in or create an account on this site") : done("needs_you", "no application form found after waiting 30 seconds");
    if (!(await siteOk())) return done("needs_you", "blocked by Kairo guard: the page moved to a site that is not the employer's application");
    const title = (await chrome.tabs.get(tab.id)).title || "";
    const r = await api("/api/fill/resolve", { method: "POST", body: JSON.stringify({ url: job.url, title, fields, key: job.key, auto: true }) });
    await inMain(tab.id, (a) => JarvisFillCore.fill(a), [r.answers || []]);
    used = (r.answers || []).filter((a) => !a.file).map((a) => ({ label: (fields.find((f) => f.id === a.id) || {}).label || a.id,
      answer: String(a.option || a.value || (a.options || []).join(", ") || (a.check ? "checked" : "")).slice(0, 300) }));
    let unresolved = [...(r.unresolved || [])];
    await sleep(rand(1500, 2500));
    for (let round = 0; round < 2; round++) {                 // questions that appear only after earlier answers
      const known = new Set(fields.map((f) => f.id));
      const now = await scan(tab.id);
      const fresh = now.filter((f) => !known.has(f.id));
      if (!fresh.length) break;
      fields = now;
      const r2 = await api("/api/fill/resolve", { method: "POST", body: JSON.stringify({ url: job.url, title, fields: fresh, key: job.key, auto: true }) });
      await inMain(tab.id, (a) => JarvisFillCore.fill(a), [r2.answers || []]);
      unresolved = unresolved.concat(r2.unresolved || []);
      await sleep(1500);
    }
    const after = await scan(tab.id);
    const missing = after.filter((f) => f.required && !filled(f)).map((f) => f.label).slice(0, 4);
    const left = [...unresolved.map((u) => u.label), ...missing].filter(Boolean);
    if (left.length) return wait("answer " + [...new Set(left)].slice(0, 4).map((x) => `"${String(x).slice(0, 80)}"`).join(", "));
    if (!auto) return wait("auto-submit is off in Kairo - check the form");
    if (job.submit === false) return done("needs_you", "demo account: filled every field and stopped before Submit - the demo candidate is fictional, so Kairo never applies to a real employer", true);
    const visibleCaptcha = await inMain(tab.id, () => !![...document.querySelectorAll("iframe")].find((f) => /recaptcha\/(api2|enterprise)\/anchor|hcaptcha|turnstile/i.test(f.src || "") && f.getBoundingClientRect().height > 40));
    if (visibleCaptcha) return wait("tick the CAPTCHA");
    await sleep(rand(3000, 6000));                            // a person looks the form over before submitting
    if (!(await siteOk())) return done("needs_you", "blocked by Kairo guard: not the employer's application site at Submit time");
    const since = Date.now() / 1000;
    if (!(await inMain(tab.id, () => JarvisFillCore.clickSubmit()))) return wait("press the Submit button (Kairo could not find it)");
    let codeTried = false;
    for (let i = 0; i < 90; i++) {
      await sleep(1000);
      let s;
      try { s = (await inMain(tab.id, () => JarvisFillCore.signals())) || {}; } catch (e) { continue; }   // page is navigating
      if (s.success) return done("submitted", "submitted; the employer's confirmation appeared");
      if (s.code_needed && !codeTried) {
        codeTried = true;
        const c = await api(`/api/fill/code?since=${since}`, { method: "POST" }).catch(() => ({}));
        if (c.code) { await inMain(tab.id, (code) => JarvisFillCore.enterCode(code), [c.code]); await sleep(rand(800, 1500));
                      await inMain(tab.id, () => JarvisFillCore.clickSubmit()); continue; }
        return wait("type the security code the site emailed you");
      }
      if (s.challenge && i > 3) return wait("solve the CAPTCHA");
      if (i >= 8 && (s.errors || []).length) return wait("fix: " + s.errors.slice(0, 2).join(" | ").slice(0, 160));
    }
    return wait("check the page - Submit was pressed but no confirmation appeared");
  } catch (e) {
    return wait("Kairo hit an error (" + String(e.message || e).slice(0, 120) + ") - check the form");
  }
}

// ---------------------------------------------------------------- the run: PARALLEL jobs at a time
async function runAll(limit = 0) {
  if (running) return;
  running = true; stopFlag = false;
  const results = [];
  try {
    await setRun({ running: true, total: null, done: 0, results: [], current: [], error: null, started: Date.now(), finished: null });
    const q = await api("/api/fill/queue" + (limit ? `?limit=${limit}` : ""));
    const jobs = q.jobs || [];
    await setRun({ total: jobs.length, auto: q.auto_submit, note: jobs.length ? null : "no approved jobs to apply to right now" });
    let next = 0;
    const current = new Set();
    const worker = async (slot) => {
      await sleep(slot * rand(4000, 8000));                    // stagger the starts
      while (!stopFlag && next < jobs.length) {
        const job = jobs[next++];
        current.add(`${job.company} - ${job.title}`); await setRun({ current: [...current] });
        const res = await applyOne(job, q.auto_submit);
        current.delete(`${job.company} - ${job.title}`);
        results.push(res);
        await setRun({ done: results.length, results, current: [...current] });
        if (!stopFlag && next < jobs.length) await sleep(rand(6000, 15000));
      }
    };
    await Promise.all(Array.from({ length: Math.min(PARALLEL, jobs.length) }, (_, i) => worker(i)));
    await setRun({ running: false, current: [], finished: Date.now() });
  } catch (e) {
    await setRun({ running: false, error: String(e.message || e) });
  } finally {
    running = false;
  }
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (msg.cmd === "start") { runAll(msg.limit || 0); reply({ ok: true }); }
  else if (msg.cmd === "stop") { stopFlag = true; reply({ ok: true }); }
  else if (msg.cmd === "goto") {
    chrome.tabs.get(msg.tabId).then((t) => { chrome.windows.update(t.windowId, { focused: true }); chrome.tabs.update(msg.tabId, { active: true }); })
      .catch(() => { waiting.delete(msg.tabId); setRun({}); });
    reply({ ok: true });
  }
  else if (msg.cmd === "fill") {
    chrome.tabs.query({ active: true, currentWindow: true }).then(([t]) =>
      chrome.scripting.executeScript({ target: { tabId: t.id }, files: ["fill.js"], world: "MAIN" })).then(() => reply({ ok: true }));
    return true;
  }
  return false;
});
setInterval(() => { chrome.storage.local.get("run"); if (waiting.size) watchWaiting(); }, 15000);   // keeps the worker awake; checks your tabs
