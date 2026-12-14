/* Jarvis Fill core - one in-page engine shared by the cloud bot (Playwright), the phone bookmark and the Chrome extension.
   scan()  -> the form's questions (label, type, options, required) with a stable id written on each element (data-jfid)
   fill()  -> sets answers the way a person would (React/Vue-safe events), picks dropdown options, attaches the resume.
   It never clicks Submit and never touches CAPTCHA widgets. Plain ES2017, no dependencies. */
var JarvisFillCore = (function () {
  "use strict";
  var SKIP_NAME = /g-recaptcha|h-captcha|cf-turnstile|captcha/i;
  // labels keep their "*" required markers (the server strips them); option text comparisons ignore them
  var norm = function (s) { return String(s || "").replace(/\s+/g, " ").trim(); };
  var bare = function (s) { return norm(String(s || "").replace(/[\u2731\u273d*]/g, " ")); };
  var low = function (s) { return bare(s).toLowerCase(); };
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var visible = function (el) {
    if (!el || !el.getClientRects().length) return false;
    var st = getComputedStyle(el); return st.visibility !== "hidden" && st.display !== "none";
  };
  function text(el) { return el ? norm(el.innerText || el.textContent || "") : ""; }
  function byId(id) { try { return document.getElementById(id); } catch (e) { return null; } }

  function labelOf(el) {
    var t = "";
    if (el.id) { var l = document.querySelector('label[for="' + (window.CSS && CSS.escape ? CSS.escape(el.id) : el.id) + '"]'); if (l) t = text(l); }
    if (!t && el.getAttribute("aria-labelledby")) t = el.getAttribute("aria-labelledby").split(/\s+/).map(byId).filter(Boolean).map(text).join(" ");
    if (!t && el.getAttribute("aria-label")) t = norm(el.getAttribute("aria-label"));
    if (!t) { var p = el.closest("label"); if (p) t = text(p); }
    if (!t) {
      var c = el.parentElement;
      for (var i = 0; i < 5 && c && !t; i++, c = c.parentElement) {
        var cand = c.querySelector("label, legend, .application-label, [class*='label'], [class*='question']");
        if (cand && !cand.contains(el) && text(cand)) t = text(cand);
      }
    }
    if (!t && el.placeholder) t = norm(el.placeholder);
    return t.slice(0, 400);
  }
  function groupLabel(inputs) {
    // the question text of a radio/checkbox group: the nearest container holding every option, minus the option labels
    var a = inputs[0], c = a.parentElement, opts = inputs.map(optLabel);
    while (c && !inputs.every(function (x) { return c.contains(x); })) c = c.parentElement;
    for (var i = 0; i < 4 && c; i++, c = c.parentElement) {
      var lg = c.querySelector("legend, .application-label, [class*='question'], [class*='label']:not(label)");
      if (lg && text(lg) && opts.indexOf(text(lg)) < 0) return text(lg).slice(0, 400);
      var t = text(c); opts.forEach(function (o) { t = t.split(o).join(" "); }); t = norm(t);
      if (t.length > 2) return t.slice(0, 400);
    }
    return "";
  }
  function optLabel(inp) {
    var t = "";
    if (inp.id) { var l = document.querySelector('label[for="' + (window.CSS && CSS.escape ? CSS.escape(inp.id) : inp.id) + '"]'); if (l) t = text(l); }
    if (!t) { var p = inp.closest("label"); if (p) t = text(p); }
    if (!t && inp.parentElement) t = text(inp.parentElement);
    return t || inp.value || "";
  }
  function isRequired(el, label) {
    if (el.required || el.getAttribute("aria-required") === "true") return true;
    return /[*\u2731\u273d]/.test(String(label || "").slice(-4)) || /[*\u2731]/.test(String(label || "").split("\n")[0].slice(-3));
  }
  function isCombo(el) {
    return el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete") === "list" ||
      /select__input|react-select|autocomplete|location-input/i.test(el.className + " " + (el.id || "") + " " + (el.getAttribute("data-qa") || ""));
  }

  var seq = 0;
  function tag(el) { if (!el.dataset.jfid) el.dataset.jfid = "f" + (++seq); return el.dataset.jfid; }

  function scan() {
    var out = [], seenGroups = {};
    var els = Array.prototype.slice.call(document.querySelectorAll("input, textarea, select"));
    els.forEach(function (el) {
      var type = (el.type || el.tagName).toLowerCase(), name = el.name || "";
      if (type === "hidden" || type === "submit" || type === "button" || type === "image" || type === "reset") return;
      if (SKIP_NAME.test(name) || SKIP_NAME.test(el.id || "") || el.closest(".g-recaptcha, .h-captcha, .cf-turnstile")) return;
      if (/iti__search|search-input/i.test(el.id || el.className || "")) return;          // phone-country widget search box
      if (type !== "file" && !visible(el)) return;
      if (type !== "file" && (el.getAttribute("aria-hidden") === "true" || (el.tabIndex === -1 && parseFloat(getComputedStyle(el).opacity) < 0.1))) return;   // react-select's hidden "required" twin
      if (type === "radio" || type === "checkbox") {
        var gkey = name || ("_" + tag(el));
        if (seenGroups[gkey]) return; seenGroups[gkey] = 1;
        var group = name ? els.filter(function (x) { return x.name === name && (x.type || "").toLowerCase() === type; }) : [el];
        group.forEach(tag);
        var single = type === "checkbox" && group.length === 1;
        var lbl = single ? (labelOf(el) || optLabel(el)) : groupLabel(group);
        out.push({ id: el.dataset.jfid, kind: single ? "checkbox" : (type === "radio" ? "radio" : "checkboxes"), label: lbl,
          options: single ? [] : group.map(optLabel), required: group.some(function (x) { return isRequired(x, lbl); }) || isRequired(el, lbl),
          value: single ? el.checked : group.filter(function (x) { return x.checked; }).map(optLabel) });
        return;
      }
      var label = labelOf(el);
      var f = { id: tag(el), label: label, required: isRequired(el, label), value: el.value || "" };
      if (type === "file") {
        f.kind = "file"; f.accept = el.accept || ""; f.value = el.files && el.files.length ? el.files[0].name : "";
        if (/^(attach|upload|dropbox|choose file|browse|drop)/i.test(label) || label.length < 3) {   // the button text, not the question
          var c2 = el.parentElement;
          for (var k = 0; k < 6 && c2; k++, c2 = c2.parentElement) {
            var h = c2.querySelector(".label, [class*='label']:not(button):not(label), legend, h3, h4, [id$='-label']");
            if (h && text(h) && !/^(attach|upload|dropbox)/i.test(text(h))) { f.label = text(h).slice(0, 400); break; }
          }
          f.required = f.required || /[*\u2731]\s*$/.test(f.label);
        }
        // a file already shown as attached (e.g. by the site's own widget) counts as filled
        var box = el.closest("[class*='upload'], [class*='file']");
        if (!f.value && box && /\.(pdf|docx?|rtf|txt)\b/i.test(text(box))) f.value = "attached";
      }
      else if (el.tagName === "SELECT") { f.kind = "select"; f.options = Array.prototype.map.call(el.options, function (o) { return bare(o.text); }).filter(function (o) { return o && !/^(select|choose|--)/i.test(o); }); f.multiple = el.multiple; }
      else if (el.tagName === "TEXTAREA") { f.kind = "textarea"; f.maxlength = el.maxLength > 0 ? el.maxLength : null; }
      else if (isCombo(el)) { f.kind = "combobox"; f.options = []; var shown = el.closest("[class*='control']") || el.closest("[class*='container']"); f.value = el.value || (shown ? text(shown) : ""); }
      else if (type === "password") { f.kind = "password"; f.value = ""; }
      else { f.kind = type === "email" || type === "tel" || type === "url" || type === "number" || type === "date" ? type : "text"; f.maxlength = el.maxLength > 0 ? el.maxLength : null; }
      out.push(f);
    });
    return out;
  }

  function openCombo(el) {
    // react-select & co. only open on a full pointer sequence with coordinates (plain mousedown/keydown is ignored)
    var ctl = el.closest("[class*='control']") || el;
    click(ctl, el);
  }
  async function comboOptions(id) {
    // opens a dropdown, reads its options, closes it (used for questions whose options are not in the HTML)
    var el = document.querySelector('[data-jfid="' + id + '"]'); if (!el) return [];
    openCombo(el); await sleep(500);
    var opts = listOptions(el).map(text).filter(Boolean).slice(0, 120);
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true })); el.blur();
    await sleep(150);
    return opts;
  }
  var OPT_SEL = "[role='option'], [class*='select__option'], [id*='-option-'], li[role='menuitem'], .dropdown-location";
  function listOptions(el) {
    var scopes = [];
    if (el) {
      var ctrl = el.getAttribute("aria-controls") || el.getAttribute("aria-owns");
      if (ctrl && byId(ctrl)) scopes.push(byId(ctrl));
      var box = el.closest("[class*='select__container'], [class*='select-shell'], [class*='container']");
      if (box) scopes.push(box);
    }
    for (var i = 0; i < scopes.length; i++) {
      var found = Array.prototype.slice.call(scopes[i].querySelectorAll(OPT_SEL)).filter(visible);
      if (found.length) return found;
    }
    return Array.prototype.slice.call(document.querySelectorAll(OPT_SEL)).filter(function (o) { return visible(o) && !/iti__/.test(o.className); });
  }

  // ------------------------------------------------------------------ setting values like a person would
  function setNative(el, v) {
    var proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    var d = Object.getOwnPropertyDescriptor(proto, "value");
    if (d && d.set) d.set.call(el, v); else el.value = v;
  }
  function fire(el, names) { names.forEach(function (n) { el.dispatchEvent(new Event(n, { bubbles: true })); }); }
  function score(a, b) {
    a = low(a); b = low(b); if (!a || !b) return 0; if (a === b) return 1;
    if (b.indexOf(a) === 0 || a.indexOf(b) === 0) return 0.9;
    if (b.indexOf(a) >= 0 || a.indexOf(b) >= 0) return 0.8;
    var ta = a.split(/\W+/).filter(Boolean), tb = b.split(/\W+/).filter(Boolean), hit = ta.filter(function (t) { return tb.indexOf(t) >= 0; }).length;
    return hit / Math.max(ta.length, tb.length, 1) * 0.75;
  }
  function best(list, want, getText) {
    var top = null, s = 0;
    list.forEach(function (x) { var v = score(want, getText(x)); if (v > s) { s = v; top = x; } });
    return s >= 0.5 ? top : null;
  }
  function click(el, focusEl) {
    var r = el.getBoundingClientRect(), o = { bubbles: true, cancelable: true, composed: true, view: window, button: 0, buttons: 1,
      clientX: r.left + Math.min(8, r.width / 2), clientY: r.top + Math.min(8, r.height / 2), pointerType: "mouse", isPrimary: true };
    var P = window.PointerEvent || MouseEvent;
    el.dispatchEvent(new P("pointerdown", o)); el.dispatchEvent(new MouseEvent("mousedown", o));
    if (focusEl) focusEl.focus();
    o.buttons = 0; el.dispatchEvent(new P("pointerup", o)); el.dispatchEvent(new MouseEvent("mouseup", o)); el.dispatchEvent(new MouseEvent("click", o));
  }
  async function fillOne(a) {
    var els = Array.prototype.slice.call(document.querySelectorAll('[data-jfid="' + a.id + '"]'));
    var el = els[0];
    if (!el) return { id: a.id, ok: false, why: "field not found" };
    var type = (el.type || "").toLowerCase();
    if (el.name && (type === "radio" || type === "checkbox")) {
      els = Array.prototype.slice.call(document.querySelectorAll('input[name="' + el.name.replace(/"/g, '\\"') + '"]'));
    }
    try {
      if (a.file) {
        var bin = atob(a.file.b64), u8 = new Uint8Array(bin.length);
        for (var i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
        var dt = new DataTransfer(); dt.items.add(new File([u8], a.file.name, { type: a.file.mime || "application/octet-stream" }));
        el.files = dt.files; fire(el, ["input", "change"]);
        return { id: a.id, ok: el.files.length > 0 };
      }
      if (type === "radio") {
        var r = best(els, a.option || a.value, optLabel); if (!r) return { id: a.id, ok: false, why: "option not found: " + (a.option || a.value) };
        if (!r.checked) { (r.closest("label") || r).click(); if (!r.checked) { r.checked = true; fire(r, ["input", "change"]); } }
        return { id: a.id, ok: r.checked };
      }
      if (type === "checkbox") {
        if (els.length === 1 || (a.check != null && !a.options)) {
          var want = a.check != null ? !!a.check : !!a.value;
          if (el.checked !== want) { el.click(); if (el.checked !== want) { el.checked = want; fire(el, ["input", "change"]); } }
          return { id: a.id, ok: el.checked === want };
        }
        var wants = a.options || [a.option || a.value], ok = true;
        wants.forEach(function (w) {
          var c = best(els, w, optLabel); if (!c) { ok = false; return; }
          if (!c.checked) { c.click(); if (!c.checked) { c.checked = true; fire(c, ["input", "change"]); } }
        });
        return { id: a.id, ok: ok };
      }
      if (el.tagName === "SELECT") {
        var o = best(Array.prototype.slice.call(el.options), a.option || a.value, function (x) { return x.text; });
        if (!o) return { id: a.id, ok: false, why: "option not found: " + (a.option || a.value) };
        setNative(el, o.value); fire(el, ["input", "change"]); return { id: a.id, ok: true };
      }
      if (isCombo(el)) return await fillCombo(el, a);
      el.focus(); setNative(el, String(a.value == null ? "" : a.value)); fire(el, ["input", "change"]); el.blur(); fire(el, ["blur"]);
      return { id: a.id, ok: el.value === String(a.value == null ? "" : a.value) || el.value.length > 0 };
    } catch (e) { return { id: a.id, ok: false, why: String(e && e.message || e) }; }
  }
  async function fillCombo(el, a) {
    var want = String(a.option || a.value || "");
    openCombo(el);
    // type a short prefix so async lists (city, school) search, then pick the closest option
    var typed = String(a.search || want); if (typed.length > 30) typed = typed.slice(0, 30);
    setNative(el, typed); fire(el, ["input"]);
    // sites that search on key events (Lever's city box) need a real-looking keystroke after the text is in
    var last = typed.slice(-1);
    ["keydown", "keypress", "keyup"].forEach(function (n) { el.dispatchEvent(new KeyboardEvent(n, { key: last, bubbles: true })); });
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", code: "ArrowDown", keyCode: 40, bubbles: true }));
    var pick = null;
    for (var t = 0; t < 20 && !pick; t++) { await sleep(250); pick = best(listOptions(el), want, text); }
    if (!pick && typed.length > 8) {             // retry with the first word only (e.g. "University" lists are long)
      setNative(el, typed.split(/[ ,]/)[0]); fire(el, ["input"]);
      for (var t2 = 0; t2 < 8 && !pick; t2++) { await sleep(250); pick = best(listOptions(el), want, text); }
    }
    if (!pick) { el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", keyCode: 27, bubbles: true })); return { id: a.id, ok: false, why: "no dropdown option matched: " + want }; }
    click(pick); await sleep(200);
    return { id: a.id, ok: true, chose: text(pick) };
  }
  async function fill(answers) {
    var out = [];
    for (var i = 0; i < answers.length; i++) { out.push(await fillOne(answers[i])); await sleep(60); }
    return out;
  }
  function mark(ids, color) {
    ids.forEach(function (id) {
      var el = document.querySelector('[data-jfid="' + id + '"]'); if (!el) return;
      var box = el.type === "radio" || el.type === "checkbox" ? (el.closest("fieldset, li, div") || el) : el;
      box.style.outline = "2px solid " + (color || "#ffb347"); box.style.outlineOffset = "2px";
    });
  }
  function pageSignals() {
    var body = low(document.body ? document.body.innerText : "").slice(0, 20000);
    var challenge = Array.prototype.slice.call(document.querySelectorAll("iframe")).some(function (f) {
      return /recaptcha\/(api2|enterprise)\/bframe|hcaptcha\.com.*(challenge|frame=challenge)|challenges\.cloudflare/i.test(f.src || "") && visible(f) && f.getBoundingClientRect().height > 100;
    });
    return { url: location.href, title: document.title, challenge: challenge,
      password: !!document.querySelector("input[type=password]"),
      success: /thank(s| you) for (applying|your application|your interest)|application (has been |was )?(submitted|received)|we('ve| have) received your application|successfully submitted/.test(body),
      closed: /no longer (accepting|available)|job (is )?(closed|not found)|position has been filled|page (you are looking for )?(was )?not found/.test(body.slice(0, 3000)),
      errors: Array.prototype.slice.call(document.querySelectorAll("[class*='error'], [role='alert'], .field-error")).filter(visible).map(text).filter(function (t) { return t && t.length < 300; }).slice(0, 12) };
  }
  // Kairo: "enter the security code we emailed you" (Greenhouse and others)
  function codeInputs() {
    return Array.prototype.slice.call(document.querySelectorAll("input")).filter(function (el) {
      if (!visible(el) || /hidden|checkbox|radio|file|submit|email|password/.test(el.type)) return false;
      var hint = low([el.getAttribute("aria-label"), el.placeholder, el.name, el.id, el.autocomplete, labelOf(el)].join(" "));
      return /security.?code|verification.?code|one.?time|otp|enter.{0,10}code|access.?code/.test(hint) || el.autocomplete === "one-time-code" ||
        (el.maxLength === 1 && /code/.test(low(document.body.innerText).slice(0, 4000)));
    });
  }
  function setNative(el, v) {
    var d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value");
    if (d && d.set) d.set.call(el, v); else el.value = v;
    fire(el, ["input", "change", "keyup"]);
  }
  function enterCode(code) {
    var ins = codeInputs(); if (!ins.length) return false;
    if (ins.length > 1 && ins.every(function (x) { return x.maxLength === 1; })) {
      String(code).split("").forEach(function (ch, i) { if (ins[i]) { ins[i].focus(); setNative(ins[i], ch); } });
    } else { ins[0].focus(); setNative(ins[0], String(code)); }
    return true;
  }
  var _sig = pageSignals;
  pageSignals = function () {
    var s = _sig();
    s.code_needed = !s.success && codeInputs().length > 0 && /code/.test(low(document.body ? document.body.innerText : "").slice(0, 6000));
    return s;
  };
  function findSubmit() {
    var bs = Array.prototype.slice.call(document.querySelectorAll("button, input[type=submit]")).filter(visible);
    var t = function (b) { return low(b.innerText || b.value || b.getAttribute("aria-label") || ""); };
    return bs.filter(function (b) { return /submit application|^submit\b|send application/.test(t(b)); }).pop() ||
           bs.filter(function (b) { return b.type === "submit"; }).pop() || null;
  }
  function clickSubmit() { var b = findSubmit(); if (!b) return false; b.scrollIntoView({ block: "center" }); b.click(); return true; }
  return { scan: scan, fill: fill, comboOptions: comboOptions, mark: mark, signals: function () { return pageSignals(); },
           enterCode: enterCode, findSubmit: function () { return !!findSubmit(); }, clickSubmit: clickSubmit, version: "2" };
})();
