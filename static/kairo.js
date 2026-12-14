// Kairo: theme toggle, the 24-Hour Jobs screen (daily 6 AM run), and the voice assistant ("Hey Kairo").
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const S = window.JarvisStatus;
  const store = { get: (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } },
                  set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} } };
  async function api(path, opts = {}) {
    const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : (data.detail ? JSON.stringify(data.detail) : "HTTP " + res.status));
    return data;
  }

  // ------------------------------------------------------------ theme (dark by default; remembered on this device)
  const setTheme = (t) => { document.documentElement.dataset.theme = t; store.set("kairo_theme", t);
    $("#themebtn").title = t === "dark" ? "Switch to the light theme" : "Switch to the dark theme";
    $("#themebtn").textContent = t === "dark" ? "☀" : "☾"; };
  setTheme(document.documentElement.dataset.theme === "light" ? "light" : "dark");
  $("#themebtn").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");

  // ------------------------------------------------------------ 24-Hour Jobs
  const PT = { timeZone: "America/Los_Angeles" };
  const hhmm = (t) => t ? new Date(t * 1000).toLocaleTimeString([], { ...PT, hour: "numeric", minute: "2-digit" }) + " PT" : "–";
  const dayT = (t) => t ? new Date(t * 1000).toLocaleString([], { ...PT, month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) + " PT" : "–";
  const ago = (iso) => { if (!iso) return "time not confirmed"; const h = (Date.now() - Date.parse(iso)) / 3.6e6;
    return h < 1 ? `${Math.max(1, Math.round(h * 60))} min ago` : `${Math.round(h)} h ago`; };
  const left = (t) => { const h = (t * 1000 - Date.now()) / 3.6e6; return h <= 0 ? "moving now" : h < 1 ? `moves in ${Math.round(h * 60)} min` : `moves in ${Math.round(h)} h`; };
  const secs = (t) => { if (!t) return ""; const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s`; };
  const COLS = [["analyzing", "Analyzing", "col-yellow", "Verified posting · reading the requirements"],
    ["building", "Building resume", "col-blue", "One at a time · same as a single Build resume"],
    ["ready", "Resume ready", "col-teal", "The supervising agent decides apply / skip / hold, then Kairo applies right away"],
    ["applied", "Applied", "col-green", "Submitted within the 24 hours - tracked on the Application Dashboard"],
    ["attention", "Needs attention", "col-red", "A step failed or the job did not pass - the real reason is on the card"]];
  let fresh = null, ftimer = null, tick = null;

  async function loadAuto24() {
    try { const s = await api("/api/apply/settings"); $("#auto24").checked = !!s.auto_apply_24h; } catch (e) {}
  }
  $("#auto24").onchange = async (e) => {
    const on = e.target.checked;
    if (on && !confirm("Auto-apply 24-hour jobs?\n\nRight after each resume is built, the supervising agent decides apply / skip / hold and Kairo submits the ones it approves - without asking you. A submitted application cannot be taken back.")) { e.target.checked = false; return; }
    try { await api("/api/apply/settings", { method: "POST", body: JSON.stringify({ auto_apply_24h: on }) }); }
    catch (err) { e.target.checked = !on; }
  };
  let auto24Loaded = false;
  async function loadFresh() {
    if (!auto24Loaded) { auto24Loaded = true; loadAuto24(); }
    try { fresh = await api("/api/fresh"); } catch (e) { if (window.kShow) kShow($("#freshstatus")); $("#freshstatus").className = "status err"; $("#freshstatus").textContent = e.message; return; }
    $("#freshcount").textContent = fresh.jobs.length ? String(fresh.jobs.length) : "";
    if ($("#view-fresh").classList.contains("on")) renderFresh();
  }
  function renderFresh() {
    if (!fresh) return;
    const d = fresh.daily || {}, q = fresh.queue || {}, jobs = fresh.jobs || [], lr = d.last_run || {};
    const ready = jobs.filter((j) => j.stage === "ready").length, applied = jobs.filter((j) => j.stage === "applied").length;
    $("#freshkpis").innerHTML = `<div class="kpi"><b>${jobs.length}</b><span>fresh postings</span></div>` +
      `<div class="kpi"><b>${ready}</b><span>resumes ready</span></div>` + `<div class="kpi"><b>${applied}</b><span>applied</span></div>` +
      `<div class="kpi"><b>${d.paused ? "Paused" : hhmm(d.next_run)}</b><span>${d.paused ? "daily run" : "next daily run"}</span></div>` +
      (lr.total_usd != null ? `<div class="kpi"><b>$${Number(lr.total_usd).toFixed(2)}</b><span>last run cost (list price)</span></div>` : "");
    $("#dailypause").textContent = d.paused ? "Resume daily run" : "Pause daily run";
    $("#dailyrun").disabled = !!d.running;
    $("#dailyretry").hidden = !(q.failed && !q.running);
    $("#dailyretry").textContent = `Retry failed (${q.failed || 0})`;
    const st = $("#freshstatus");
    st.className = "status" + (lr.state === "failed" ? " err" : " ok");
    st.textContent = d.running ? "Searching the job feeds and verifying posting times…"
      : lr.state === "failed" ? `Last run failed: ${lr.error || "unknown error"}`
      : lr.started ? `Last run ${dayT(lr.started)} by ${lr.by || "schedule"}: ${(lr.stats || {}).kept ?? 0} new postings from the last 24 h` +
        `${(lr.stats || {}).unverified ? ` · ${lr.stats.unverified} skipped (posting time could not be verified)` : ""}` +
        `${lr.state === "preparing" ? " · preparing them now" : lr.state === "done" ? ` · ${lr.built || 0} resumes built` : ""}`
      : `No daily run yet. It runs every day at ${d.hour_pt || 6}:00 AM Pacific - or press Run now.`;
    if (window.kFold) { if (d.running || lr.state === "failed") kShow(st); else kFold(st, "fresh"); }
    activity(q);
    const board = $("#freshboard"); board.innerHTML = "";
    for (const [key, name, cls, note] of COLS) {
      const list = jobs.filter((j) => j.stage === key);
      const col = document.createElement("section"); col.className = "column " + cls;
      col.innerHTML = `<div class="column-heading"><h3>${name}${window.kInfo ? kInfo(note, "About " + name) : ""}</h3><span class="count">${list.length}</span></div>`;
      if (!list.length) col.insertAdjacentHTML("beforeend", '<div class="empty">Nothing here</div>');
      list.forEach((j) => col.append(card(j)));
      board.append(col);
    }
    runBox(d);
  }
  function card(j) {
    const n = document.createElement("article"); n.className = "job-card"; n.tabIndex = 0;
    const working = !!j.working_since, a = j.application || {};
    const ap = a.apply || {}, sv = a.supervisor || {};
    const SV = { apply: "Supervisor: apply", skip: "Supervisor: skip", hold: "Supervisor: holding for you" };
    const tag = j.stage === "applied" ? `Applied${a.applied_at ? " " + dayT(a.applied_at) : ""}`
      : j.stage === "ready" ? (ap.state === "running" ? "Applying now" : ap.state === "queued" ? "Queued to apply" : sv.decision ? SV[sv.decision] : `ATS ${a.ats_match ?? "–"}${a.quality ? " · Q " + Math.round(a.quality) : ""}`)
      : j.stage === "attention" ? (j.error ? "Failed" : j.screening === "rejected" ? "Rejected" : j.screening === "needs_review" ? "Needs review" : "Low fit")
      : working ? (j.stage === "building" ? "Building now" : "Analyzing now") : j.queued ? "Queued" : j.stage === "building" ? "Waiting to build" : "Waiting";
    n.innerHTML = `<p class="company">${esc(j.company)}</p><h4>${esc(j.title)}</h4><p class="loc">${esc((j.location || "Location not stated").split(";")[0])}</p>` +
      (working ? `<div class="prog"><i style="width:${j.stage === "building" ? 65 : 30}%"></i></div>` : "") +
      `<div class="cmeta"><span class="tag">${esc(tag)}</span><span title="${esc(j.posted_ts_source || "")}">posted ${esc(ago(j.posted_ts))}${j.posted_precision === "date" ? " (date only)" : ""}</span></div>` +
      `<p class="muted tiny">${esc(left(j.fresh_until))} · verified by ${esc(j.posted_ts_source || "–")}${working ? " · " + secs(j.working_since) : ""}</p>` +
      (j.stage === "attention" ? `<p class="muted tiny">Why: ${esc(j.error || j.screening_reason || "outside your target roles (fit gate)")}</p>` : "") +
      (sv.decision && j.stage !== "applied" ? `<p class="muted tiny">${esc(SV[sv.decision])}: ${esc(sv.reason || "")}</p>` : "") +
      (ap.state && !["submitted", "running", "queued"].includes(ap.state) && !String(ap.state).startsWith("supervisor") && j.stage === "ready" ? `<p class="muted tiny">Apply: ${esc(ap.reason || ap.state)}</p>` : "");
    const act = document.createElement("div"); act.className = "card-actions";
    const btn = (label, cls, fn) => { const b = document.createElement("button"); b.className = cls; b.textContent = label; b.onclick = (e) => { e.stopPropagation(); fn(b); }; act.append(b); };
    if (j.stage === "ready" || j.stage === "applied") { btn("View", "quiet", () => window.JarvisBoard.openApp(j.key)); btn("Download", "quiet", () => window.JarvisBoard.download(j.key, "resume")); }
    if (j.stage === "ready" && ["hold", "skip"].includes(sv.decision)) btn("Apply anyway", "primary", async (b) => { b.disabled = true;
      try { await window.JarvisBoard.approve([j.key], b); } finally { loadFresh(); } });
    if (j.stage === "attention" && j.error) btn("Retry", "primary", async (b) => { b.disabled = true; await api("/api/daily/retry", { method: "POST" }).catch(() => {}); loadFresh(); });
    btn("Details", "quiet", () => window.JarvisBoard.openJob(j.key));
    if (j.apply_url) { const l = document.createElement("a"); l.className = "btn apply"; l.href = j.apply_url; l.target = "_blank"; l.rel = "noopener"; l.textContent = "Posting ↗"; l.onclick = (e) => e.stopPropagation(); act.append(l); }
    n.append(act);
    n.onclick = () => (j.stage === "ready" || j.stage === "applied" ? window.JarvisBoard.openApp(j.key) : window.JarvisBoard.openJob(j.key));
    return n;
  }
  function activity(q) {
    const box = $("#freshactivity");
    if (!q.running) { box.hidden = true; return; }
    box.hidden = false;
    const i = (q.done || 0) + 1;
    const set = () => { $("#freshactivitytext").textContent = `Daily run · job ${Math.min(i, q.total)} of ${q.total}` +
      (q.current ? ` · ${q.current} · ${secs(q.current_started)}` : " · starting") + (q.failed ? ` · ${q.failed} failed` : ""); };
    set(); clearInterval(tick); tick = setInterval(set, 1000);
  }
  function runBox(d) {
    const h = (d.history || []).slice().reverse();
    if (!h.length) { $("#freshrunbody").textContent = "No runs yet."; return; }
    const row = (r) => { const s = r.stats || {};
      return `<tr><td>${esc(dayT(r.started))}</td><td>${esc(r.by || "")}</td><td>${s.found ?? "–"}</td><td>${s.kept ?? "–"}</td>` +
        `<td>${s.unverified ?? "–"}</td><td>${s.older ?? "–"}</td><td>${s.already ?? "–"}</td><td>${r.built ?? "–"}</td><td>${r.failed ?? "–"}</td>` +
        `<td>${r.total_usd != null ? "$" + Number(r.total_usd).toFixed(3) : r.state === "preparing" ? "running…" : "–"}${r.usd_per_job != null ? ` <span class="muted">($${Number(r.usd_per_job).toFixed(3)}/job)</span>` : ""}</td>` +
        `<td>${esc(r.state || "")}${r.error ? ": " + esc(r.error) : ""}</td></tr>`; };
    $("#freshrunbody").innerHTML = `<table><tr><th>Started</th><th>By</th><th>Found</th><th>New (24 h)</th><th>Time not verified</th><th>Older</th>` +
      `<th>Already on board</th><th>Built</th><th>Failed</th><th>LLM cost</th><th>State</th></tr>${h.map(row).join("")}</table>` +
      `<p class="muted tiny">Cap: ${d.cap} new postings per run. Cost = every LLM call of the run at list prices (free tiers cost $0 in practice).</p>`;
  }
  $("#dailyrun").onclick = async (e) => {
    e.target.disabled = true; S.start("Daily run (Job Search)");
    try { await api("/api/daily/run", { method: "POST" }); S.note("searching the feeds and verifying posting times"); setTimeout(loadFresh, 1500); watch(); }
    catch (err) { S.fail(err.message); e.target.disabled = false; }
  };
  $("#dailypause").onclick = async () => { const p = !(fresh && fresh.daily && fresh.daily.paused);
    try { await api("/api/daily/pause", { method: "POST", body: JSON.stringify({ paused: p }) }); S.note(p ? "Daily run paused" : "Daily run resumed"); loadFresh(); } catch (e) { S.fail(e.message); } };
  $("#dailyretry").onclick = async () => { try { await api("/api/daily/retry", { method: "POST" }); loadFresh(); watch(); } catch (e) { S.fail(e.message); } };
  function watch() { clearInterval(ftimer); ftimer = setInterval(() => { loadFresh(); if (window.JarvisBoard) window.JarvisBoard.reload(); }, 8000); }
  document.addEventListener("jarvis:view", (e) => { if (e.detail === "fresh") { loadFresh(); watch(); } else if (ftimer) { clearInterval(ftimer); ftimer = null; } });
  document.addEventListener("jarvis:auth", (e) => { if (e.detail === "owner") loadFresh(); });

  // ------------------------------------------------------------ voice: "Hey Kairo" from any screen + hold to talk
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const WAKE = /\b(hey|hi|ok|okay)[,!.]?\s+(kairo|cairo|kyro|kiro|kyrie|kai ?ro|chiro|caro|kero|keiro|kairos)\b/i;
  const NEVER = /\b(submit|approve|approval|send (the|my|this) application|apply (to|for) (this|it|them|all)|auto ?apply)\b/i;
  let cfg = { elevenlabs: false }, wakeOn = false, rec = null, hearing = false, busy = false;
  const vs = (t) => { $("#vp-status").textContent = t; };
  $("#voicebtn").onclick = () => { $("#voicepanel").hidden = !$("#voicepanel").hidden; };
  $("#vp-close").onclick = () => { $("#voicepanel").hidden = true; };
  api("/api/voice/config").then((c) => { cfg = c; }).catch(() => {});

  async function say(text) {
    const t = String(text || "").slice(0, 900); if (!t) return;
    if (cfg.elevenlabs) {
      try { const r = await fetch("/api/voice/say", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: t }) });
        if (r.ok) { const a = new Audio(URL.createObjectURL(await r.blob())); pauseWake(); a.onended = resumeWake; await a.play(); return; } } catch (e) {}
    }
    if (window.speechSynthesis) { const u = new SpeechSynthesisUtterance(t); u.rate = 1.03; pauseWake(); u.onend = resumeWake; speechSynthesis.speak(u); }
  }
  function speakAnswer(e) { if (lastVoiceAsk && Date.now() - lastVoiceAsk < 180000) { lastVoiceAsk = 0; say(e.detail); } }
  let lastVoiceAsk = 0;
  document.addEventListener("kairo:answer", speakAnswer);

  const VIEWS = [[/24|twenty.?four|fresh|daily/i, "fresh", "24-Hour Jobs"], [/application dashboard|dashboard|email|mail/i, "mail", "Application Dashboard"],
    [/resume/i, "apps", "the Resume page"], [/\bjobs?\b|job board/i, "jobs", "the Jobs board"], [/assistant|chat/i, "assistant", "the Assistant"]];
  async function handle(cmd) {
    const c = (cmd || "").trim();
    if (!c) { say("Yes? I'm listening."); return; }
    vs(`Heard: “${c}”`);
    if (NEVER.test(c)) { say("I can't approve or submit applications by voice. Open the Resume page and click Approve on the card."); return; }
    const nav = c.match(/\b(open|show|go to|take me to|switch to)\b/i);
    if (nav) for (const [re, v, name] of VIEWS) if (re.test(c)) { window.showView && window.showView(v); say(`Opening ${name}.`); return; }
    if (/\b(light|dark) (theme|mode)\b/i.test(c)) { const t = /light/i.test(c) ? "light" : "dark"; setTheme(t); say(`Switched to the ${t} theme.`); return; }
    if (/\b(run|start) (the )?daily run\b|\brun now\b/i.test(c)) { $("#dailyrun").click(); window.showView && window.showView("fresh"); say("Starting the daily run. I'll find postings from the last 24 hours."); return; }
    if (/\b(find|search for) (new )?(jobs|internships)\b/i.test(c) && !/\b(about|which|with)\b/i.test(c)) { window.showView && window.showView("jobs"); $("#findjobs").click(); say("Searching for new jobs."); return; }
    if (/\b(status|summary|what('?s| is) new|today)\b/i.test(c) && /24|today|fresh|daily|status|new/i.test(c)) {
      await loadFresh(); const j = (fresh && fresh.jobs) || [];
      say(j.length ? `You have ${j.length} fresh postings: ${j.filter((x) => x.stage === "ready").length} with a resume ready. The newest is ${j[0].title} at ${j[0].company}.` : "No fresh postings right now."); return; }
    // anything else goes to the assistant, and the answer is read out
    window.showView && window.showView("assistant");
    const q = $("#q"); q.value = c; lastVoiceAsk = Date.now(); $("#ask").requestSubmit();
  }

  // hold to talk: records your command; ElevenLabs Scribe turns it into text (browser recognition as the fallback)
  let mr = null, chunks = [], srOnce = null, srText = "";
  async function startTalk() {
    if (mr || busy) return;
    srText = "";
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      chunks = []; mr = new MediaRecorder(stream);
      mr.ondataavailable = (e) => e.data.size && chunks.push(e.data);
      mr.onstop = async () => { stream.getTracks().forEach((t) => t.stop()); const blob = new Blob(chunks, { type: mr.mimeType || "audio/webm" }); mr = null; await finishTalk(blob); };
      mr.start(); $("#vp-talk").classList.add("rec"); $("#vp-talk").textContent = "Listening… release to send"; vs("Recording your command…");
      if (SR && !cfg.elevenlabs) { srOnce = new SR(); srOnce.lang = "en-US"; srOnce.interimResults = false; srOnce.onresult = (e) => { srText = e.results[0][0].transcript; }; try { srOnce.start(); } catch (e) {} }
    } catch (e) { vs("Microphone permission was denied - allow it in the browser to use voice."); }
  }
  function stopTalk() { if (mr && mr.state === "recording") { mr.stop(); if (srOnce) try { srOnce.stop(); } catch (e) {} } $("#vp-talk").classList.remove("rec"); $("#vp-talk").textContent = "Hold to talk"; }
  async function finishTalk(blob) {
    busy = true; vs("Understanding…");
    let text = "";
    if (cfg.elevenlabs && blob.size > 800) {
      try { const r = await fetch("/api/voice/stt", { method: "POST", headers: { "Content-Type": blob.type || "audio/webm" }, body: blob });
        const d = await r.json(); if (r.ok) text = d.wake ? d.command : d.text; } catch (e) {}
    }
    if (!text) { await new Promise((ok) => setTimeout(ok, 400)); text = (srText || "").replace(WAKE, "").trim(); }
    busy = false;
    if (!text) { vs("I didn't catch that - try again."); return; }
    handle(text);
  }
  const talk = $("#vp-talk");
  talk.addEventListener("pointerdown", (e) => { e.preventDefault(); startTalk(); });
  ["pointerup", "pointerleave", "pointercancel"].forEach((ev) => talk.addEventListener(ev, stopTalk));
  talk.addEventListener("keydown", (e) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); startTalk(); } });
  talk.addEventListener("keyup", (e) => { if (e.key === " " || e.key === "Enter") stopTalk(); });

  // wake phrase: browser speech recognition, only while you switched it on (off by default), on every screen
  let paused = false, pending = false, pendingTimer = null;
  function pauseWake() { paused = true; if (rec) try { rec.stop(); } catch (e) {} }
  function resumeWake() { paused = false; if (wakeOn) startWake(); }
  function startWake() {
    if (!SR) { vs("This browser has no speech recognition - use Hold to talk (Chrome or Edge can listen for “Hey Kairo”)."); $("#vp-wake").checked = false; return; }
    if (rec || paused) return;
    rec = new SR(); rec.lang = "en-US"; rec.continuous = true; rec.interimResults = false;
    rec.onresult = (e) => {
      const t = e.results[e.results.length - 1][0].transcript.trim();
      if (pending) { pending = false; clearTimeout(pendingTimer); $("#voicebtn").classList.remove("hearing"); handle(t); return; }
      const m = t.match(WAKE);
      if (!m) return;
      const rest = t.slice(m.index + m[0].length).replace(/^[\s,.!?]+/, "");
      if (rest) { handle(rest); return; }
      pending = true; $("#voicebtn").classList.add("hearing"); vs("Yes? Say your command…"); say("Yes?");
      pendingTimer = setTimeout(() => { pending = false; $("#voicebtn").classList.remove("hearing"); vs("Listening for “Hey Kairo”…"); }, 9000);
    };
    rec.onerror = (e) => { if (e.error === "not-allowed" || e.error === "service-not-allowed") { wakeOn = false; $("#vp-wake").checked = false; store.set("kairo_wake", "0");
      vs("Microphone permission was denied."); $("#voicebtn").setAttribute("aria-pressed", "false"); } };
    rec.onend = () => { rec = null; if (wakeOn && !paused) setTimeout(startWake, 300); };      // keeps listening across pauses
    try { rec.start(); vs("Listening for “Hey Kairo” on every screen. Switch off here any time."); } catch (e) { rec = null; }
  }
  function setWake(on) {
    wakeOn = on; store.set("kairo_wake", on ? "1" : "0"); $("#vp-wake").checked = on; $("#voicebtn").setAttribute("aria-pressed", on ? "true" : "false");
    if (on) startWake(); else { if (rec) try { rec.stop(); } catch (e) {} rec = null; vs("Off. Nothing is recorded until you switch listening on or hold the button."); }
  }
  $("#vp-wake").onchange = (e) => setWake(e.target.checked);
  document.addEventListener("jarvis:auth", (e) => { if (e.detail === "owner" && store.get("kairo_wake") === "1") setWake(true); if (e.detail !== "owner") setWake(false); });
  window.Kairo = { say, handle, loadFresh };
})();
