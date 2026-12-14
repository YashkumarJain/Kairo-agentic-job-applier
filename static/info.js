/* Kairo (i) info icons (2026-11-20): page intros, column notes and finished/idle status lines live
   behind a small (i) instead of on the page. Hover or focus shows it; click / tap pins it; Esc or a
   click elsewhere closes it. The popover is position:fixed so scrolling columns never clip it.
   Live progress, errors, retry buttons and confirm dialogs are NOT folded - they stay visible. */
(function () {
  "use strict";
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  // HTML for an (i) icon; `html` is trusted markup written in this codebase (column notes, page intros).
  window.kInfo = (html, label) => html
    ? `<span class="kinfo"><button type="button" class="kinfo-btn" aria-label="${esc(label || "What is this?")}" aria-expanded="false">i</button>` +
      `<span class="kinfo-pop" role="tooltip">${html}</span></span>`
    : "";

  // Move a finished / idle status line into the page's (i): hides `el`, copies its text into #kstat-<page>.
  // Call kShow(el) to bring it back (running, error). Text only - buttons inside `el` are dropped.
  window.kFold = (el, page) => {
    if (!el) return;
    const box = document.getElementById("kstat-" + page);
    const txt = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
    el.hidden = true;
    if (!box) return;
    let line = box.querySelector(`[data-src="${el.id}"]`);
    if (!txt) { if (line) line.remove(); box.hidden = !box.children.length; return; }
    if (!line) { line = document.createElement("span"); line.className = "kstat-line"; line.dataset.src = el.id; box.append(line); }
    line.textContent = txt;
    box.hidden = false;
  };
  window.kShow = (el) => {
    if (!el) return;
    el.hidden = false;
    const line = document.querySelector(`.kstat [data-src="${el.id}"]`);
    if (line) { const box = line.parentElement; line.remove(); box.hidden = !box.children.length; }
  };

  let pinned = null;
  function place(wrap) {
    const btn = wrap.querySelector(".kinfo-btn"), pop = wrap.querySelector(".kinfo-pop");
    if (!btn || !pop) return;
    const r = btn.getBoundingClientRect(), vw = window.innerWidth, vh = window.innerHeight;
    pop.style.maxWidth = Math.min(340, vw - 24) + "px";
    pop.classList.add("show");
    const pw = pop.offsetWidth, ph = pop.offsetHeight;
    let left = Math.min(Math.max(12, r.left + r.width / 2 - pw / 2), vw - pw - 12);
    let top = r.bottom + 8;
    if (top + ph > vh - 12) top = Math.max(12, r.top - ph - 8);
    pop.style.left = left + "px"; pop.style.top = top + "px";
  }
  function hide(wrap) {
    if (!wrap || wrap === pinned) return;
    const pop = wrap.querySelector(".kinfo-pop"); if (pop) pop.classList.remove("show");
  }
  function unpin() {
    if (!pinned) return;
    const w = pinned; pinned = null;
    w.querySelector(".kinfo-btn").setAttribute("aria-expanded", "false"); hide(w);
  }
  document.addEventListener("mouseover", (e) => { const w = e.target.closest && e.target.closest(".kinfo"); if (w) place(w); });
  document.addEventListener("mouseout", (e) => {
    const w = e.target.closest && e.target.closest(".kinfo");
    if (w && !(e.relatedTarget && w.contains(e.relatedTarget))) hide(w);
  });
  document.addEventListener("focusin", (e) => { const w = e.target.closest && e.target.closest(".kinfo"); if (w) place(w); });
  document.addEventListener("focusout", (e) => { const w = e.target.closest && e.target.closest(".kinfo"); if (w) hide(w); });
  document.addEventListener("click", (e) => {
    const btn = e.target.closest && e.target.closest(".kinfo-btn");
    if (btn) {
      e.preventDefault(); e.stopPropagation();
      const w = btn.parentElement;
      if (pinned === w) { unpin(); return; }
      unpin(); pinned = w; btn.setAttribute("aria-expanded", "true"); place(w);
      return;
    }
    if (pinned && !pinned.contains(e.target)) unpin();
  }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") unpin(); });
  const closeAll = () => { unpin(); document.querySelectorAll(".kinfo-pop.show").forEach((p) => p.classList.remove("show")); };
  window.addEventListener("scroll", closeAll, true);
  window.addEventListener("resize", closeAll);
})();
