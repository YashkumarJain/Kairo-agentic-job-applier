// Kairo (owner-only): screenshot / PDF uploads (several at once), Analyze all, Build all, Prepare + approve, Application Dashboard.
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const S = window.JarvisStatus;
  async function api(path, opts = {}) {
    const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    return data;
  }

  // ------------------------------------------------------------ 1. voice input (browser speech recognition)
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition, mic = $("#mic"), q = $("#q");
  if (!SR) { mic.disabled = true; mic.title = "Voice input needs Chrome or Edge"; }
  else {
    let rec = null, base = "";
    mic.onclick = () => {
      if (rec) { rec.stop(); return; }
      rec = new SR(); rec.lang = "en-US"; rec.interimResults = true; rec.continuous = true;
      base = q.value ? q.value.trimEnd() + " " : "";
      rec.onresult = (e) => { let t = ""; for (let i = 0; i < e.results.length; i++) t += e.results[i][0].transcript; q.value = base + t; };
      rec.onerror = (e) => { if (e.error === "aborted" || e.error === "no-speech") return;   // stopped by you / the wake listener, or silence
        S.fail("Voice input: " + (e.error === "not-allowed" ? "microphone permission was denied" : e.error)); };
      rec.onend = () => { rec = null; mic.classList.remove("rec"); mic.setAttribute("aria-pressed", "false"); q.focus(); };
      rec.start(); mic.classList.add("rec"); mic.setAttribute("aria-pressed", "true"); S.note("Listening… tap the mic again to stop");
    };
  }

  // ------------------------------------------------------------ 2. upload a screenshot / image / PDF of a job post
  const pick = $("#filepick");
  const openPicker = () => { pick.value = ""; pick.click(); };
  $("#upload-chat").onclick = openPicker; $("#upload-jobs").onclick = openPicker;
  pick.onchange = async () => {
    const all = [...pick.files].slice(0, 10); if (!all.length) return;
    const big = all.find((f) => f.size > 8 * 1024 * 1024);
    if (big) { S.fail(`${big.name} is too large (max 8 MB per file)`); return; }
    const read = (f) => new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = bad; r.readAsDataURL(f); });
    const files = await Promise.all(all.map(async (f) => ({ name: f.name, mime: f.type || "application/octet-stream", data_b64: await read(f) })));
    S.start("Job Search (reading your upload)");
    const st = $("#searchstatus"); st.className = "status";
    st.innerHTML = `<span class="spin"></span> Reading ${files.length === 1 ? esc(files[0].name) : files.length + " files"} (every PDF page), finding and checking the official postings…`;
    try {
      const r = await api("/api/board/upload", { method: "POST", body: JSON.stringify({ files }) });
      const names = r.jobs.map((j) => `${esc(j.company)} - ${esc(j.title)}${j.official ? " (link checked)" : " (needs link)"}`).join("; ");
      st.className = "status ok";
      st.innerHTML = r.found ? `Read ${r.files} file${r.files > 1 ? "s" : ""} (${r.pages} page${r.pages > 1 ? "s" : ""}) and found ${r.found} job${r.found > 1 ? "s" : ""}: ${names}. ` +
          `${r.added_pending} with a checked official link are being analyzed; ${r.needs_link} in Needs Review waiting for the posting link.` +
          ((r.errors || []).length ? ` Could not read: ${esc(r.errors.join("; "))}` : "")
        : "No job posting was found in " + (r.files > 1 ? "those files." : "that file.");
      S.done(r.elapsed_s, "Upload read"); window.JarvisBoard.reload();
      if (window.showView) window.showView("jobs");
    } catch (e) { st.className = "status err"; st.textContent = e.message; S.fail(e.message); }
  };

  // ------------------------------------------------------------ 3. Analyze all (server keeps going if the page closes)
  const aaBtn = $("#analyzeall"), prog = $("#aaprogress");
  let poll = null;
  function showProgress(p) {
    if (!p || !p.total) { prog.hidden = true; return; }
    prog.hidden = false;
    const m = p.moved || {}, pct = Math.round(100 * p.done / p.total);
    prog.className = "status " + (p.running ? "" : "ok");
    prog.innerHTML = `${p.running ? '<span class="spin"></span> Analyzing all: ' : "Analyze all finished: "}${p.done} of ${p.total} (${pct}%)` +
      (p.current ? ` · now: ${esc(p.current)}` : "") + (p.failed ? ` · ${p.failed} failed` : "") +
      `<span class="bar"><span style="width:${pct}%"></span></span>` + (p.running ? ' <button class="quiet small" id="aastop">Stop</button>' : "");
    const stop = $("#aastop"); if (stop) stop.onclick = async () => { await api("/api/board/analyze-all/stop", { method: "POST" }); };
    if (!p.running && p.failed) { prog.insertAdjacentHTML("beforeend", ' <button class="quiet small" id="aaretry">Retry failed</button>');
      $("#aaretry").onclick = async () => { showProgress(await api("/api/board/analyze-all/retry", { method: "POST" })); refreshProgress(); }; }
    aaBtn.disabled = !!p.running;
    if (window.kFold) { if (!p.running && !p.failed) kFold(prog, "jobs"); else kShow(prog); }
  }
  async function refreshProgress() {
    try {
      const p = await api("/api/board/analyze-all"); showProgress(p);
      if (p.running) { if (!poll) poll = setInterval(async () => { const x = await api("/api/board/analyze-all").catch(() => null); showProgress(x); window.JarvisBoard.reload();
        if (!x || !x.running) { clearInterval(poll); poll = null; } }, 4000); }
    } catch (e) {}
  }
  aaBtn.onclick = async () => {
    aaBtn.disabled = true;
    try { const p = await api("/api/board/analyze-all", { method: "POST" });
      if (!p.total) { prog.hidden = false; prog.className = "status"; prog.textContent = "Nothing to analyze - no cards are pending."; aaBtn.disabled = false; return; }
      showProgress(p); refreshProgress();
    } catch (e) { S.fail(e.message); aaBtn.disabled = false; }
  };
  document.addEventListener("jarvis:view", (e) => { if (e.detail === "jobs") refreshProgress(); if (e.detail === "mail") loadMail(); });

  // ------------------------------------------------------------ Resume page: Build all resumes + Auto apply all (server-side)
  function bgTask(btn, progEl, path, label, summary, confirmMsg, retryPath) {
    let t = null;
    const render = (p) => {
      if (!p || !p.total) { progEl.hidden = true; btn.disabled = false; return; }
      const pct = Math.round(100 * p.done / p.total);
      progEl.hidden = false; progEl.className = "status " + (p.running ? "" : "ok");
      progEl.innerHTML = `${p.running ? '<span class="spin"></span> ' + label + ": " : label + " finished: "}${p.done} of ${p.total} (${pct}%) · ${summary(p)}` +
        `<span class="bar"><span style="width:${pct}%"></span></span>` + (p.running ? ` <button class="quiet small" data-stop>Stop</button>` : "") +
        (!p.running && p.failed && retryPath ? ` <button class="quiet small" data-retry>Retry failed (${p.failed})</button>` : "");
      const stop = progEl.querySelector("[data-stop]"); if (stop) stop.onclick = () => api(path + "/stop", { method: "POST" });
      const rt = progEl.querySelector("[data-retry]"); if (rt) rt.onclick = async () => { render(await api(retryPath, { method: "POST" })); watch(); };
      btn.disabled = !!p.running;
      if (window.kFold) { if (!p.running && !p.failed) kFold(progEl, "apps"); else kShow(progEl); }
    };
    const watch = async () => {
      const p = await api(path).catch(() => null); render(p);
      if (p && p.running && !t) t = setInterval(async () => { const x = await api(path).catch(() => null); render(x); window.JarvisBoard.reload();
        if (!x || !x.running) { clearInterval(t); t = null; } }, 5000);
    };
    btn.onclick = async () => {
      if (confirmMsg && !confirm(confirmMsg)) return;
      btn.disabled = true;
      try { const p = await api(path, { method: "POST" });
        if (!p.total) { progEl.hidden = false; progEl.className = "status"; progEl.textContent = label + ": nothing to do right now."; btn.disabled = false; return; }
        render(p); watch();
      } catch (e) { S.fail(e.message); btn.disabled = false; }
    };
    return watch;
  }
  const since = (t) => t ? `${Math.max(0, Math.round(Date.now() / 1000 - t))}s` : "";
  const watchBuild = bgTask($("#buildall"), $("#bprogress"), "/api/board/build-all", "Build all resumes",
    (p) => `${p.built || 0} built, one at a time - each exactly like a single Build resume${p.running && p.current ? ` · now: ${esc(p.current)} (${since(p.current_started)})` : ""}` +
      `${p.skipped ? ` · ${p.skipped} skipped` : ""}${p.failed ? ` · ${p.failed} failed: ${esc((p.errors || [])[0] || "")}` : ""} · low-fit jobs are skipped · keeps going if you close the page`,
    null, "/api/board/build-all/retry");
  const watchApply = bgTask($("#applyall"), $("#approgress"), "/api/apply/apply-all", "Apply to all",
    (p) => p.mode === "prepare"
      ? `${p.ok || 0} filled and stopped before Submit${p.running && p.current ? ` · now: ${esc(p.current)}` : ""}${p.failed ? ` · ${p.failed} failed` : ""} · auto-submit is off - nothing is submitted until you approve`
      : `${p.ok || 0} handled${p.running && p.current ? ` · now: ${esc(p.current)}` : ""}${p.failed ? ` · ${p.failed} failed` : ""} · submitted ones move to the Application Dashboard; the rest show the reason under Needs you`,
    "Apply to every good-fit Resume Ready job now?\n\nWith auto-submit on, Kairo fills each form, answers new questions from your records and SUBMITS it (30 a day, one per company per week). Questions it cannot answer truthfully stop that job under Needs you.");
  const ONE_TIME = [["previously_applied", "Applied to this company before? (from Kairo's log)", ["auto"]], ["relatives", "Relatives working at the company?", ["No", "Yes"]],
    ["noncompete", "Bound by a non-compete?", ["No", "Yes"]], ["background_check", "Willing to do a background check?", ["Yes", "No"]],
    ["recording_consent", "OK with AI notes / recording in interviews?", ["Yes", "No"]], ["sms_consent", "OK to receive text messages?", ["No", "Yes"]],
    ["referral", "Referred by an employee?", ["No", "Yes"]], ["offer_deadline", "Other offers with deadlines?", ["No", "Yes"]],
    ["security_clearance", "Hold a security clearance?", ["No", "Yes"]], ["us_person", "U.S. person (export control)?", ["No", "Yes"]]];
  async function loadAuto() {
    try { const s = await api("/api/apply/settings"); $("#autosubmit").checked = !!s.auto_submit; $("#onetimewarn").hidden = !!s.one_time_confirmed; return s; }
    catch (e) { return null; }
  }
  $("#autosubmit").onchange = async (e) => {
    const on = e.target.checked;
    if (on && !confirm("Submit applications automatically, without asking you?\n\nKairo only submits when every required question is answered from your records; anything else stops under Needs you. A submitted application cannot be taken back.")) { e.target.checked = false; return; }
    try { await api("/api/apply/settings", { method: "POST", body: JSON.stringify({ auto_submit: on }) }); S.note(on ? "Auto-submit on" : "Auto-submit off - applications wait for your approval"); }
    catch (err) { S.fail(err.message); e.target.checked = !on; }
  };
  $("#onetimebtn").onclick = async () => {
    const s = await loadAuto(); const cur = (s && s.one_time) || {};
    const norm = (v) => v === true ? "Yes" : v === false ? "No" : (v || "");
    $("#onetimefields").innerHTML = ONE_TIME.map(([k, l, opts]) => `<label class="otrow">${esc(l)} <select name="${k}">${opts.map((o) =>
      `<option ${String(norm(cur[k])).toLowerCase() === o.toLowerCase() || o === "auto" ? "selected" : ""}>${o}</option>`).join("")}</select></label>`).join("");
    $("#onetimedlg").showModal();
  };
  $("#onetimesave").onclick = async (e) => {
    e.preventDefault();
    const answers = {};
    $("#onetimefields").querySelectorAll("select").forEach((x) => { answers[x.name] = x.value === "auto" ? "computed" : x.value === "Yes"; });
    try { await api("/api/apply/one-time", { method: "POST", body: JSON.stringify({ answers }) }); $("#onetimedlg").close(); $("#onetimewarn").hidden = true; S.note("Standard answers saved"); }
    catch (err) { S.fail(err.message); }
  };
  async function refreshApprovals() {
    try { const s = await api("/api/apply/all"); const n = (s.awaiting || []).length, btn = $("#approveall");
      btn.hidden = !n; btn.textContent = `Approve all prepared (${n}) ↗`; btn.dataset.keys = JSON.stringify(s.awaiting || []);
      const sub = s.submit || {}; if (sub.running || sub.total) { const p = $("#subprogress"); p.hidden = false; p.className = "status " + (sub.running ? "" : "ok");
        p.innerHTML = `${sub.running ? '<span class="spin"></span> Submitting approved: ' : "Approved submissions: "}${sub.done} of ${sub.total}${sub.current ? " · now: " + esc(sub.current) : ""}${sub.failed ? ` · ${sub.failed} failed` : ""} (limit ${s.daily_limit}/day)`;
        if (window.kFold) { if (!sub.running && !sub.failed) kFold(p, "apps"); else kShow(p); } }
    } catch (e) {}
  }
  $("#approveall").onclick = (e) => window.JarvisBoard.approve(JSON.parse(e.target.dataset.keys || "[]"), e.target);
  document.addEventListener("jarvis:boardloaded", () => { if ($("#view-apps").classList.contains("on")) refreshApprovals(); });
  document.addEventListener("jarvis:view", (e) => { if (e.detail === "apps") { watchBuild(); watchApply(); refreshApprovals(); loadAuto(); } });
  $("#undobuild").onclick = async () => {
    const n = window.JarvisBoard.apps().filter((a) => a.status === "resume_ready").length;
    if (!n) { S.note("No unapplied resumes to remove"); return; }
    if (!confirm(`Delete ${n} resume${n === 1 ? "" : "s"} you have not applied with?\n\nThose jobs go back to the Analyzed column. Applied applications and the Application Dashboard are not touched. This cannot be undone.`)) return;
    try { const r = await api("/api/board/undo-build", { method: "POST" }); S.note(`Removed ${r.removed} resume${r.removed === 1 ? "" : "s"} - the jobs are back in Analyzed`); window.JarvisBoard.reload(); }
    catch (e) { S.fail(e.message); }
  };

  // ------------------------------------------------------------ 7. Email updates screen
  const STAGES = [["applied", "Applied", "col-blue", "Submitted by the agent or confirmed by you; confirmation email logged on the card"],
    ["oa", "OA / Technical / Video", "col-amber", "Online assessment, technical round or recorded video interview"],
    ["interview", "Interview", "col-violet", "Interview invite or schedule - added to your calendar"],
    ["rejected", "Rejected", "col-red", "Employer said no (the card says at which stage)"],
    ["offer", "Selected", "col-green", "Offer received - accepting or declining is your decision"]];
  let events = [];
  const fmtT = (s) => s ? new Date(s).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";
  async function loadMail() {
    try {
      const [st, ev] = await Promise.all([api("/api/mail/status"), api("/api/mail/events")]);
      events = ev.events || [];
      $("#mailconnect").hidden = true;                                        // Gmail: no sign-in button needed
      $("#mailsync").disabled = !st.connected;
      $("#mailbox-label").textContent = st.mailbox || "";
      $("#mailstatus").className = "status " + (st.connected ? "ok" : "");
      $("#mailstatus").textContent = !st.configured ? "Gmail is not set up on the server yet (GMAIL_ADDRESS and GMAIL_APP_PASSWORD)."
        : `Reading ${st.mailbox} (read-only; calendar: Google Calendar). Checked every ${st.sync_hours} h` + (st.last_sync ? ` · last check ${new Date(st.last_sync * 1000).toLocaleString()}` : "") +
          (st.last_result ? ` · ${st.last_result.read || 0} new emails, ${st.last_result.moved || 0} cards moved, ${st.last_result.alert_jobs || 0} jobs from alerts` : "");
      if (window.kFold) { if (st.configured && st.connected) kFold($("#mailstatus"), "mail"); else kShow($("#mailstatus")); }
    } catch (e) { if (window.kShow) kShow($("#mailstatus")); $("#mailstatus").className = "status err"; $("#mailstatus").textContent = e.message; }
    renderMail();
  }
  document.addEventListener("jarvis:boardloaded", () => { if ($("#view-mail").classList.contains("on")) renderMail(); else countMail(); });
  const submitted = () => window.JarvisBoard.apps().filter((a) => ["applied", "oa", "interview", "rejected", "offer"].includes(a.status));
  function countMail() { const n = submitted().length; $("#mailcount").textContent = n ? String(n) : ""; }
  function lastEvent(key) { return events.find((e) => e.app_key === key && !e.undone); }
  function renderMail() {
    countMail();
    const board = $("#mailboard"); board.innerHTML = "";
    for (const [st, name, cls, note] of STAGES) {
      const list = submitted().filter((a) => a.status === st);
      const col = document.createElement("section"); col.className = "column " + cls;
      col.innerHTML = `<div class="column-heading"><h3>${name}${window.kInfo ? kInfo(note, "About " + name) : ""}</h3><span class="count">${list.length}</span></div>`;
      if (!list.length) col.insertAdjacentHTML("beforeend", '<div class="empty">Nothing here</div>');
      list.forEach((a) => {
        const ev = lastEvent(a.key), n = document.createElement("article"); n.className = "job-card mail-card"; n.tabIndex = 0;
        const when = ev && (ev.deadline ? `Deadline ${fmtT(ev.deadline)}` : ev.event_time ? `Scheduled ${fmtT(ev.event_time)}` : "");
        n.innerHTML = `<p class="company">${esc(a.company)}</p><h4>${esc(a.title)}</h4>` +
          (ev ? `<p class="state">${esc(ev.summary || ev.subject)}</p>${when ? `<p class="when">${esc(when)}${(ev.calendar_ids || []).length ? " · in your calendar" : ""}</p>` : ""}`
              : `<p class="state muted">${st === "applied" ? (a.applied_by === "agent" ? "Submitted by the agent - waiting for an email" : "Applied - waiting for an email") : "Set manually"}</p>`) +
          (a.status === "rejected" && a.rejected_stage ? `<p class="muted tiny">Rejected after: ${esc(a.rejected_stage)}</p>` : "") +
          (a.status === "rejected" && a.rejection_review && a.rejection_review.verdict ? `<p class="muted tiny">Likely: ${esc(a.rejection_review.verdict)}</p>` : "") +
          (a.status === "rejected" && a.review_pending ? `<p class="muted tiny"><span class="spin"></span> reviewing the rejection…</p>` : "");
        const act = document.createElement("div"); act.className = "card-actions";
        const b1 = document.createElement("button"); b1.className = "quiet"; b1.textContent = "View Details"; b1.onclick = (e) => { e.stopPropagation(); openMail(a, ev); };
        act.append(b1);
        if (ev && ev.links && ev.links[0]) { const l = document.createElement("a"); l.className = "btn apply"; l.href = ev.links[0]; l.target = "_blank"; l.rel = "noopener"; l.textContent = "Open link ↗"; l.onclick = (e) => e.stopPropagation(); act.append(l); }
        n.append(act); n.onclick = () => openMail(a, ev);
        col.append(n);
      });
      board.append(col);
    }
  }
  function reviewHtml(a) {
    if (a.status !== "rejected") return "";
    const rv = a.rejection_review, conf = (c) => `<span class="tag">${esc(c || "possible")}</span>`;
    if (!rv || (!rv.verdict && !rv.checks)) return `<h4>Why was it rejected?</h4><p class="muted small">${a.review_pending ? '<span class="spin"></span> Kairo is reviewing it…' : rv && rv.error ? "Review failed: " + esc(rv.error) : "Not reviewed yet."}</p>
      <div class="review-actions"><button class="primary" id="rv-run">Review this rejection</button></div>`;
    const ck = rv.checks || {};
    return `<h4>Why was it probably rejected?</h4>
      <p class="muted small">A diagnosis, not proof: rejection emails almost never say why. Reviewer: ${esc(rv.model || "–")} · ${rv.at ? new Date(rv.at * 1000).toLocaleString() : ""}${rv.resume_stored ? " · compared with the exact resume you sent" : " · the sent resume text was not stored for this older application"}</p>
      ${rv.verdict ? `<p><b>${esc(rv.verdict)}</b></p>` : ""}${rv.error ? `<p class="err">${esc(rv.error)}</p>` : ""}
      ${(rv.resume_factors || []).length ? `<p class="small"><b>Resume factors</b></p>${rv.resume_factors.map((f) => `<div class="evidence">${conf(f.confidence)} <b>${esc(f.factor)}</b> - ${esc(f.evidence)}${f.fix ? `<br><span class="muted">Next time: ${esc(f.fix)}</span>` : ""}</div>`).join("")}` : ""}
      ${(rv.other_factors || []).length ? `<p class="small"><b>Not about the resume</b></p>${rv.other_factors.map((f) => `<div class="evidence yellow">${conf(f.confidence)} <b>${esc(f.factor)}</b> - ${esc(f.evidence)}</div>`).join("")}` : ""}
      ${(rv.keep || []).length ? `<p class="small"><b>What worked</b>: ${rv.keep.map(esc).join(" · ")}</p>` : ""}
      ${(rv.next_time || []).length ? `<p class="small"><b>For similar postings</b></p><ul>${rv.next_time.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
      <details><summary>Checks (no AI): ${esc((ck.flags || []).length)} flag${(ck.flags || []).length === 1 ? "" : "s"}</summary><ul>${(ck.flags || []).map((f) => `<li>${esc(f)}</li>`).join("") || "<li>none</li>"}</ul>
        <p class="muted small">Stage: ${esc(ck.stage || "–")} · ATS ${ck.ats_match ?? "–"} · quality ${ck.quality ?? "–"} · requirements shown ${ck.agent_covered ?? "–"}/${ck.agent_total ?? "–"}${ck.hours_to_reject != null ? ` · rejected ${ck.hours_to_reject} h after applying` : ""}</p>
        ${ck.visa_line ? `<p class="muted small">Posting says: “${esc(ck.visa_line)}”</p>` : ""}</details>
      <div class="review-actions"><button class="quiet" id="rv-run">Re-run review</button></div>`;
  }
  function openMail(a, ev) {
    const all = events.filter((e) => e.app_key === a.key);
    $("#detail-title").textContent = `${a.title} - ${a.company}`;
    $("#detail-body").innerHTML = `
      <dl class="kv"><dt>Status</dt><dd>${esc((STAGES.find((s) => s[0] === a.status) || [, a.status])[1])}</dd>
        <dt>Applied</dt><dd>${a.applied_at ? new Date(a.applied_at * 1000).toLocaleDateString() : "–"}</dd></dl>
      ${all.length ? all.map((e) => `<div class="mail-ev ${e.undone ? "undone" : ""}">
          <p><b>${esc(e.subject)}</b> <span class="muted">· ${esc(e.sender)} · ${fmtT(e.received)}</span>${e.undone ? ' <span class="muted">(undone)</span>' : ""}</p>
          <p>${esc(e.summary)}</p>
          ${(e.links || []).map((l) => `<p><a href="${esc(l)}" target="_blank" rel="noopener">${esc(l)}</a></p>`).join("")}
          ${e.deadline ? `<p>Deadline: ${fmtT(e.deadline)} - calendar event with a reminder 24 hours before</p>` : ""}
          ${e.event_time ? `<p>Scheduled: ${fmtT(e.event_time)} - calendar event with a reminder 1 hour before</p>` : ""}
          ${e.calendar_error ? `<p class="err">Calendar: ${esc(e.calendar_error)}</p>` : ""}
          <details><summary>Full email</summary><div class="jd">${esc(e.body || "")}</div></details>
          ${e.web_link ? `<p><a href="${esc(e.web_link)}" target="_blank" rel="noopener">Open email ↗</a></p>` : ""}
          ${!e.undone && e.from !== e.to ? `<button class="quiet" data-undo="${esc(e.id)}">Undo this move (${esc(e.from)} → ${esc(e.to)})</button>` : ""}</div>`).join("")
        : '<p class="muted">No employer email matched to this application yet.</p>'}
      ${reviewHtml(a)}
      <h4>Move this card yourself</h4>
      <p class="muted small">For an email Kairo did not see (for example one sent to another mailbox). Recorded like an email move, so it can be undone.</p>
      <div class="review-actions movebar">${STAGES.filter((s) => s[0] !== a.status).map((s) => `<button class="quiet" data-move="${s[0]}">${esc(s[1])}</button>`).join("")}</div>
      <div class="linkbox"><select id="m-stage" title="Rejected after which stage?"><option value="">Rejected after: same as now (${esc(a.status)})</option>
        <option value="applied">Rejected after: application</option><option value="oa">Rejected after: OA / technical / video</option><option value="interview">Rejected after: interview</option></select>
        <input id="m-note" placeholder="Note (optional) - e.g. 'Coinbase email to Outlook, Nov 2'"></div>
      <div class="review-actions"><button class="apply" id="m-res">View Resume</button></div><p class="err"></p>`;
    if (!$("#detail").open) $("#detail").showModal();
    $("#m-res").onclick = () => window.JarvisBoard.download(a.key, "resume");
    const errEl = () => $("#detail-body").querySelector(".err");
    $("#detail-body").querySelectorAll("[data-move]").forEach((b) => b.onclick = async () => {
      const to = b.dataset.move, name = (STAGES.find((s) => s[0] === to) || [, to])[1];
      if (!confirm(`Move ${a.company} - ${a.title} to "${name}"?${to === "rejected" ? "\n\nKairo will then review why it was probably rejected." : ""}`)) return;
      b.disabled = true;
      try { const r = await api(`/api/board/applications/${a.key}/move`, { method: "POST", body: JSON.stringify({ status: to, stage: $("#m-stage").value || null, note: $("#m-note").value || null }) });
        S.note(`${a.company} moved to ${name}${r.review_started ? " - rejection review running (about 20 s)" : ""}`);
        await window.JarvisBoard.reload(); await loadMail();
        const a2 = window.JarvisBoard.apps().find((x) => x.key === a.key) || a; openMail(a2, lastEvent(a.key));
        if (r.review_started) setTimeout(async () => { await window.JarvisBoard.reload(); const a3 = window.JarvisBoard.apps().find((x) => x.key === a.key); if (a3 && $("#detail").open) openMail(a3, lastEvent(a.key)); }, 25000);
      } catch (e) { errEl().textContent = e.message; b.disabled = false; }
    });
    const rb = $("#rv-run"); if (rb) rb.onclick = async () => {
      rb.disabled = true; rb.innerHTML = '<span class="spin"></span> Reviewing…';
      try { const rv = await api(`/api/board/applications/${a.key}/review`, { method: "POST" }); openMail({ ...a, rejection_review: rv }, ev); window.JarvisBoard.reload(); }
      catch (e) { errEl().textContent = e.message; rb.disabled = false; rb.textContent = "Try again"; }
    };
    $("#detail-body").querySelectorAll("[data-undo]").forEach((b) => b.onclick = async () => {
      try { await api(`/api/mail/undo/${encodeURIComponent(b.dataset.undo)}`, { method: "POST" }); $("#detail").close(); await window.JarvisBoard.reload(); loadMail(); }
      catch (e) { $("#detail-body").querySelector(".err").textContent = e.message; }
    });
  }
  $("#mailconnect").onclick = () => { window.location.href = "/api/mail/connect"; };
  $("#mailsync").onclick = async () => {
    $("#mailsync").disabled = true; S.start("Email agent");
    try { const r = await api("/api/mail/sync", { method: "POST" }); S.done(0, `Email checked: ${r.read || 0} new, ${r.moved || 0} cards moved, ${r.alert_jobs || 0} jobs from alerts`);
      await window.JarvisBoard.reload(); loadMail(); }
    catch (e) { S.fail(e.message); $("#mailstatus").className = "status err"; $("#mailstatus").textContent = e.message; }
    $("#mailsync").disabled = false;
  };
})();
