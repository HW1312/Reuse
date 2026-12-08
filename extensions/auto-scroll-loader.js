// ==UserScript==
// @name         Auto-Scroll / Lazy-Loader
// @description  Scrollt die Seite selbsttätig bis ans Ende und klickt "Mehr laden", damit der Scraper alle Inhalte sieht. Start/Stopp mit Alt+S.
// @version      1.0
// @author       Reuse
// @icon         chevrons-down
// @match        *
// @run-at       document-idle
// ==/UserScript==

(function () {
  "use strict";

  var TICK = 350;              // ms zwischen zwei Schritten
  var IDLE_LIMIT = 10;         // Runden am Ende ohne Zuwachs -> fertig
  var MAX_MS = 5 * 60 * 1000;  // Notbremse
  var MEHR = /^(mehr laden|mehr anzeigen|weitere laden|weitere anzeigen|alle anzeigen|noch mehr|load more|show more|see more|view more|load all|weiterlesen|mehr)$/i;

  var timer = null, hud = null, hudTimer = null;
  var idle = 0, lastHeight = 0, startZeit = 0, schritte = 0;
  var geklickt = new WeakSet();

  /* Das Dokument scrollt in den meisten Fällen selbst. Wenn nicht, den
     grössten eigenen Scroll-Container suchen (Feeds in App-Layouts). */
  function ziel() {
    var doc = document.scrollingElement || document.documentElement;
    if (doc.scrollHeight > doc.clientHeight + 100) return doc;

    var best = null, bestFlaeche = 0;
    var liste = document.querySelectorAll("div,main,section,ul,ol");
    for (var i = 0; i < liste.length && i < 600; i++) {
      var el = liste[i];
      if (el.scrollHeight <= el.clientHeight + 100) continue;
      var cs = getComputedStyle(el);
      if (!/(auto|scroll)/.test(cs.overflowY)) continue;
      var r = el.getBoundingClientRect();
      var flaeche = r.width * r.height;
      if (flaeche > bestFlaeche) { bestFlaeche = flaeche; best = el; }
    }
    return best || doc;
  }

  function sichtbar(el) {
    var r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    var cs = getComputedStyle(el);
    return cs.visibility !== "hidden" && cs.display !== "none";
  }

  /* Einen Nachlade-Knopf pro Runde drücken — mehr auf einmal überfordert
     die meisten Seiten. */
  function mehrLaden() {
    var liste = document.querySelectorAll("button,a,[role=button],input[type=button]");
    for (var i = 0; i < liste.length; i++) {
      var el = liste[i];
      if (geklickt.has(el)) continue;
      var t = ((el.innerText || el.value || "") + "").trim();
      if (!t || t.length > 40 || !MEHR.test(t)) continue;
      if (!sichtbar(el)) continue;
      geklickt.add(el);
      try { el.click(); } catch (e) { /* egal */ }
      return true;
    }
    return false;
  }

  function hudZeigen(text, halten) {
    if (!document.body) return;
    if (!hud) {
      hud = document.createElement("div");
      hud.id = "__reuse_autoscroll";
      hud.style.cssText = [
        "position:fixed", "right:14px", "bottom:14px", "z-index:2147483647",
        "background:rgba(18,20,26,.93)", "color:#e8ecf4",
        "font:600 12px/1.5 Segoe UI,system-ui,sans-serif",
        "padding:8px 12px", "border-radius:10px",
        "border:1px solid rgba(255,255,255,.14)",
        "box-shadow:0 6px 20px rgba(0,0,0,.45)",
        "pointer-events:none", "white-space:pre", "letter-spacing:.2px"
      ].join(";");
      document.body.appendChild(hud);
    }
    hud.textContent = text;
    clearTimeout(hudTimer);
    if (halten) {
      hudTimer = setTimeout(function () {
        if (hud) { hud.remove(); hud = null; }
      }, halten);
    }
  }

  function schritt() {
    var el = ziel();
    var hoehe = el.scrollHeight;

    if (hoehe > lastHeight) { lastHeight = hoehe; idle = 0; }

    mehrLaden();

    var vorher = el.scrollTop;
    var weite = Math.max(200, Math.round((el.clientHeight || innerHeight) * 0.85));
    el.scrollTop = vorher + weite;
    schritte++;

    var amEnde = el.scrollTop + el.clientHeight >= el.scrollHeight - 4;
    if (amEnde && el.scrollTop <= vorher + 1) idle++;
    else if (amEnde) idle = 0;

    var prozent = hoehe > 0 ? Math.min(100, Math.round((el.scrollTop + el.clientHeight) / hoehe * 100)) : 0;
    hudZeigen("Auto-Scroll  " + prozent + "%   " + Math.round(hoehe / 1000) + "k px\nAlt+S oder Esc zum Stoppen");

    if (idle >= IDLE_LIMIT) return stop("Ende erreicht");
    if (Date.now() - startZeit > MAX_MS) return stop("Zeitlimit erreicht");
  }

  function start() {
    var el = ziel();
    idle = 0;
    schritte = 0;
    lastHeight = el.scrollHeight;
    startZeit = Date.now();
    timer = setInterval(schritt, TICK);
    hudZeigen("Auto-Scroll gestartet\nAlt+S oder Esc zum Stoppen");
  }

  function stop(grund) {
    clearInterval(timer);
    timer = null;
    var el = ziel();
    hudZeigen("Auto-Scroll: " + grund + "\n" + schritte + " Schritte, " +
              Math.round(el.scrollHeight / 1000) + "k px Seitenhöhe", 4000);
  }

  function toggle() {
    if (timer) stop("gestoppt"); else start();
  }

  addEventListener("keydown", function (e) {
    if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "s" || e.key === "S")) {
      e.preventDefault();
      e.stopPropagation();
      toggle();
    } else if (e.key === "Escape" && timer) {
      stop("abgebrochen");
    }
  }, true);

  // Wer von Hand nach oben scrollt, will die Automatik offensichtlich nicht mehr.
  addEventListener("wheel", function (e) {
    if (timer && e.deltaY < 0) stop("manuell gestoppt");
  }, { passive: true });
})();
