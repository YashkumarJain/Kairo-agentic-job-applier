// Jobs (screening) and Applications (employer side) as Jira-style boards, with a detail dialog per card.
// Statuses come only from real results (screening, analysis, checker) or from the user's own confirmation.
(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const S = window.JarvisStatus;
  const FAM = { fde: "Forward Deployed", ai: "AI / ML", swe: "Software", data_eng: "Data Eng", data_science: "Data Science", fullstack: "Full-Stack", quant: "Quant" };
  const STAGE = { resume_ready: "Resume ready", incomplete: "Incomplete application", applied: "Applied", oa: "Applied · online assessment",
    interview: "Applied · interview", offer: "Applied · offer", rejected: "Rejected by employer", withdrawn: "Withdrawn by you" };
  const SUBMITTED = ["applied", "oa", "interview", "offer"];
  let jobs = [], apps = [], mode = null, fitMap = {};
  const busy = new Set(), failed = {};          // client-side analysis state per job key (active / failed)
  let lastMoved = null, scrollOnce = false;      // the card just analyzed: highlighted, scrolled to once

  async function api(path, opts = {}) {
    const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    return data;
  }
  async function load() {
    try {
      const d = await api("/api/board");
      mode = d.mode; jobs = d.jobs || []; apps = d.applications || [];
      fitMap = await api("/api/board/fit").catch(() => ({}));
    } catch (e) { $("#searchstatus").textContent = e.message; $("#searchstatus").className = "status err"; }
    render();
    document.dispatchEvent(new Event("jarvis:boardloaded"));
  }
  function render() { renderJobs(); renderApps(); }
  window.JarvisBoard = { apps: () => apps, jobs: () => jobs, reload: () => load(), openApp: (k) => openApp(k), openJob: (k) => openJob(k), download: (k, kind) => download(k, kind), approve: (keys, b) => approve(keys, b) };
  document.addEventListener("jarvis:auth", load);
  document.addEventListener("jarvis:refresh", load);
  document.addEventListener("jarvis:view", (e) => { if (["jobs", "apps", "mail"].includes(e.detail)) load(); });
  document.addEventListener("jarvis:clear", () => { jobs = []; apps = []; render(); if ($("#detail").open) $("#detail").close(); });
  ["#jq", "#jfam"].forEach((s) => $(s).addEventListener("input", renderJobs));
  const appFor = (key) => apps.find((a) => a.key === key);
  const demoTag = (x) => x && x.demo ? '<span class="demo-tag">DEMO</span>' : "";
  const fmt = (t) => t ? new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "–";

  // ---------------------------------------------------------------- Jobs board
  function jobState(j) {
    const a = appFor(j.key);
    if (j.screening === "rejected") return ["red", "Rejected by screening: " + (j.screening_reason || "eligibility blocker")];
    if (j.screening === "analyzed") {
      const an = j.analysis || {}, h = (an.have || []).length, m = (an.missing || []).length;
      const base = h + m ? `Analyzed · ${h} of ${h + m} job skills proven` : "Analyzed";
      return ["green", a ? `${base} · resume built (ATS ${a.ats_match ?? "–"}/100)` : base];
    }
    if (j.needs_link) return ["orange", "Official posting not found · paste its link below and Kairo analyzes it"];
    if (j.screening === "needs_review") return ["orange", "Needs review · " + (j.screening_reason || "eligibility could not be determined")];
    if (busy.has(j.key)) return ["yellow", "Analyzing… reading the posting and checking eligibility"];
    if (failed[j.key]) return ["yellow", "Analysis failed: " + failed[j.key] + " · click Retry Analyze"];
    if ((j.warnings || []).includes("requirements_not_read")) return ["yellow", "Requirements not read yet · Analyze reads the posting"];
    return ["yellow", (j.warnings || []).filter((w) => w !== "screened_from_summary").length
      ? "Passed the description screen · has warnings to check · not analyzed yet" : "Passed the description screen · not analyzed yet"];
  }
  function renderJobs() {
    const q = $("#jq").value.trim().toLowerCase(), fam = $("#jfam").value;
    // a job whose resume is built has moved to the Applications board (Resume Ready) and leaves the Jobs board
    // v3: analyzed jobs live on the Applications page (Analyzed column); email-alert jobs have their own column
    const open = jobs.filter((j) => !appFor(j.key) && j.screening !== "analyzed");
    const colOf = (j) => { const s = j.screening || "pending"; return s === "pending" && j.origin === "email" ? "from_email" : s; };
    const rows = open.filter((j) => (!fam || j.family === fam) && (!q || [j.company, j.title, j.location, ...(j.top_keywords || [])].join(" ").toLowerCase().includes(q)));
    $("#jobcount").textContent = open.length ? String(open.length) : "";
    const cols = [["pending", "Pending Analysis", "col-blue", "Not analyzed yet: passed the description screen, or requirements not read yet (each card says which)"],
      ["from_email", "From Email · Pending", "col-violet", "Internships from your LinkedIn, Jobright, Indeed, Glassdoor and Handshake alerts - not analyzed yet"],
      ["needs_review", "Needs Review", "col-orange", "Eligibility undecided, saved earlier rejections, or uploads that need the posting link"],
      ["rejected", "Rejected by Screening", "col-red", "A blocker was found. Deleted automatically 48 hours after rejection unless you Save it"]];
    const board = $("#jobboard"); board.innerHTML = "";
    for (const [key, name, cls, note] of cols) {
      const list = rows.filter((j) => colOf(j) === key);
      const col = document.createElement("section"); col.className = "column " + cls;
      col.innerHTML = `<div class="column-heading"><h3>${name}${window.kInfo ? kInfo(note, "About " + name) : ""}</h3><span class="count">${list.length}</span></div>`;
      if (!list.length) col.insertAdjacentHTML("beforeend", `<div class="empty">${open.length ? "No jobs here" : jobs.length ? "Every job here has a resume - see the Resume page" : "No jobs yet - click Find new jobs"}</div>`);
      list.forEach((j) => col.append(jobCard(j)));
      board.append(col);
    }
    const c = (k) => rows.filter((j) => colOf(j) === k).length;
    const unread = rows.filter((j) => colOf(j) === "pending" && (j.warnings || []).includes("requirements_not_read")).length;
    const analyzed = jobs.filter((j) => j.screening === "analyzed" && !appFor(j.key)).length;
    $("#boardsummary").textContent = open.length ? `${q || fam ? "Matching the filter" : "On this page"}: ${rows.length} jobs · ` +
      `${c("pending")} pending (${unread} with requirements not read yet) · ${c("from_email")} from email · ${c("needs_review")} need review · ${c("rejected")} rejected` +
      ` · ${analyzed} analyzed and ${apps.length} with a resume are on the Resume page` : "";
    if (window.kFold) { if (q || fam) kShow($("#boardsummary")); else kFold($("#boardsummary"), "jobs"); }
    if (lastMoved) {
      const card = board.querySelector(`[data-key="${lastMoved}"]`);
      if (card) {
        card.classList.add("moved");
        if (scrollOnce) { scrollOnce = false; card.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
      }
    }
  }
  function jobCard(j) {
    const [color, text] = jobState(j);
    const n = document.createElement("article"); n.className = "job-card card-" + color; n.tabIndex = 0; n.dataset.key = j.key;
    const left = j.screening === "rejected" && !j.saved && j.rejected_at ? Math.max(0, Math.ceil((j.rejected_at + 48 * 3600 - Date.now() / 1000) / 3600)) : null;
    const origin = j.origin === "upload" ? '<span class="origin-tag">FROM UPLOAD</span>' : j.origin === "email" ? '<span class="origin-tag">FROM EMAIL</span>' : "";
    n.innerHTML = (color === "red" ? '<span class="reject-label">REJECTED BY SCREENING</span>' : "") + origin + (j.saved ? '<span class="origin-tag saved">SAVED</span>' : "") +
      `<p class="company">${esc(j.company)}${demoTag(j)}</p><h4>${esc(j.title)}</h4><p class="loc">${esc((j.location || "Location not stated").split(";")[0])}</p>` +
      `<p class="state ${color}">${esc(text)}</p>` + (left != null ? `<p class="muted tiny">Deleted automatically in about ${left} h unless you save it</p>` : "") +
      (j.needs_link && j.apply_method ? `<p class="muted tiny">How the post says to apply: ${esc(j.apply_method)}</p>` : "");
    if (j.needs_link) {
      const box = document.createElement("div"); box.className = "linkbox";
      box.innerHTML = `<input type="url" placeholder="Paste the job posting link (https://…)" aria-label="Job posting link"><button class="apply">Add link &amp; analyze</button>`;
      box.onclick = (e) => e.stopPropagation();
      box.querySelector("button").onclick = () => addLink(j.key, box.querySelector("input").value.trim(), box);
      n.append(box);
    }
    const act = document.createElement("div"); act.className = "card-actions";
    const btn = (label, cls, fn) => { const b = document.createElement("button"); b.className = cls; b.textContent = label; b.onclick = (e) => { e.stopPropagation(); fn(b); }; act.append(b); };
    if (color === "red") { btn("View Rejection Details", "danger", () => openJob(j.key)); btn("Save", "apply", (b) => saveJob(j.key, b)); }
    else {
      btn("View Details", "quiet", () => openJob(j.key));
      if (color === "yellow" && !busy.has(j.key)) btn(failed[j.key] ? "Retry Analyze" : "Analyze", "apply", () => analyze(j.key));
      if (color === "orange") btn("Build Resume anyway", "quiet", () => build(j.key));
      if (color === "green") appFor(j.key) ? btn("View Resume", "apply", () => download(j.key, "resume")) : btn("Build Resume", "apply", () => build(j.key));
      if (j.apply_url) btn("Apply Now", "quiet", () => applyNow(j.key, j.apply_url));
    }
    n.append(act);
    n.onclick = () => openJob(j.key); n.onkeydown = (e) => { if (e.key === "Enter") openJob(j.key); };
    return n;
  }

  // ---------------------------------------------------------------- Resume board (resumes + auto-apply)
  const NEEDS = ["needs_answer", "needs_you", "unverified", "failed", "closed", "supervisor_hold"];
  const APPLY_TXT = { running: "Agent is filling the form…", queued: "Queued for the agent", waiting: "Waiting", dry_run: "Test fill done (not submitted)",
    awaiting_approval: "Filled - waiting for your approval", prepared: "Filled - waiting for your approval",
    needs_answer: "New question(s) – answer once", needs_you: "Needs you", unverified: "Submitted? Not confirmed", failed: "Agent could not finish",
    closed: "Posting closed", supervisor_hold: "Held by the supervisor", supervisor_skip: "Skipped by the supervisor", submitted: "Submitted by the agent", submitted_by_you: "Submitted by you" };
  const applyOf = (a) => a.apply || {};
  // Kairo: a job is on 24-Hour Jobs until 24 h after its verified posting time (server-side); only then does it show here
  const onFresh = (k) => { const j = jobs.find((x) => x.key === k); return !!(j && j.fresh && (j.fresh_until || 0) * 1000 > Date.now()); };
  function renderApps() {
    // Analyzed (jobs) -> Resume Ready -> Needs you; submitted applications move to the Application Dashboard
    const low = (k) => fitMap[k] && fitMap[k].level !== "ok";
    const analyzedAll = jobs.filter((j) => j.screening === "analyzed" && !appFor(j.key) && !onFresh(j.key));
    const analyzed = analyzedAll.filter((j) => !low(j.key));
    const open = apps.filter((a) => ["resume_ready", "incomplete", "withdrawn"].includes(a.status) && !onFresh(a.key));
    const needs = open.filter((a) => NEEDS.includes(applyOf(a).state));
    const skipped = (a) => applyOf(a).state === "supervisor_skip";
    const ready = open.filter((a) => !NEEDS.includes(applyOf(a).state) && !low(a.key) && !skipped(a));
    const lowList = [...analyzedAll.filter((j) => low(j.key)), ...open.filter((a) => !NEEDS.includes(applyOf(a).state) && (low(a.key) || skipped(a)))];
    $("#appcount").textContent = analyzed.length + open.length ? String(analyzed.length + open.length) : "";
    const board = $("#appboard"); board.innerHTML = "";
    const column = (name, cls, note, list, card) => {
      const col = document.createElement("section"); col.className = "column " + cls;
      col.innerHTML = `<div class="column-heading"><h3>${name}${window.kInfo ? kInfo(note, "About " + name) : ""}</h3><span class="count">${list.length}</span></div>`;
      if (!list.length) col.insertAdjacentHTML("beforeend", `<div class="empty">Nothing here</div>`);
      list.forEach((x) => col.append(card(x)));
      board.append(col);
    };
    column("Analyzed", "col-green", "JD analyzer found no blocker - build a tailored resume (or Build all resumes)", analyzed, jobCard);
    column("Resume Ready", "col-blue", "Apply to all: the supervising agent decides apply / skip / hold for each, then Kairo fills and submits the ones it approves.", ready, appCard);
    column("Needs you", "col-amber", "The agent stopped or the supervisor is holding it for you: a new question, a CAPTCHA or sign-in, or a concern - the reason is on the card", needs, appCard);
    column("Low fit", "col-violet", "Outside your target roles, outside the US, longer than one summer, both AI reviewers under 40, or skipped by the supervisor. Your call", lowList,
      (x) => { const card = x.status ? appCard(x) : jobCard(x); const f = fitMap[x.key] || {};
        if (x.status && applyOf(x).state === "supervisor_skip" && !low(x.key)) { card.insertAdjacentHTML("afterbegin", '<span class="origin-tag lowfit">SUPERVISOR: SKIP</span>'); return card; }
        card.insertAdjacentHTML("afterbegin", `<span class="origin-tag lowfit">${f.level === "ineligible" ? "NOT ELIGIBLE" : "LOW FIT"}</span>`);
        const st = card.querySelector(".state"); if (st) st.insertAdjacentHTML("afterend", `<p class="muted tiny">Why: ${esc((f.reasons || []).join("; "))}</p>`);
        return card; });
  }
  function appCard(a) {
    const ap = applyOf(a), st = ap.state;
    const need = NEEDS.includes(st);
    const color = need ? "orange" : st === "running" || st === "queued" ? "yellow" : st === "awaiting_approval" ? "green" : "neutral";
    const n = document.createElement("article"); n.className = "job-card card-" + color; n.tabIndex = 0; n.dataset.key = a.key;
    const fp = a.five_part || {}, story = fp.min != null ? ` · story ${fp.min}/5` : "";     // weakest entry on the page
    const line = st ? `${APPLY_TXT[st] || st}${ap.reason ? " · " + ap.reason : ""}` : `Resume ready · ATS ${a.ats_match ?? "–"}/100${story}`;
    n.innerHTML = (need ? '<span class="origin-tag needs">NEEDS YOU</span>' : "") +
      `<p class="company">${esc(a.company)}${demoTag(a)}</p><h4>${esc(a.title)}</h4><p class="loc">${esc((a.location || "Location not stated").split(";")[0])}</p>` +
      `<p class="state ${color}">${esc(line)}</p>` + (st ? `<p class="muted tiny">ATS ${a.ats_match ?? "–"}/100${ap.at ? " · " + fmt(ap.at) : ""}${ap.ats ? " · " + esc(ap.ats) : ""}</p>` : "");
    const ag = a.agent || null;
    const sv = a.supervisor || null;
    if (sv && sv.decision && !String(st || "").startsWith("supervisor")) n.insertAdjacentHTML("beforeend", `<p class="muted tiny">Supervisor: ${esc(sv.decision)} - ${esc(sv.reason || "")}</p>`);
    if (ag) n.insertAdjacentHTML("beforeend", `<p class="muted tiny">Resume agent: ${ag.covered_reqs}/${ag.total_reqs} requirements shown${ag.max_overlap && ag.max_overlap.company ? ` · ${ag.max_overlap.pct}% same as ${esc(ag.max_overlap.company)}` : ""}${(ag.projects || []).length ? " · projects: " + esc(ag.projects.slice(0, 3).join(", ")) : ""}</p>`);
    const act = document.createElement("div"); act.className = "card-actions";
    const btn = (label, cls, fn) => { const b = document.createElement("button"); b.className = cls; b.textContent = label; b.onclick = (e) => { e.stopPropagation(); fn(b); }; act.append(b); };
    if (ag && (ag.gap_questions || []).length) btn(`Answer ${ag.gap_questions.length} question${ag.gap_questions.length === 1 ? "" : "s"}`, "apply", () => openGaps(a.key));
    if (st === "needs_answer") btn(`Answer ${(ap.pending || []).length} question${(ap.pending || []).length === 1 ? "" : "s"}`, "apply", () => openAnswers(a.key));
    if (need && st !== "needs_answer" && st !== "supervisor_hold") btn("Apply kit", "apply", () => openKit(a.key));
    if (st === "awaiting_approval") btn("Approve & submit", "primary", (b) => approve([a.key], b));
    if (st === "supervisor_hold" || st === "supervisor_skip") btn("Apply anyway", "primary", (b) => approve([a.key], b));
    if (ap.approved && st === "queued") btn("Withdraw approval", "quiet", (b) => unapprove(a.key, b));
    if (!need && st !== "running" && st !== "queued" && st !== "awaiting_approval") btn("Prepare (fill, no submit)", "apply", (b) => runApply(a.key, true, b));
    if (ap.has_shot) btn("What the agent saw", "quiet", () => window.open(`/api/apply/${a.key}/shot`, "_blank", "noopener"));
    btn("View Resume", "quiet", () => download(a.key, "resume"));
    if (st !== "running" && st !== "queued") btn("Rebuild resume", "quiet", (b) => rebuild(a.key, b));
    if (a.status === "resume_ready" && !["running", "submitted", "unverified"].includes(st)) btn("Remove resume", "danger", (b) => removeResume(a.key, b));
    btn("Details", "quiet", () => openApp(a.key));
    n.append(act);
    n.onclick = () => openApp(a.key); n.onkeydown = (e) => { if (e.key === "Enter") openApp(a.key); };
    return n;
  }
  // Resume agent gap questions: answered once, true answers saved to your master data, then the resume is rebuilt
  async function openGaps(key) {
    const a = appFor(key); if (!a || !a.agent) return;
    const qs = a.agent.gap_questions || [];
    let recs = [];
    try { recs = await api("/api/resume/records"); } catch (e) {}
    const opts = (sel) => recs.map((r) => `<option value="${esc(r.id)}"${r.id === sel ? " selected" : ""}>${r.group === "experience" ? "Job" : "Project"}: ${esc(r.name)}</option>`).join("");
    show(`Questions - ${a.company}`, `<p class="muted">Skill questions: the posting asks for these and your records don't show them. Story questions: an entry on
      this resume doesn't yet say its problem, result or your role (target 5/5 per entry). Answer only if true -
      a "yes" becomes a verified line on the job or project you pick (your master data), and the resume is rebuilt. "No" is remembered and never asked again.</p>
      <form id="gapform">${qs.map((q) => `<div class="qa" data-id="${esc(q.id)}" data-skill="${esc(q.skill)}"><p><b>${esc(q.requirement)}</b></p>
        <label class="opt"><input type="radio" name="${esc(q.id)}" value="no" checked> No, I haven't</label>
        <label class="opt"><input type="radio" name="${esc(q.id)}" value="yes"> Yes - here is where and how:</label>
        <select class="g-rec"><option value="">Where did you do it?</option>${opts(q.record_id)}</select>
        <textarea class="g-text" rows="2" placeholder="One true sentence in your words, e.g. 'Built and presented weekly demos of the HMIS modules to department heads.'"></textarea></div>`).join("")}
      <div class="review-actions"><button class="primary" type="submit">Save &amp; rebuild resume</button></div><p class="err"></p></form>`);
    $("#gapform").onsubmit = async (e) => {
      e.preventDefault();
      const answers = [...document.querySelectorAll("#gapform .qa")].map((q) => ({ id: q.dataset.id, skill: q.dataset.skill,
        used: (q.querySelector("input:checked") || {}).value === "yes", record_id: q.querySelector(".g-rec").value || null, text: q.querySelector(".g-text").value }));
      try { const r = await api(`/api/resume/${key}/gaps`, { method: "POST", body: JSON.stringify({ answers, rebuild: true }) });
        $("#detail").close(); appMsg(r.rebuilding ? `Saved ${r.saved} to your master data - rebuilding the ${a.company} resume (about a minute).` : "Saved - nothing to rebuild.", "ok");
        await load(); if (r.rebuilding) setTimeout(load, 70000);
      } catch (err) { $("#gapform .err").textContent = err.message; }
    };
  }
  async function removeResume(key, b) {
    const a = appFor(key) || {};
    if (!confirm(`Remove the resume for ${a.company || "this job"} - ${a.title || ""}?\nThe job goes back to the Analyzed column.`)) return;
    if (b) b.disabled = true;
    try { await api(`/api/board/applications/${key}/remove`, { method: "POST" }); appMsg(`${a.company}: resume removed - the job is back in Analyzed.`, "ok"); if ($("#detail").open) $("#detail").close(); await load(); }
    catch (e) { appMsg(e.message, "err"); if (b) b.disabled = false; }
  }
  async function rebuild(key, b) {
    const a = appFor(key) || {};
    if (!confirm(`Rebuild the resume for ${a.company || "this job"} from scratch? The current version is replaced.`)) return;
    if (b) { b.disabled = true; b.textContent = "Rebuilding…"; }
    S.start("Resume Builder");
    try {
      const r = await api(`/api/board/jobs/${key}/resume`, { method: "POST" });
      S.done(r.elapsed_s || 0, `Resume rebuilt (version ${r.versions})`);
      appMsg(`${a.company}: resume rebuilt - version ${r.versions}, ATS ${r.ats_match ?? "–"}/100.`, "ok");
      await load(); openApp(key);
    } catch (e) { S.fail(e.message); appMsg(e.message, "err"); if (b) { b.disabled = false; b.textContent = "Rebuild resume"; } }
  }
  async function runApply(key, dry, b) {          // Kairo: from a card only 'Prepare' runs; submitting needs Approve
    if (b) b.disabled = true;
    try {
      await api(`/api/apply/${key}/run`, { method: "POST", body: JSON.stringify({ dry_run: true }) });
      appMsg("Preparing - the agent fills the form and stops before Submit. Then the card asks for your approval (about a minute).", "ok");
      setTimeout(load, 1500); pollApps();
    } catch (e) { appMsg(e.message, "err"); if (b) b.disabled = false; }
  }
  async function approve(keys, b) {
    const list = keys.map((k) => appFor(k)).filter(Boolean);
    if (!list.length) return;
    const names = list.slice(0, 12).map((a) => `• ${a.company} - ${a.title}`).join("\n") + (list.length > 12 ? `\n…and ${list.length - 12} more` : "");
    if (!confirm(`Submit ${list.length === 1 ? "this application" : list.length + " applications"} with the answers the agent filled?\n\n${names}\n\nOnly these are submitted (30 a day, one per company per week).`)) return;
    if (b) b.disabled = true;
    try { const r = await api("/api/apply/approve", { method: "POST", body: JSON.stringify({ keys }) });
      appMsg(`Approved ${r.approved} - the agent submits them one at a time; submitted ones move to the Application Dashboard.`, "ok"); await load(); pollApps(); }
    catch (e) { appMsg(e.message, "err"); if (b) b.disabled = false; }
  }
  async function unapprove(key, b) {
    if (b) b.disabled = true;
    try { await api(`/api/apply/${key}/unapprove`, { method: "POST" }); appMsg("Approval withdrawn - it will not be submitted.", "ok"); await load(); }
    catch (e) { appMsg(e.message, "err"); if (b) b.disabled = false; }
  }
  let appPoll = null;
  function pollApps() {
    if (appPoll) return;
    let n = 0;
    appPoll = setInterval(async () => {
      n++; await load();
      const busyNow = apps.some((a) => ["running", "queued"].includes(applyOf(a).state));
      if ((!busyNow && n > 2) || n > 60) { clearInterval(appPoll); appPoll = null; }
    }, 5000);
  }
  window.JarvisBoard.pollApps = pollApps;
  function appMsg(t, cls) { const p = $("#appstatus"); if (!p) return; p.className = "status " + (cls || ""); p.textContent = t; }

  // Option A: answer the agent's new questions once; they are remembered for every future form
  function openAnswers(key) {
    const a = appFor(key); if (!a) return;
    const pend = applyOf(a).pending || [];
    const field = (p, i) => {
      const nm = `q${i}`, d = p.draft || "";
      let input;
      if ((p.options || []).length && p.kind !== "checkboxes") {
        input = p.options.length <= 6 ? p.options.map((o) => `<label class="opt"><input type="radio" name="${nm}" value="${esc(o)}" ${o === d ? "checked" : ""}> ${esc(o)}</label>`).join("")
          : `<select name="${nm}"><option value="">Choose…</option>${p.options.map((o) => `<option ${o === d ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
      } else if (p.kind === "checkboxes") {
        input = (p.options || []).map((o) => `<label class="opt"><input type="checkbox" name="${nm}" value="${esc(o)}"> ${esc(o)}</label>`).join("");
      } else if (p.kind === "checkbox") {
        input = `<label class="opt"><input type="radio" name="${nm}" value="Yes"> Yes (tick it)</label><label class="opt"><input type="radio" name="${nm}" value="No"> No</label>`;
      } else {
        input = `<textarea name="${nm}" rows="${p.kind === "textarea" ? 5 : 2}">${esc(d)}</textarea>`;
      }
      return `<div class="qa" data-id="${esc(p.id)}" data-kind="${esc(p.kind)}"><p><b>${esc(p.label)}</b>${p.required ? ' <span class="muted">(required)</span>' : ""}</p>
        <p class="muted tiny">${esc(p.why || "")}${d ? " · Kairo drafted an answer - edit it if needed" : ""}${p.category ? " · remembered for every form that asks this" : " · remembered for this exact question"}</p>${input}</div>`;
    };
    show(`Answer once - ${a.company}`, `<p class="muted">The agent stopped on ${pend.length} question${pend.length === 1 ? "" : "s"} it has no approved answer for.
      Your answers are saved and reused on future forms; then it retries this application by itself.</p>
      <form id="qaform">${pend.map(field).join("")}<div class="review-actions"><button class="primary" type="submit">Save answers &amp; apply</button>
      <button class="quiet" type="button" id="qa-kit">Do it myself instead (Apply kit)</button></div><p class="err"></p></form>`);
    $("#qa-kit").onclick = () => openKit(key);
    $("#qaform").onsubmit = async (e) => {
      e.preventDefault();
      const answers = [...document.querySelectorAll("#qaform .qa")].map((q) => {
        const kind = q.dataset.kind, els = [...q.querySelectorAll("input,select,textarea")];
        let v;
        if (kind === "checkboxes") v = els.filter((x) => x.checked).map((x) => x.value);
        else if (els[0] && els[0].type === "radio") v = (els.find((x) => x.checked) || {}).value || "";
        else v = (els[0] || {}).value || "";
        return { id: q.dataset.id, value: v };
      });
      try {
        await api(`/api/apply/${key}/answers`, { method: "POST", body: JSON.stringify({ answers, retry: true }) });
        $("#detail").close(); appMsg("Saved. The agent is retrying this application.", "ok"); await load(); pollApps();
      } catch (err) { $("#qaform .err").textContent = err.message; }
    };
  }
  // Option C: Apply kit - open the employer page and fill it with Kairo Fill (phone bookmark / laptop extension)
  function openKit(key) {
    const a = appFor(key); if (!a) return;
    const ap = applyOf(a), url = ap.url || a.apply_url || "";
    const used = (ap.answers_used || []).filter((x) => x.answer && x.answer !== "resume attached");
    show(`Apply kit - ${a.company}`, `
      <p><b>Why the agent stopped:</b> ${esc(ap.reason || "this site is filled by you")}</p>
      <ol class="kit"><li><a class="btn-link" href="${esc(/^https?:/i.test(url) ? url : "#")}" target="_blank" rel="noopener">Open the application page ↗</a></li>
        <li><b>Phone:</b> tap the address bar, type <b>Kairo Fill</b>, tap the bookmark → <b>Fill this form</b>. <b>Laptop:</b> click the Kairo Fill extension icon.</li>
        <li>Read anything outlined in blue, finish anything outlined in orange, press the site's <b>Submit</b>.</li>
        <li>Tap <b>Mark applied</b> in the Kairo Fill panel (or below).</li></ol>
      <p class="muted tiny">First time? <a href="/fill/install" target="_blank" rel="noopener">Set up Kairo Fill</a> (one minute).</p>
      ${used.length ? `<h4>Your answers (tap to copy)</h4><div class="copylist">${used.map((x, i) => `<button class="quiet copy" data-i="${i}"><span class="muted tiny">${esc(x.label.slice(0, 90))}</span><br>${esc(x.answer.slice(0, 160))}</button>`).join("")}</div>` : ""}
      <div class="review-actions"><button class="apply" id="kit-res">Download resume</button><button class="primary" id="kit-done">I submitted it - Mark applied</button></div><p class="err"></p>`);
    document.querySelectorAll(".copylist .copy").forEach((b) => b.onclick = async () => {
      try { await navigator.clipboard.writeText(used[+b.dataset.i].answer); b.classList.add("copied"); setTimeout(() => b.classList.remove("copied"), 1200); } catch (e) {}
    });
    $("#kit-res").onclick = () => download(key, "resume");
    $("#kit-done").onclick = async () => {
      try { await api(`/api/apply/${key}/mark-applied`, { method: "POST" }); $("#detail").close(); appMsg(`${a.company}: marked as applied - it is on the Application Dashboard now.`, "ok"); await load(); }
      catch (e) { $("#detail-body").querySelector(".err").textContent = e.message; }
    };
  }

  // ---------------------------------------------------------------- actions (agents run on the server; timing is measured there)
  async function search() {
    const b = $("#findjobs"); b.disabled = true; S.start("Job Search");
    $("#searchstatus").className = "status"; $("#searchstatus").innerHTML = '<span class="spin"></span> Job Search agent: reading 7 feeds + the web and screening every description…';
    try {
      const r = await api("/api/board/search", { method: "POST" });
      const st = r.stats || {};
      $("#searchstatus").textContent = `Found ${r.found} eligible jobs (${r.new} new) and ${r.rejected} rejected by screening, from ${st.leads ?? "?"} leads; ${r.unscreened ?? 0} could not be read automatically.`;
      S.done(r.elapsed_s, "Job Search"); await load();
    } catch (e) { $("#searchstatus").className = "status err"; $("#searchstatus").textContent = e.message; S.fail(e.message); }
    b.disabled = false;
  }
  $("#findjobs").onclick = search;

  const COLUMN = { analyzed: "Analyzed (Resume page)", needs_review: "Needs Review", rejected: "Rejected by Screening", pending: "Pending Analysis" };
  async function analyze(key, force) {
    if (busy.has(key)) return;                                         // repeated clicks run one analysis
    const job = jobs.find((x) => x.key === key) || {};
    lastMoved = null; scrollOnce = false;          // a new Analyze click: stop pointing at the previous card
    busy.add(key); delete failed[key]; renderJobs();
    S.start("JD Analyzer"); $("#searchstatus").textContent = ""; $("#searchstatus").className = "status";
    try {
      const r = await api(`/api/board/jobs/${key}/analyze${force ? "?force=true" : ""}`, { method: "POST" });
      const where = COLUMN[r.screening] || r.screening, why = r.screening_reason ? ` - ${r.screening_reason}` : "";
      const msg = `Analysis complete: ${r.title || job.title || "job"} moved to ${where}${why}${r.cached ? " (saved result)" : ""}`;
      S.done(r.elapsed_s || 0, msg);
      const llm = (r.trace || []).find((t) => t.type === "llm_route");
      if (llm && llm.is_fallback) S.note(`OpenAI failed → ${llm.provider_name} (configured fallback)`);
      busy.delete(key); lastMoved = key; scrollOnce = busy.size === 0;   // never jump away from a card still analyzing
      await load(); document.dispatchEvent(new Event("jarvis:limits"));
      const st = $("#searchstatus");
      st.className = "status ok " + (r.screening || "");
      st.innerHTML = `${esc(msg)}${r.screening_quote ? ` <span class="muted">("${esc(r.screening_quote)}")</span>` : ""} <button class="quiet small" id="viewmoved">View Analysis</button>`;
      $("#viewmoved").onclick = () => openJob(key);
      if ($("#detail").open) openJob(key);
    } catch (e) {
      busy.delete(key); failed[key] = e.message;
      S.fail(e.message); alertIn(`${job.title || "Job"}: ${e.message}`); await load();      // e.g. a removed posting moved to red
    }
  }
  async function build(key) {
    S.start("Resume Builder");
    try {
      const r = await api(`/api/board/jobs/${key}/resume`, { method: "POST" });
      S.done(r.elapsed_s || 0, "Resume Builder + Checker");
      await load();
      if ($("#detail").open) $("#detail").close();
      if (window.showView) window.showView("apps");          // the card now lives in Resume -> Resume Ready
      openApp(key);
    } catch (e) { S.fail(e.message); alertIn(e.message); }
  }
  async function saveJob(key, b) {
    if (b) b.disabled = true;
    try { await api(`/api/board/jobs/${key}/save`, { method: "POST" }); $("#searchstatus").className = "status ok";
      $("#searchstatus").textContent = "Saved: moved to Needs Review (marked 'Earlier rejected') and it will not be deleted."; await load();
    } catch (e) { alertIn(e.message); if (b) b.disabled = false; }
  }
  async function addLink(key, url, box) {
    if (!/^https?:\/\//i.test(url)) { alertIn("Paste the full posting link, starting with https://"); return; }
    box.querySelector("button").disabled = true; S.start("JD Analyzer");
    try {
      const r = await api(`/api/board/jobs/${key}/link`, { method: "POST", body: JSON.stringify({ url }) });
      S.done(r.elapsed_s || 0, `Link added: moved to ${COLUMN[r.screening] || r.screening}`); await load();
    } catch (e) { S.fail(e.message); alertIn(e.message); await load(); }
  }
  window.JarvisBoard.analyze = (k) => analyze(k);
  function download(key, kind) { window.location.href = `/api/board/files/${key}/${kind}`; }
  function alertIn(msg) { $("#searchstatus").className = "status err"; $("#searchstatus").textContent = msg; }

  // Apply Now never changes the status by itself: it opens the posting and then ASKS what happened.
  async function applyNow(key, url) {
    const a = appFor(key);
    url = url || (a && a.apply_url) || ((jobs.find((j) => j.key === key) || {}).apply_url) || "";
    const safe = /^https?:\/\//i.test(url) ? url : "";
    if (safe) window.open(safe, "_blank", "noopener");             // the employer's own apply page, in a new tab
    if (!a) { alertIn("Opened the posting. Build a tailored resume first so Kairo can track this application."); return; }
    try { await api(`/api/board/applications/${key}/apply-opened`, { method: "POST" }); } catch (e) {}
    show(`Did you submit this application?`, `
      <p>${safe ? `The employer's application page opened in a new tab (<a href="${esc(safe)}" target="_blank" rel="noopener">open it again</a> if your browser blocked the pop-up).`
               : "No application link is saved for this job, so there is no page to open."} Kairo does not
      mark an application as submitted until you confirm it.</p>
      <div class="review-actions">
        <button class="primary" data-set="applied">Yes, I submitted it</button>
        <button class="quiet" data-close>Not yet</button></div>`);
    $("#detail-body").querySelectorAll("[data-set]").forEach((b) => b.onclick = () => setStatus(key, b.dataset.set, true));
    $("#detail-body").querySelector("[data-close]").onclick = () => $("#detail").close();
  }
  async function setStatus(key, status, confirmed, extra) {
    try {
      await api(`/api/board/applications/${key}`, { method: "PATCH", body: JSON.stringify({ status, confirmed: !!confirmed, ...(extra || {}) }) });
      await load(); openApp(key);
    } catch (e) { alertIn(e.message); const p = $("#detail-body").querySelector(".err"); if (p) p.textContent = e.message; }
  }

  // ---------------------------------------------------------------- details
  function show(title, html) { $("#detail-title").textContent = title; $("#detail-body").innerHTML = html; if (!$("#detail").open) $("#detail").showModal(); }
  $("#detail-close").onclick = () => $("#detail").close();
  const tile = (label, val, target, hint) => {
    const n = typeof val === "number" ? val : null;
    const cls = n == null ? "" : n >= target ? "good" : n >= target - 20 ? "warn" : "bad";
    return `<div class="tile ${cls}"><div class="tv">${n == null ? "–" : Math.round(n)}<span class="th"> / 100</span></div><div class="tl">${esc(label)}</div><div class="th">${esc(hint)}</div></div>`;
  };
  const findingsHtml = (fs, cls) => (fs || []).map((f) => `<div class="evidence ${cls}"><span class="rule">${esc((f.rule || "").replace(/_/g, " "))}</span>“${esc(f.quote)}”</div>`).join("");

  async function openJob(key) {
    let j;
    try { j = await api(`/api/board/jobs/${key}`); } catch (e) { return alertIn(e.message); }
    const a = appFor(key), an = j.analysis, [color, text] = jobState(j);
    const have = an ? an.have || [] : [], miss = an ? an.missing || [] : [];
    show(`${j.title} - ${j.company}`, `
      ${color === "red" ? '<span class="reject-label">REJECTED BY SCREENING</span>' : ""}${j.demo ? '<span class="demo-tag">DEMO DATA - fictional posting</span>' : ""}
      <dl class="kv"><dt>Company</dt><dd>${esc(j.company)}</dd><dt>Location</dt><dd>${esc(j.location || "not stated")}</dd>
        <dt>Posted</dt><dd>${esc(j.posted || "not stated")}</dd><dt>Role family</dt><dd>${esc(FAM[j.family] || j.family || "–")}</dd>
        <dt>Screening status</dt><dd class="state ${color}">${esc(text)}</dd><dt>Source</dt><dd>${esc(j.source || "–")}</dd></dl>
      <h4>Eligibility screening</h4>
      ${j.screening === "needs_review" ? `<p class="state orange">Needs review: ${esc(j.screening_reason || "eligibility could not be determined")}${j.screening_quote ? ` - "${esc(j.screening_quote)}"` : ""}. Read the posting before applying; this is not a confirmed pass.</p>` : ""}
      ${(() => {      // the Analyze result is the latest word on eligibility; the search-time screen is the fallback
        const fs = ((an && an.eligibility && an.eligibility.findings) || []).filter((f) => f.severity !== "info");
        const list = fs.length ? fs : (j.findings || []);
        if (list.length) return findingsHtml(list, color === "red" ? "red" : "yellow");
        if (color === "red") return `<p class="state red">Rejected: ${esc(j.screening_reason || "eligibility blocker")}${j.screening_quote ? ` - "${esc(j.screening_quote)}"` : ""}</p>`;
        return '<p class="muted">No blocker or warning sentence found in the description.</p>';
      })()}
      ${an ? `<h4>JD analysis</h4><p>${esc(an.summary || "")}</p>
        <dl class="kv"><dt>Job hard skills proven by your records</dt><dd>${have.length} of ${have.length + miss.length}${an.match_pct != null ? ` (${an.match_pct}%)` : ""}</dd>
          <dt>Analysis by</dt><dd>${esc(an.llm || "deterministic tools only")}</dd></dl>
        ${(an.good || []).length ? `<p><b>What's good</b></p><ul>${an.good.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
        ${(an.lacking || []).length ? `<p><b>What's lacking</b></p><ul>${an.lacking.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
        ${an.advice ? `<p><b>Advice:</b> ${esc(an.advice)}</p>` : ""}
        <p><b>Keywords</b> <span class="muted">(✓ proven by your records · ✗ not shown · * required by the posting)</span></p>
        <div class="chips">${have.map((k) => `<span class="chip have">✓ ${esc(k.skill)}${k.required ? " *" : ""}</span>`).join("")}${miss.map((k) => `<span class="chip miss">✗ ${esc(k.skill)}${k.required ? " *" : ""}</span>`).join("")}</div>
        ${(an.eligibility && an.eligibility.findings || []).length ? `<p><b>Eligibility lines found by the analyzer</b></p>${findingsHtml(an.eligibility.findings, an.eligibility.status === "blocked" ? "red" : "yellow")}` : ""}`
      : color === "red" ? "" : '<h4>JD analysis</h4><p class="muted">Not analyzed yet.</p>'}
      ${a ? `<h4>Application</h4><p>${esc(STAGE[a.status] || a.status)} · ATS ${a.ats_match ?? "–"}/100 - <a href="#" id="toapp">open application details</a></p>` : ""}
      <details><summary>Job description</summary><div class="jd">${esc(j.description || "(no description stored)")}</div></details>
      <div class="review-actions">
        ${color === "yellow" ? '<button class="primary" id="d-an">Analyze</button>' : ""}
        ${color === "green" ? '<button class="quiet" id="d-rean">Re-run analysis</button>' : ""}
        ${color === "green" && !a ? '<button class="primary" id="d-build">Build tailored resume</button>' : ""}
        ${a ? '<button class="apply" id="d-res">View Resume</button>' : ""}
        ${j.apply_url && color !== "red" ? `<button class="quiet" id="d-apply">Apply Now ↗</button>` : ""}
        <button class="danger" id="d-dismiss">Not interested</button></div><p class="err"></p>`);
    const on = (id, fn) => { const b = document.getElementById(id); if (b) b.onclick = fn; };
    on("d-an", () => analyze(key)); on("d-rean", () => analyze(key, true)); on("d-build", () => build(key));
    on("d-res", () => download(key, "resume")); on("d-apply", () => applyNow(key, j.apply_url));
    on("toapp", (e) => { e.preventDefault(); openApp(key); });
    on("d-dismiss", async () => { await api(`/api/board/jobs/${key}/dismiss`, { method: "POST" }); $("#detail").close(); load(); });
  }

  function agentReport(g) {
    const band = { direct: "Direct", transferable: "Transferable", adjacent: "Adjacent", gap: "Gap" };
    return `<h4>Resume agent report</h4>
      <p class="muted small">${esc(g.function || "")}${g.selection_why ? " · Why these projects: " + esc(g.selection_why) : ""}</p>
      <dl class="kv"><dt>Requirements shown on the page</dt><dd>${g.covered_reqs} of ${g.total_reqs}${g.self_check_retry ? " (self-check recomposed the page once)" : ""}</dd>
        <dt>Projects chosen for this job</dt><dd>${esc((g.projects || []).join(", ") || "-")}</dd>
        <dt>Old builder would have used</dt><dd>${esc((g.old_builder_projects || []).join(", ") || "-")}</dd>
        <dt>Same lines as your closest other resume</dt><dd>${g.max_overlap && g.max_overlap.company ? `${g.max_overlap.pct}% (${esc(g.max_overlap.company)} - ${esc(g.max_overlap.title || "")})` : "no other resume to compare"}</dd>
        ${(g.missing_provable || []).length ? `<dt>Posting terms your records prove but the page lacks</dt><dd>${esc(g.missing_provable.join(", "))}</dd>` : ""}</dl>
      <details><summary>Requirement → evidence map (${(g.requirements || []).length})</summary><ul>${(g.requirements || []).map((r) =>
        `<li><b>${esc(band[r.band] || r.band)}</b>${r.on_page ? " · on the page" : r.band === "gap" ? "" : " · not on the page"} - ${esc(r.req)}${(r.evidence || [])[0] ? `<br><span class="muted tiny">“${esc(r.evidence[0])}”</span>` : ""}</li>`).join("")}</ul></details>`;
  }
  function writersLine(t) {
    const ws = (t.writers || []).filter((w) => !w.error);
    if (!ws.length) return t.model ? ` (${esc(t.model)})` : "";
    const down = (t.writers || []).filter((w) => w.error).map((w) => `${esc(w.name)} unavailable`);
    return ` - ${ws.map((w) => `${esc(w.name)} wrote ${w.chosen}`).join(", ")}${down.length ? " (" + down.join(", ") + ")" : ""}, each draft fact-checked by the other model`;
  }
  function aiReviews(ai, gaps) {
    if (!ai || !(ai.reviews || []).length) return "";
    const cards = ai.reviews.map((r) => r.status === "ok"
      ? `<div class="tile"><div class="tv">${r.score}</div><div class="tl">${esc(r.reviewer)} · ${esc(r.model)}</div><div class="th">${esc(r.reason || "")}${r.fix ? "<br>Suggestion (not applied): " + esc(r.fix) : ""}</div></div>`
      : `<div class="tile"><div class="tv">–</div><div class="tl">${esc(r.reviewer)} · unavailable</div><div class="th">${esc(r.why || "")}; no other model was substituted</div></div>`).join("");
    const g = (gaps || []).length ? ` Suggestions that need experience your records don't show (${gaps.map(esc).join(", ")}) cannot be added honestly; wording or ordering suggestions you can apply yourself.` : "";
    return `<h4>Independent AI reviews (advisory, not applied, not averaged)</h4>
      <p class="muted small">Two independent models score the finished resume. Their suggestions are advice only - they are not fed back into the resume, so the reviewers stay independent judges.${g}</p><div class="tiles">${cards}</div>
      ${ai.disagreement ? `<p class="muted"><b>The reviewers disagree by ${ai.spread} points</b> - read both reasons; the measured scores above are the ones to rely on.</p>` : ""}`;
  }

  function openApp(key) {
    const a = appFor(key); if (!a) return;
    const t = a.tailoring || {};
    const history = (a.history || []).map((h) => `<li>${fmt(h.at)} - ${h.event === "opened_apply_link" ? "opened the apply link (status unchanged)" : h.event === "auto_apply" ? "auto-apply: " + esc(APPLY_TXT[h.state] || h.state) + (h.note ? " - " + esc(h.note) : "") : esc(STAGE[h.status] || h.status)}${h.by === "user" ? " (set by you)" : h.by === "agent" ? " (by the agent)" : h.by && h.by.startsWith("you") ? " (by you)" : ""}</li>`).join("");
    show(`${a.title} - ${a.company}`, `
      ${a.status === "rejected" ? '<span class="reject-label">REJECTED BY EMPLOYER</span>' : ""}${a.demo ? '<span class="demo-tag">DEMO DATA</span>' : ""}
      <dl class="kv"><dt>Status</dt><dd>${esc(STAGE[a.status] || a.status)}</dd><dt>Location</dt><dd>${esc(a.location || "not stated")}</dd>
        <dt>Resume built</dt><dd>${fmt(a.created)} · version ${a.versions || 1}</dd><dt>Applied (confirmed by you)</dt><dd>${fmt(a.applied_at)}</dd>
        <dt>Apply link opened</dt><dd>${fmt(a.apply_opened_at)}</dd></dl>
      ${a.status === "rejected" ? `<h4>Rejection details</h4><p>${esc(a.rejection_note || a.notes || "No rejection note recorded.")}</p>` : ""}
      <h4>Resume scores (from the resume checker on the file as rendered)</h4>
      <div class="tiles">${tile("ATS keyword match", a.ats_match, 85, "share of the posting's keywords found + ATS format checks; target 85")}
        ${tile("Jobscan-style estimate", a.jobscan_estimate, 80, "same match counting boilerplate keywords too")}
        ${tile("Resume quality", a.quality, 85, "deterministic: relevance, bullets, numbers, truthfulness")}
        ${tile("Page filled", a.fill != null ? a.fill * 100 : null, 95, "share of one page used")}</div>
      <p>${a.gate_ok ? "✓ Fabrication gate passed - every line traces to the verified profile." : "✗ Fabrication gate did not pass."}</p>
      <p class="muted">${t.changes && t.changes.length ? `Resume agent reworded ${t.changed} of ${t.tried} bullets for this posting${writersLine(t)}; ${t.rejected || 0} drafts rejected by the checks.` : esc(t.note || "Selection and order tailored to the role; wording kept as verified.")}</p>
      ${a.agent ? agentReport(a.agent) : ""}
      ${aiReviews(a.ai_reviews, a.gaps)}
      ${(a.fixes || []).length ? `<h4>Top fixes from the checker (${a.fixes.length})</h4><ul>${a.fixes.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : ""}
      ${(a.gaps || []).length ? `<h4>Required skills your records don't prove (${a.gaps.length})</h4><p class="muted">${a.gaps.map(esc).join(", ")} - add only if true.</p>` : ""}
      ${a.apply && a.apply.state ? `<h4>Auto-apply</h4><p>${esc(APPLY_TXT[a.apply.state] || a.apply.state)}${a.apply.reason ? " - " + esc(a.apply.reason) : ""}</p>
        ${(a.apply.answers_used || []).length ? `<details><summary>Answers the agent used (${a.apply.answers_used.length})</summary><ul>${a.apply.answers_used.map((x) => `<li><span class="muted">${esc(x.label.slice(0, 120))}</span> - ${esc(String(x.answer).slice(0, 300))} <span class="muted tiny">(${esc(x.source || "")})</span></li>`).join("")}</ul></details>` : ""}` : ""}
      <h4>Application progress</h4><ul>${history || "<li>No events</li>"}</ul>
      <h4>Update status manually</h4>
      <div class="review-actions">
        <select id="d-status">${["resume_ready", "incomplete", "applied", "oa", "interview", "offer", "rejected", "withdrawn"].map((s) => `<option value="${s}" ${s === a.status ? "selected" : ""}>${esc(STAGE[s])}</option>`).join("")}</select>
        <label style="display:flex;gap:6px;align-items:center;margin:0"><input type="checkbox" id="d-confirm" style="width:auto"> I confirm this is accurate</label>
        <button class="primary" id="d-save">Save status</button></div>
      <label for="d-notes">Notes${a.status === "rejected" ? " / rejection details" : ""}</label><textarea id="d-notes" rows="3">${esc(a.status === "rejected" ? (a.rejection_note || a.notes || "") : (a.notes || ""))}</textarea>
      <div class="review-actions"><button class="quiet" id="d-savenote">Save note</button>
        <button class="apply" id="d-res">View Resume (.docx)</button><button class="quiet" id="d-rebuild">Rebuild resume</button>${a.status === "resume_ready" ? '<button class="danger" id="d-remove">Remove resume</button>' : ""}${a.report_name ? '<button class="quiet" id="d-rep">View Score Report</button>' : ""}
        ${a.status === "resume_ready" ? '<button class="primary" id="d-apply">Apply Now ↗</button>' : ""}
        ${["incomplete", "withdrawn"].includes(a.status) ? '<button class="primary" id="d-apply">Continue Application ↗</button>' : ""}</div>
      <p class="err"></p>`);
    const on = (id, fn) => { const b = document.getElementById(id); if (b) b.onclick = fn; };
    on("d-res", () => download(key, "resume")); on("d-rep", () => download(key, "report")); on("d-apply", () => applyNow(key, a.apply_url));
    on("d-rebuild", (e) => rebuild(key, e.currentTarget)); on("d-remove", (e) => removeResume(key, e.currentTarget));
    on("d-save", () => {
      const s = $("#d-status").value;
      if (!$("#d-confirm").checked) { $("#detail-body").querySelector(".err").textContent = "Tick “I confirm this is accurate” to change the status."; return; }
      setStatus(key, s, true, s === "rejected" ? { rejection_note: $("#d-notes").value } : {});
    });
    on("d-savenote", () => setStatus(key, null, false, a.status === "rejected" ? { rejection_note: $("#d-notes").value } : { notes: $("#d-notes").value }));
  }
})();
