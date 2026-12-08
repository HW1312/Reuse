// ==UserScript==
// @name         Lesemodus-Hinweis
// @description  Beispiel-Userscript: blendet oben rechts einen Hinweis ein.
// @version      1.0
// @author       Reuse
// @icon         file-text
// @match        *
// @run-at       document-end
// ==/UserScript==

(function () {
  const box = document.createElement("div");
  box.textContent = "Userscript aktiv";
  box.style.cssText = [
    "position:fixed", "top:12px", "right:12px", "z-index:2147483647",
    "background:#4c8dff", "color:#fff", "font:600 12px/1.4 Segoe UI, sans-serif",
    "padding:6px 10px", "border-radius:999px", "opacity:0.92",
    "pointer-events:none"
  ].join(";");
  document.body.appendChild(box);
  setTimeout(() => box.remove(), 2500);
})();
