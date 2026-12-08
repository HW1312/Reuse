// ==UserScript==
// @name         Reading mode notice
// @description  Sample userscript: shows a notice in the top right corner.
// @version      1.0
// @author       Reuse
// @icon         file-text
// @match        *
// @run-at       document-end
// ==/UserScript==

(function () {
  const box = document.createElement("div");
  box.textContent = "Userscript active";
  box.style.cssText = [
    "position:fixed", "top:12px", "right:12px", "z-index:2147483647",
    "background:#4c8dff", "color:#fff", "font:600 12px/1.4 Segoe UI, sans-serif",
    "padding:6px 10px", "border-radius:999px", "opacity:0.92",
    "pointer-events:none"
  ].join(";");
  document.body.appendChild(box);
  setTimeout(() => box.remove(), 2500);
})();
