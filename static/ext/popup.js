const $ = (s) => document.querySelector(s);
$("#fill").onclick = () => chrome.runtime.sendMessage({ cmd: "fill" }, () => window.close());
$("#test").onclick = () => chrome.runtime.sendMessage({ cmd: "start", limit: 3 }, () => show());
$("#all").onclick = () => chrome.runtime.sendMessage({ cmd: "start" }, () => show());
$("#stop").onclick = () => chrome.runtime.sendMessage({ cmd: "stop" }, () => show());
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
async function show() {
  const { run = {} } = await chrome.storage.local.get("run");
  const r = run.results || [], w = run.waiting || [];
  const sub = r.filter((x) => x.state === "submitted").length;
  const t = r.filter((x) => x.elapsed_s);
  const avg = t.length ? (t.reduce((a, x) => a + x.elapsed_s, 0) / t.length / 60).toFixed(1) + " min each" : "";
  const now = (run.current || []).join(" | ");
  $("#st").textContent = run.error ? "Error: " + run.error : run.note ? run.note :
    run.running ? `Working: ${run.done || 0} of ${run.total ?? "?"} done · ${sub} submitted · ${w.length} waiting for you${avg ? " · " + avg : ""}${now ? " · now: " + now : ""}` :
    run.total != null ? `Finished: ${sub} submitted of ${run.total} · ${w.length} waiting for you${avg ? " · " + avg : ""}` : $("#st").textContent;
  $("#wh").hidden = !w.length;
  $("#wait").innerHTML = w.map((x) => `<li class="w"><b>${esc(x.company)}</b> - ${esc(x.title)}<br><span class="m">Your part: ${esc(x.need)}</span><br>` +
    `<button class="g" data-tab="${x.tabId}">Go to this tab</button></li>`).join("");
  $("#wait").querySelectorAll("[data-tab]").forEach((b) => b.onclick = () => chrome.runtime.sendMessage({ cmd: "goto", tabId: Number(b.dataset.tab) }));
  $("#res").innerHTML = r.slice(-40).reverse().map((x) => `<li class="${x.state === "submitted" ? "ok" : "no"}">${esc(x.company)}: ${esc(x.state === "waiting_you" ? "waiting for you" : x.state)}` +
    `${x.elapsed_s ? ` (${Math.round(x.elapsed_s / 6) / 10} min)` : ""}${x.state !== "submitted" ? " - " + esc(x.reason) : ""}</li>`).join("");
}
show(); setInterval(show, 2000);
