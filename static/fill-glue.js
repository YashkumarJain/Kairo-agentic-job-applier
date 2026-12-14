/* Kairo Fill glue (runs on the employer's page after fillcore.js). Shows a small panel; "Fill" opens a Kairo tab
   (your signed-in v3 app) that asks you to confirm, resolves your answers and sends them back. Works around page CSP
   because data travels by postMessage between tabs, not by network calls from the employer's page. */
(function () {
  if (window.__jarvisFill) { window.__jarvisFill.show(); return; }
  var core = JarvisFillCore, helper = null, lastAnswers = null;
  var host = document.createElement("div"); host.style.cssText = "position:fixed;z-index:2147483647;right:12px;bottom:12px;left:auto;max-width:340px";
  var root = host.attachShadow ? host.attachShadow({ mode: "open" }) : host;
  root.innerHTML = '<style>.p{font:14px/1.4 system-ui,sans-serif;background:#0b0b0b;color:#eee;border:1px solid #0d4560;border-radius:10px;padding:12px 12px 10px;box-shadow:0 6px 24px rgba(0,0,0,.5)}' +
    '.h{display:flex;justify-content:space-between;align-items:center;font-weight:700;color:#00b7ff;margin-bottom:6px}.x{background:none;border:0;color:#aaa;font-size:18px;cursor:pointer}' +
    'button.b{background:#00b7ff;color:#00121c;border:0;border-radius:6px;padding:9px 12px;font-weight:700;margin:6px 6px 0 0;cursor:pointer}button.q{background:#1a1a1a;color:#eee;border:1px solid #333}' +
    '.s{color:#bbb;font-size:13px;margin-top:4px;white-space:pre-line}</style>' +
    '<div class="p"><div class="h">Kairo Fill<button class="x" title="Close">×</button></div><div class="s" id="s">Fills this application with your approved answers and tailored resume. You review and press Submit.</div>' +
    '<button class="b" id="fill">Fill this form</button><button class="b q" id="mark">Mark applied</button></div>';
  document.documentElement.appendChild(host);
  var $ = function (id) { return root.getElementById ? root.getElementById(id) : root.querySelector("#" + id); };
  var say = function (t) { $("s").textContent = t; };
  root.querySelector(".x").onclick = function () { host.style.display = "none"; };
  window.__jarvisFill = { show: function () { host.style.display = ""; } };

  function openHelper(mode) {
    helper = window.open(ORIGIN + "/fill?o=" + encodeURIComponent(location.origin) + "&m=" + mode, "jarvisfill");
    if (!helper) say("Your browser blocked the Kairo tab. Allow pop-ups for this site, then tap again.");
    return helper;
  }
  var pending = null;
  window.addEventListener("message", async function (ev) {
    if (ev.origin !== ORIGIN || !ev.data || !ev.data.jarvis) return;
    var d = ev.data;
    if (d.type === "ready" && pending) { helper.postMessage(Object.assign({ jarvis: 1 }, pending), ORIGIN); pending = null; return; }
    if (d.type === "answers") {
      say("Filling…");
      lastAnswers = d;
      var rep = await core.fill(d.answers || []);
      var bad = rep.filter(function (r) { return !r.ok; }).map(function (r) { return r.id; });
      core.mark(d.review || [], "#00b7ff"); core.mark((d.unresolved || []).map(function (u) { return u.id; }).concat(bad), "#ffb347");
      var n = rep.length - bad.length;
      say("Filled " + n + " field" + (n === 1 ? "" : "s") + (d.job ? " for " + d.job.company + " – " + d.job.title : "") + "." +
        ((d.review || []).length ? "\nBlue outline: written for you – read it." : "") +
        ((d.unresolved || []).length + bad.length ? "\nOrange outline: " + ((d.unresolved || []).length + bad.length) + " left for you." : "") +
        "\nThen press the site's Submit button and tap Mark applied." + (d.note ? "\n" + d.note : ""));
    }
    if (d.type === "marked") say(d.ok ? "Marked as applied in Kairo – it moves to your Application Dashboard." : ("Could not mark: " + (d.error || "")));
    if (d.type === "error") say(d.error || "Something went wrong.");
  });
  $("fill").onclick = async function () {
    say("Reading the form…");
    var fields = core.scan();
    for (var i = 0; i < fields.length; i++) {
      if (fields[i].kind === "combobox" && !(fields[i].options || []).length) fields[i].options = await core.comboOptions(fields[i].id);
    }
    pending = { type: "resolve", url: location.href, title: document.title, fields: fields };
    if (openHelper("fill")) say("Confirm in the Kairo tab, then come back here.");
  };
  $("mark").onclick = function () {
    pending = { type: "mark", url: location.href, title: document.title, key: lastAnswers && lastAnswers.job ? lastAnswers.job.key : null };
    if (openHelper("mark")) say("Confirm in the Kairo tab.");
  };
})();
