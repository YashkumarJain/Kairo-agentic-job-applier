// Kairo UI shell (was Jarvis): tabs, owner sign-in / demo mode, the live agent status line, and the Assistant chat
// (POST /api/chat, SSE read with fetch() + ReadableStream).
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function el(tag, cls, html) { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; }
const AGENT = { supervisor: "Supervisor", job_search: "Job Search", knowledge: "Knowledge (RAG)", job_analysis: "JD Analyzer",
  resume: "Resume Builder", resume_checker: "Resume Checker", writer: "Writer", pipeline_join: "Pipeline join" };
const agentName = (a) => AGENT[a] || (String(a || "").startsWith("prepare_one#") ? "Resume Builder " + a.split("#")[1] : a);

// ---------------------------------------------------------------- tabs: Assistant -> Jobs -> Applications (Assistant first)
function placeStatus(v) {            // Assistant: bottom of the right-hand panel; boards: bottom-right corner
  const bar = $("#agentbar");
  if (v === "assistant") { $("#side").append(bar); bar.classList.add("docked"); }
  else { document.body.append(bar); bar.classList.remove("docked"); }
}
function showView(v) {
  placeStatus(v);
  document.querySelectorAll(".view-tab").forEach((x) => { const on = x.dataset.v === v; x.classList.toggle("on", on); x.setAttribute("aria-selected", on); });
  document.querySelectorAll(".view").forEach((x) => x.classList.toggle("on", x.id === "view-" + v));
  document.dispatchEvent(new CustomEvent("jarvis:view", { detail: v }));
}
document.querySelectorAll(".view-tab").forEach((t) => t.onclick = () => showView(t.dataset.v));

// ---------------------------------------------------------------- live agent status (real events, measured time)
const Status = (() => {
  const bar = $("#agentbar"), txt = $("#agenttext"), dot = bar.querySelector(".dot");
  let t0 = 0, agent = "", timer = null, note = "";
  const set = (cls, text) => { bar.className = "agentbar " + cls; dot.className = "dot " + (cls === "run" ? "run" : cls === "fail" ? "fail" : cls ? "" : "idle"); txt.textContent = text; bar.title = text; };
  const tick = () => set("run", `Running: ${agent || "Supervisor"} | Elapsed: ${((performance.now() - t0) / 1000).toFixed(1)}s${note ? " | " + note : ""}`);
  return {
    start(name) { t0 = performance.now(); agent = name || "Supervisor"; note = ""; clearInterval(timer); tick(); timer = setInterval(tick, 100); },
    agent(name) { agent = name; tick(); },
    note(n) { note = n; tick(); },
    // totalS: the server-measured duration of the whole request
    done(totalS, summary, hadErrors) { clearInterval(timer); timer = null;
      set(hadErrors ? "fail" : note ? "warn" : "", `${hadErrors ? "Finished with errors" : "Done"}: ${summary || agent} | Total: ${Number(totalS).toFixed(1)}s${note ? " | " + note : ""}`); },
    fail(msg) { clearInterval(timer); timer = null; set("fail", `Failed: ${agent} | ${msg}`); },
    busy: () => timer !== null,
  };
})();
window.JarvisStatus = Status;
window.JarvisAgentName = agentName;

// ---------------------------------------------------------------- owner sign-in / demo mode
let MODE = null;
async function whoami() {
  try {
    const r = await (await fetch("/api/me")).json();
    const changed = MODE !== r.mode;
    MODE = r.mode;
    $("#mode").textContent = r.mode === "owner" ? "OWNER" : "DEMO";
    $("#mode").className = "pill " + (r.mode === "owner" ? "green" : "yellow");
    $("#mode").title = r.llm ? `Primary model: ${r.llm.model} (OpenAI) · fallback: ${r.llm.fallback}` : "";
    $("#signin").hidden = r.mode === "owner" || !r.owner_login;
    $("#logout").hidden = r.mode !== "owner";
    $("#demo-banner").hidden = r.mode !== "demo" || !!r.owner_only;
    if (r.kairo_demo) {                    // Kairo demo deployment: real agents, fictional candidate, practice employer site
      $("#mode").textContent = r.mode === "owner" ? "DEMO · YASH" : "DEMO";
      $("#mode").title = "Demo account: every agent is real; the candidate (Yash Demo) is fictional. Real employers are never submitted to - open /practice for the practice employer site.";
      if (r.mode === "owner" && !document.getElementById("practice-link")) {
        const a = document.createElement("a"); a.id = "practice-link"; a.href = "/practice"; a.target = "_blank"; a.rel = "noopener";
        a.className = "pill"; a.textContent = "Practice employer site ↗"; $("#mode").after(a);
      }
    }
    // v3 is owner-only: a visitor sees only the sign-in dialog
    document.body.classList.toggle("gated", !!r.owner_only && r.mode !== "owner");
    if (r.owner_only && r.mode !== "owner" && !$("#login").open) { $("#lerr").textContent = ""; $("#login").showModal(); }
    window.JARVIS_ME = r;
    const L = r.limits || {}, fmt = (k, n) => L[k] ? `${L[k].left}/${L[k].limit} ${n}` +
      (L[k].left ? "" : ` (next in ${Math.max(1, Math.round(L[k].retry_after_s / 60))} min)`) : "";
    $("#demo-limits").textContent = r.mode === "demo" && L.search ? "Left this hour: " +
      [fmt("chat", "chats"), fmt("search", "board searches"), fmt("analyze", "analyses"), fmt("resume", "resumes")].join(" · ") : "";
    if (changed) { resetChat(); if (r.mode === "demo") loadDemoConversation(); document.dispatchEvent(new CustomEvent("jarvis:auth", { detail: r.mode })); }
  } catch (e) { $("#mode").textContent = "OFFLINE"; }
}
document.addEventListener("jarvis:refresh", () => { if (MODE === "demo") whoami(); });
document.addEventListener("jarvis:limits", () => { if (MODE === "demo") whoami(); });
$("#signin").onclick = () => { $("#lerr").textContent = ""; $("#login").showModal(); $("#lu").focus(); };
$("#login-close").onclick = () => { if (!document.body.classList.contains("gated")) $("#login").close(); };
$("#login").addEventListener("cancel", (e) => { if (document.body.classList.contains("gated")) e.preventDefault(); });
$("#loginform").addEventListener("submit", async (e) => {
  e.preventDefault(); $("#lerr").textContent = "";
  const res = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: $("#lu").value, password: $("#lp").value }) });
  $("#lp").value = "";
  if (res.ok) { $("#login").close(); await whoami(); }
  else { const d = await res.json().catch(() => ({})); $("#lerr").textContent = d.detail || "sign-in failed"; }
});
$("#logout").onclick = async () => {        // clears personal data from the page, then back to demo mode
  await fetch("/api/logout", { method: "POST" });
  try { localStorage.removeItem("jarvis_thread"); } catch (e) {}
  document.dispatchEvent(new CustomEvent("jarvis:clear"));
  MODE = null; await whoami(); showView("assistant");
};

// ---------------------------------------------------------------- assistant chat (unchanged flow, new theme)
const messages = $("#messages"), form = $("#ask"), q = $("#q"), send = $("#send");
let threadId = null;
try { threadId = localStorage.getItem("jarvis_thread") || null; } catch (e) {}

document.querySelectorAll(".tab").forEach((t) => t.onclick = () => {
  document.querySelectorAll(".tab,.panel").forEach((x) => x.classList.remove("on"));
  t.classList.add("on"); $("#" + t.dataset.p).classList.add("on");
});
document.querySelectorAll(".ex").forEach((b) => b.onclick = () => { q.value = b.dataset.q; form.requestSubmit(); });
function resetChat() {
  threadId = null; try { localStorage.removeItem("jarvis_thread"); } catch (e) {}
  messages.querySelectorAll(".msg:not(.intro)").forEach((m) => m.remove());
  ["#route", "#trace", "#sources", "#jobs"].forEach((p) => $(p).innerHTML = ""); $("#meta").textContent = "";
}
$("#newchat").onclick = resetChat;

// ---------------------------------------------------------------- long-term memory panel (GET/POST /api/memory)
async function loadMemory() {
  const list = $("#memlist"); if (!list) return;
  try {
    const r = await fetch("/api/memory"); if (!r.ok) return;
    const d = await r.json(), items = d.items || [];
    $("#memcount").textContent = items.length ? items.length : "";
    list.innerHTML = items.length ? "" : '<li class="muted small">Nothing saved yet.</li>';
    items.slice().reverse().forEach((it) => {
      const li = el("li", "memitem", `<span>${esc(it.text)}</span><small class="muted"> · ${new Date(it.at * 1000).toLocaleDateString()} · ${esc(it.source || "chat")}</small>`);
      const x = el("button", "quiet small", "Forget"); x.type = "button";
      x.onclick = async () => { await fetch(`/api/memory/${encodeURIComponent(it.id)}/delete`, { method: "POST" }); loadMemory(); };
      li.append(x); list.append(li);
    });
  } catch (e) {}
}
const memform = $("#memform");
if (memform) memform.onsubmit = async (e) => {
  e.preventDefault();
  const t = $("#memtext").value.trim(); if (t.length < 3) return;
  const r = await fetch("/api/memory", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: t }) });
  if (!r.ok) { const d = await r.json().catch(() => ({})); alertLine(d.detail || "not saved"); } else $("#memtext").value = "";
  loadMemory();
};
function alertLine(msg) { const li = el("li", "memitem err", esc(msg)); $("#memlist").prepend(li); }
document.addEventListener("jarvis:refresh", loadMemory);
setTimeout(loadMemory, 1200);
document.addEventListener("jarvis:clear", resetChat);
q.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });

async function loadDemoConversation() {
  try {
    const d = await (await fetch("/api/demo/conversation")).json();
    (d.conversation || []).forEach((m) => {
      const n = el("div", "msg demo " + (m.role === "user" ? "user" : "bot"));
      n.innerHTML = `<span class="demo-tag">SAMPLE · DEMO</span> ` + esc(m.text);
      messages.append(n);
    });
  } catch (e) {}
}

function describe(ev) {
  switch (ev.type) {
    case "agent_route": return `<b>supervisor → ${esc(agentName(ev.to))}</b>${ev.planner ? ` (planner: ${esc(ev.planner)})` : ""}\n${esc(ev.why || "")}${ev.remaining && ev.remaining.length ? `\nqueue: ${esc(ev.remaining.map(agentName).join(", "))}` : ""}` +
      (ev.search ? `\nunderstood: roles ${esc((ev.search.roles || []).join(", ") || "any")} · companies ${esc((ev.search.companies || []).join(", ") || "any")} · ${esc(ev.search.employment_type || "")} · ${esc(ev.search.location || "")} · last ${ev.search.posted_within_days} days · limit ${ev.search.limit}${ev.search.batch ? " · daily run" : ""}` : "");
    case "llm_route": return `<b>${esc(agentName(ev.agent))} → ${esc(ev.provider_name)}</b> · ${esc(ev.model)}${ev.is_fallback ? " · <b>FALLBACK</b>" : ""}\ntask: ${esc(ev.task)} — ${esc(ev.why)}${ev.fallback_from && ev.fallback_from.length ? `\nfailed first: ${esc(ev.fallback_from.join("; "))}` : ""}`;
    case "mcp_tool_call": return `<b>${esc(agentName(ev.agent))} · MCP ${esc(ev.server)}.${esc(ev.tool)}</b> [${esc(ev.transport)}] ${esc(ev.status)} ${ev.elapsed_s ?? ""}s${ev.error ? "\n" + esc(ev.error) : ""}`;
    case "rag_retrieval": return `<b>${esc(agentName(ev.agent))} · RAG top-${ev.k}</b> (${esc(ev.kind)})\nqueries: ${esc((ev.queries || []).join(" | "))}\n${(ev.chunks || []).map((c) => esc(c.id) + " " + c.score).join("\n")}`;
    case "search_attempt": {
      const a = ev.args || {};
      return `<b>${esc(agentName(ev.agent))} · search ${ev.n}</b> → ${ev.found} job${ev.found === 1 ? "" : "s"} · ${esc(ev.decision || "")}\n` +
        `roles: ${esc((a.roles || []).join(", ") || "any")} · companies: ${esc((a.companies || []).join(", ") || "any")} · ` +
        `${esc(a.employment_type || "")} · ${esc(a.location || "")} · last ${a.posted_within_days} days · limit ${a.limit}` +
        (ev.why ? `\nmodel: ${esc(ev.why)}` : "");
    }
    case "ai_review": return `<b>${esc(agentName(ev.agent))} · AI review by ${esc(ev.reviewer)}</b> (${esc(ev.model)}, advisory) ` +
      (ev.status === "ok" ? `${ev.score}/100\n${esc(ev.reason || "")}` : `unavailable - ${esc(ev.why || "")}`);
    case "out_of_scope": return `<b>out of scope</b> — fixed reply, no agents or answer model ran${ev.why ? "\n" + esc(ev.why) : ""}`;
    case "agent_start": return `<b>${esc(agentName(ev.agent))}</b> started`;
    case "agent_done": return `<b>${esc(agentName(ev.agent))}</b> done in ${ev.elapsed_s}s`;
    case "llm_usage": return `<b>${esc(agentName(ev.agent))} usage</b> ${esc(ev.provider)} in ${ev.tokens_in} / out ${ev.tokens_out} tok · TTFT ${ev.ttft_s}s · $${ev.usd}`;
    case "pipeline_done": return `<b>daily run done</b>: ${ev.jobs} jobs prepared, ${ev.resumes} resumes (run ${esc(ev.run_id)})`;
    case "error": return `<b>error in ${esc(ev.where)}</b>: ${esc(ev.message)}`;
    default: return esc(JSON.stringify(ev));
  }
}
function md(html) {                 // the writer's light Markdown on already-escaped text: **bold**, [label](https://...), "- " bullets
  return html
    .replace(/\*\*([^*\n]+?)\*\*/g, "<b>$1</b>")
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, t, u) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`)
    .replace(/^(\s*)[-*] /gm, "$1• ")
    .replace(/^#{1,4} (.+)$/gm, "<b>$1</b>");
}
function linkCites(html) {
  return html.replace(/[\[【]((?:S\d+)(?:\s*[,;]\s*S\d+)*)[\]】]/g, (_, refs) =>
    refs.split(/\s*[,;]\s*/).map((r) => `<a class="cite" data-ref="${r}">[${r}]</a>`).join(""));
}

async function ask(text) {
  const user = el("div", "msg user"); user.textContent = text; messages.append(user);
  const bot = el("div", "msg bot"); const badges = el("div", "badges"); const body = el("div", "body"); const srcs = el("div", "srcs");
  let checking = null;
  bot.append(badges, body, srcs); messages.append(bot); messages.scrollTop = messages.scrollHeight;
  const card = el("div", "route-card", `<h4>${esc(text.slice(0, 80))}${text.length > 80 ? "…" : ""}</h4>`);
  $("#route").prepend(card);
  $("#trace").append(el("div", "ev", `<b>── new turn ──</b> ${esc(text.slice(0, 60))}`));
  let answer = "", hadErrors = false; const ran = new Set();
  send.disabled = true;
  Status.start("Supervisor");
  try {
    const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, thread_id: threadId }) });
    if (!res.ok || !res.body) { const d = await res.json().catch(() => ({})); throw new Error(d.detail || "HTTP " + res.status); }
    const reader = res.body.getReader(), dec = new TextDecoder(); let buf = "";
    for (;;) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let i; while ((i = buf.indexOf("\n\n")) >= 0) {
        const raw = buf.slice(0, i); buf = buf.slice(i + 2);
        const ev = (raw.match(/^event: (.*)$/m) || [])[1], data = JSON.parse((raw.match(/^data: (.*)$/m) || [, "null"])[1]);
        if (ev === "thread") { threadId = data.thread_id; try { localStorage.setItem("jarvis_thread", threadId); } catch (e) {} }
        else if (ev === "token") { if (!answer) Status.agent("Writer"); answer += data.text; body.innerHTML = linkCites(md(esc(answer))); messages.scrollTop = messages.scrollHeight; }
        else if (ev === "trace") {
          $("#trace").append(el("div", "ev " + data.type + (data.is_fallback ? " fallback" : ""), describe(data)));
          if (data.type === "agent_start") { Status.agent(agentName(data.agent)); ran.add(agentName(data.agent)); }
          if (data.type === "agent_route") Status.agent(agentName(data.to));
          if (data.type === "agent_route" && data.to !== "writer") badges.append(el("span", "badge agent", esc(agentName(data.to))));
          if (data.type === "llm_route") {
            badges.append(el("span", "badge" + (data.is_fallback ? " warn" : ""), `${esc(agentName(data.agent))}: ${esc(data.provider_name)}${data.is_fallback ? " (fallback)" : ""}`));
            card.append(el("div", "", `<b>${esc(agentName(data.agent))}</b> → ${esc(data.provider_name)} <span class="muted">(${esc(data.model)})</span>${data.is_fallback ? ` <b class="badge warn">FALLBACK</b>` : ""}<br><span class="muted">${esc(data.why)}</span>`));
            if (data.is_fallback) Status.note(`OpenAI failed → ${data.provider_name} (configured fallback)`);
          }
          if (data.type === "agent_route" && data.why && data.planner) card.append(el("div", "muted", "Plan: " + esc(data.why)));
          if (data.type === "search_attempt") {
            card.append(el("div", "muted", `Search ${data.n}: ${data.found} found${data.decision === "retry" ? " → the agent retries: " + esc(data.why || "") : ""}`));
            if (data.decision !== "retry" && data.n > 1) Status.note(`Job search checked its results and searched ${data.n} times`);
          }
          if (data.type === "out_of_scope") badges.append(el("span", "badge", "out of scope"));
          if (data.type === "error") { hadErrors = true; badges.append(el("span", "badge err", "error: " + esc(data.where))); if (data.where === "llm" || /:llm$/.test(data.where)) Status.note("LLM error: " + data.message); }
        }
        else if (ev === "board" && data.background) {
          checking && checking.remove();
          badges.append(el("span", "badge agent", `Background check: ${data.checked} more read · ${data.eligible} verified eligible · ${data.rejected} rejected by screening` +
            (data.still_unchecked ? ` · ${data.still_unchecked} could not be read` : "")));
          Status.note(`Jobs board updated: ${data.eligible} more eligible, ${data.rejected} more rejected after reading their pages`);
          document.dispatchEvent(new Event("jarvis:refresh"));
        }
        else if (ev === "board") { badges.append(el("span", "badge agent", `Jobs board: ${data.added} saved (verified eligible + not checked yet)` + (data.rejected ? ` · ${data.rejected} rejected by screening` : ""))); document.dispatchEvent(new Event("jarvis:refresh")); }
        else if (ev === "board_checking") { checking = el("span", "badge", `checking ${data.count} more postings for the Jobs board…`); badges.append(checking); send.disabled = false; }
        else if (ev === "memory") {
          const n = (data.saved || []).length, f = (data.forgot || []).length, r = (data.refused || []).length;
          badges.append(el("span", "badge agent", "Memory: " + [n ? n + " saved" : "", f ? f + " forgotten" : "", r ? r + " refused by guard" : ""].filter(Boolean).join(" · ")));
          loadMemory();
        }
        else if (ev === "done") send.disabled = false;
        else if (ev === "citations") renderSources(data, srcs);
        else if (ev === "jobs") { renderJobs(data); badges.append(el("span", "badge agent", `${data.rows.length} jobs prepared`)); document.dispatchEvent(new Event("jarvis:refresh")); }
        else if (ev === "usage") {
          $("#meta").textContent = `Total ${data.total_s}s · TTFT ${data.ttft_s ?? "–"}s · LLM ${data.llm_s}s · MCP ${data.mcp_s}s · est. $${data.usd}`;
          card.append(el("div", "muted", `⏱ ${data.total_s}s total, first token ${data.ttft_s ?? "–"}s` +
            (data.agents && data.agents.length ? "<br>" + data.agents.map((a) => `${esc(agentName(a.agent))} ${a.elapsed_s}s`).join(" · ") : "")));
          Status.done(data.total_s, `${ran.size || 1} agent${ran.size === 1 ? "" : "s"}`, hadErrors);
        }
        else if (ev === "error") { badges.append(el("span", "badge err", "error: " + esc(data.where))); $("#trace").append(el("div", "ev error", describe({ type: "error", ...data }))); }
      }
    }
  } catch (e) { body.textContent = (answer || "") + "\n[" + e.message + "]"; Status.fail(e.message); }
  send.disabled = false;
  if (answer) document.dispatchEvent(new CustomEvent("kairo:answer", { detail: answer }));   // voice reads it out
}

function renderJobs(d) {
  const p = $("#jobs"); p.innerHTML = "";
  p.append(el("div", "muted", `${d.rows.length} jobs · run ${esc(d.run_id)}` + (d.tracker ? ` · <a href="/api/files/${esc(d.run_id)}/${esc(d.tracker)}">download tracker (CSV)</a>` : "")));
  const t = el("table", "jobs");
  t.innerHTML = "<tr><th>#</th><th>Company / role</th><th>Notes</th><th>Resume</th></tr>";
  d.rows.forEach((r) => {
    const tr = el("tr", "");
    tr.innerHTML = `<td>${r.rank}</td><td><b>${esc(r.company)}</b><br>${esc(r.title)}<br><span class="muted">${esc(r.location || "")}</span></td>` +
      `<td class="muted">${esc((r.warnings || []).join(", ") || "eligible")}${r.ats_match != null ? "<br>ATS " + esc(r.ats_match) : ""}</td>` +
      `<td>${r.resume_file ? `<a href="/api/files/${esc(d.run_id)}/${encodeURIComponent(r.resume_file)}">.docx</a>` : "–"}</td>`;
    t.append(tr);
  });
  p.append(t);
  document.querySelector('.tab[data-p="jobs"]').click();
}

function renderSources(cites, inline) {
  const panel = $("#sources"); panel.innerHTML = "";
  const used = cites.filter((c) => c.cited);
  inline.innerHTML = used.length ? "Sources: " + used.map((c) => `<a class="cite" data-ref="${esc(c.ref)}">[${esc(c.ref)}]</a> ${esc(c.company || "")} ${esc(c.title || c.source)}`).join(" · ") : "";
  cites.forEach((c) => {
    const d = el("div", "src" + (c.cited ? " cited" : ""), `<b>[${esc(c.ref)}]</b> <span class="muted">${esc(c.kind)}</span><br>${esc(c.company || "")} ${esc(c.title || "")}<br><code>${esc(c.source)}</code>${c.url ? `<br><a href="${esc(c.url)}" target="_blank" rel="noopener">open source</a>` : ""}`);
    d.id = "src-" + c.ref; panel.append(d);
  });
}
messages.addEventListener("click", (e) => {
  const a = e.target.closest(".cite"); if (!a) return;
  document.querySelector('.tab[data-p="sources"]').click();
  const s = document.getElementById("src-" + a.dataset.ref); if (s) { s.scrollIntoView({ behavior: "smooth" }); s.style.outline = "2px solid var(--green)"; setTimeout(() => s.style.outline = "", 1500); }
});
form.addEventListener("submit", (e) => { e.preventDefault(); const t = q.value.trim(); if (!t || send.disabled) return; q.value = ""; ask(t); });

showView("assistant");
whoami();
