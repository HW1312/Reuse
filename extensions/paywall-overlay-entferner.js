// ==UserScript==
// @name         Popup- und Paywall-Entferner
// @description  Räumt Newsletter-Popups und Paywall-Overlays weg, hebt Unschärfe und abgeschnittenen Text auf. Alt+Shift+Klick entfernt ein Element von Hand.
// @version      1.0
// @author       Reuse
// @icon         unlock
// @match        *
// @run-at       document-end
// ==/UserScript==

(function () {
  "use strict";

  var KEYWORDS = /paywall|abonnement|abonnieren|abo abschliessen|jetzt abonnieren|subscribe|subscription|newsletter|premium|plus-artikel|weiterlesen mit|registrieren um|anmelden um|melden sie sich an|create (a free )?account|sign up|kostenlos testen|probeabo|mitglied werden/i;

  /* Klassen/IDs, die Verlage für die Schranke verwenden. */
  var HINTS = [
    '[class*="paywall" i]', '[id*="paywall" i]',
    '[class*="piano" i]', '[id*="piano" i]',
    '[class*="subscribe-wall" i]', '[class*="regwall" i]', '[id*="regwall" i]',
    '[class*="metering" i]', '[class*="premium-overlay" i]',
    '[class*="newsletter-modal" i]', '[class*="newsletter-popup" i]',
    '[class*="signup-modal" i]', '[class*="interstitial" i]'
  ].join(",");

  var LOCK_CLASSES = [
    "modal-open", "no-scroll", "noscroll", "scroll-lock", "is-locked",
    "overflow-hidden", "paywall-active", "has-modal", "popup-open", "fixed"
  ];

  var entfernt = 0;
  var erledigt = new WeakSet();

  function rect(el) {
    try { return el.getBoundingClientRect(); } catch (e) { return null; }
  }

  function drop(el) {
    if (!el || erledigt.has(el)) return;
    if (el === document.documentElement || el === document.body) return;
    if (/^(HTML|BODY|HEAD|SCRIPT|STYLE)$/.test(el.tagName)) return;
    erledigt.add(el);
    try { el.remove(); entfernt++; } catch (e) { /* egal */ }
  }

  function overlay(el) {
    var cs = getComputedStyle(el);
    if (cs.position !== "fixed" && cs.position !== "sticky") return false;
    if (cs.display === "none" || cs.visibility === "hidden") return false;
    if (parseFloat(cs.opacity) === 0) return false;
    var r = rect(el);
    return !!r && r.width > 220 && r.height > 120;
  }

  /* Leere Vollfläche vor dem Inhalt — die reine Abdunklung. */
  function backdrop(el) {
    var cs = getComputedStyle(el);
    if (cs.position !== "fixed") return false;
    var r = rect(el);
    if (!r || r.width < innerWidth * 0.85 || r.height < innerHeight * 0.85) return false;
    if ((el.innerText || "").trim().length > 60) return false;
    var bg = cs.backgroundColor || "";
    return (bg && bg !== "transparent" && !/rgba\(0,\s*0,\s*0,\s*0\)/.test(bg)) ||
           parseFloat(cs.opacity) < 1 ||
           (parseInt(cs.zIndex, 10) || 0) > 500;
  }

  function schranke(el) {
    if (!overlay(el)) return false;
    var text = (el.innerText || "").trim();
    if (text.length > 2500) return false;      // ganze Seiten nicht anfassen
    return KEYWORDS.test(text);
  }

  /* Unschärfe und Ausblendungen, mit denen der Artikeltext unlesbar
     gemacht wird, wieder zurücknehmen. */
  function entschleiern() {
    var liste = document.querySelectorAll(
      "article,main,section,div[class*='content' i],div[class*='article' i],div[class*='body' i],p");
    for (var i = 0; i < liste.length && i < 1500; i++) {
      var el = liste[i], cs = getComputedStyle(el);

      if (cs.filter && cs.filter !== "none" && /blur/.test(cs.filter)) {
        el.style.setProperty("filter", "none", "important");
        el.style.setProperty("-webkit-filter", "none", "important");
        entfernt++;
      }
      if (cs.webkitLineClamp && cs.webkitLineClamp !== "none") {
        el.style.setProperty("-webkit-line-clamp", "unset", "important");
        el.style.setProperty("max-height", "none", "important");
      }
      // Abgeschnittener Artikel: begrenzte Höhe plus verstecktes Überlaufen.
      if (cs.overflow === "hidden" && /^\d+(\.\d+)?px$/.test(cs.maxHeight)) {
        if (parseFloat(cs.maxHeight) < el.scrollHeight - 40) {
          el.style.setProperty("max-height", "none", "important");
          el.style.setProperty("overflow", "visible", "important");
          entfernt++;
        }
      }
      if (cs.userSelect === "none") el.style.setProperty("user-select", "text", "important");
    }
  }

  function scrollFrei() {
    var ziele = [document.documentElement, document.body];
    for (var i = 0; i < ziele.length; i++) {
      var el = ziele[i];
      if (!el) continue;
      var cs = getComputedStyle(el);
      if (cs.overflow === "hidden" || cs.overflowY === "hidden") {
        el.style.setProperty("overflow", "visible", "important");
        el.style.setProperty("overflow-y", "auto", "important");
      }
      if (cs.position === "fixed") {
        var top = parseInt(el.style.top || "0", 10) || 0;
        el.style.setProperty("position", "static", "important");
        if (top < 0) scrollTo(0, -top);
      }
      el.style.removeProperty("height");
      for (var k = 0; k < LOCK_CLASSES.length; k++) el.classList.remove(LOCK_CLASSES[k]);
    }
  }

  function durchlauf() {
    if (!document.body) return;
    var vorher = entfernt, i, liste;

    liste = document.querySelectorAll(HINTS);
    for (i = 0; i < liste.length && i < 300; i++) {
      if (overlay(liste[i]) || schranke(liste[i])) drop(liste[i]);
    }

    liste = document.querySelectorAll("body > *, body > * > *, dialog[open]");
    for (i = 0; i < liste.length; i++) {
      if (schranke(liste[i])) drop(liste[i]);
    }

    // Abdunklungen erst räumen, wenn wirklich etwas gefallen ist.
    if (entfernt > vorher) {
      liste = document.querySelectorAll("body > *");
      for (i = 0; i < liste.length; i++) {
        if (!erledigt.has(liste[i]) && backdrop(liste[i])) drop(liste[i]);
      }
    }

    entschleiern();
    scrollFrei();

    if (entfernt > vorher) melden(entfernt - vorher);
  }

  function melden(n) {
    if (!document.body) return;
    var box = document.createElement("div");
    box.textContent = n + " Sperre" + (n === 1 ? "" : "n") + " entfernt";
    box.style.cssText = [
      "position:fixed", "left:14px", "top:14px", "z-index:2147483647",
      "background:rgba(18,20,26,.93)", "color:#e8ecf4",
      "font:600 12px/1.4 Segoe UI,system-ui,sans-serif",
      "padding:7px 11px", "border-radius:9px",
      "border:1px solid rgba(255,255,255,.14)", "pointer-events:none"
    ].join(";");
    document.body.appendChild(box);
    setTimeout(function () { box.remove(); }, 2200);
  }

  /* Vier Durchläufe statt Dauerbeobachtung: Schranken erscheinen meist in
     den ersten Sekunden. Danach soll ein selbst geöffneter Dialog stehen
     bleiben — dafür gibt es den Zapper unten. */
  [0, 1500, 4000, 8000].forEach(function (ms) { setTimeout(durchlauf, ms); });

  /* Handbetrieb: Alt+Shift zeigt das Element unter dem Zeiger, Klick löscht es. */
  var zapper = false, letztes = null, alterUmriss = "";

  function zapperAus() {
    if (letztes) { letztes.style.outline = alterUmriss; letztes = null; }
    zapper = false;
    document.body && (document.body.style.cursor = "");
  }

  addEventListener("mousemove", function (e) {
    if (!(e.altKey && e.shiftKey)) { if (zapper) zapperAus(); return; }
    zapper = true;
    document.body.style.cursor = "crosshair";
    var el = e.target;
    if (el === letztes || !el || el === document.body) return;
    if (letztes) letztes.style.outline = alterUmriss;
    letztes = el;
    alterUmriss = el.style.outline;
    el.style.outline = "2px solid #ff5c6c";
  }, true);

  addEventListener("click", function (e) {
    if (!(e.altKey && e.shiftKey)) return;
    e.preventDefault();
    e.stopPropagation();
    var el = e.target;
    if (letztes === el) letztes = null;
    drop(el);
    scrollFrei();
    zapperAus();
  }, true);

  addEventListener("keyup", function (e) {
    if (zapper && (!e.altKey || !e.shiftKey)) zapperAus();
  }, true);
})();
