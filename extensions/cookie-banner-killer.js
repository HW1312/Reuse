// ==UserScript==
// @name         Cookie-Banner-Killer
// @description  Removes consent overlays and releases the scroll lock. Clicks nothing, only clears things away.
// @version      1.0
// @author       Reuse
// @icon         cookie
// @match        *
// @run-at       document-start
// ==/UserScript==

(function () {
  "use strict";

  /* Container der verbreiteten Consent-Tools. Treffer hier sind eindeutig
     genug, um sie ohne weitere Prüfung zu entfernen. */
  var KNOWN = [
    "#onetrust-consent-sdk", "#onetrust-banner-sdk", ".onetrust-pc-dark-filter",
    "#CybotCookiebotDialog", "#CybotCookiebotDialogBodyUnderlay",
    "#didomi-host", "#didomi-popup", "#qc-cmp2-container", "#qc-cmp2-ui",
    "#usercentrics-root", "#uc-center-container", "#uc-banner-modal",
    "#BorlabsCookieBox", ".BorlabsCookie", "#cookiescript_injected",
    "#cookie-law-info-bar", "#cookie-law-info-again",
    "#cmpbox", "#cmpbox2", ".cmpboxBG",
    '[id^="sp_message_container"]', '[id^="sp_veil"]',
    "#truste-consent-track", "#consent_blackbar",
    ".cc-window", ".cc-banner", ".cc-overlay",
    ".osano-cm-window", ".osano-cm-dialog",
    "#hs-eu-cookie-confirmation", "#klaro", ".klaro .cookie-modal",
    "#cookiefirst-root", "#axeptio_overlay", "#axeptio_main_button",
    ".termsfeed-com---nb", "#tarteaucitronRoot", "#ppms_cm_consent_wrapper",
    "#gdpr-consent-tool-wrapper", "#cookieConsentContainer",
    '[aria-label="Cookie banner"]', '[data-testid="cookie-policy-manage-dialog"]',
    'iframe[title*="consent" i]', 'iframe[title*="Einwilligung" i]'
  ].join(",");

  /* Kandidaten mit sprechendem id/class-Namen. Werden nur entfernt, wenn sie
     tatsächlich als Overlay im Weg liegen. */
  var HINTS = [
    '[id*="cookie" i]', '[class*="cookie" i]',
    '[id*="consent" i]', '[class*="consent" i]',
    '[id*="gdpr" i]', '[class*="gdpr" i]',
    '[id*="cmp" i]', '[class*="cmpbox" i]'
  ].join(",");

  var KEYWORDS = /cookie|consent|einwillig|zustimm|datenschutz|privatsph|privacy|dsgvo|gdpr|berechtigtes interesse|tracking/i;

  /* Klassen, mit denen Seiten das Scrollen während des Banners sperren. */
  var LOCK_CLASSES = [
    "modal-open", "no-scroll", "noscroll", "scroll-lock", "is-locked",
    "overflow-hidden", "cmp-open", "didomi-popup-open", "sp-message-open",
    "cookie-consent-open", "js-no-scroll", "uc-block-scroll"
  ];

  var removed = 0;
  var seen = new WeakSet();

  /* 1. Sofort per CSS ausblenden, damit im Seitenaufbau nichts aufblitzt.
        Entfernt wird später, sobald das DOM steht. */
  var style = document.createElement("style");
  style.id = "__reuse_cookiekill";
  style.textContent = KNOWN + "{display:none!important}";
  (document.head || document.documentElement).appendChild(style);

  function box(el) {
    try { return el.getBoundingClientRect(); } catch (e) { return null; }
  }

  function isOverlay(el) {
    if (!el || seen.has(el)) return false;
    var cs = getComputedStyle(el);
    if (cs.position !== "fixed" && cs.position !== "sticky") return false;
    if (cs.display === "none" || cs.visibility === "hidden") return false;
    var r = box(el);
    return !!r && r.width > 200 && r.height > 40;
  }

  function looksLikeBanner(el) {
    if (!isOverlay(el)) return false;
    var text = (el.innerText || "").trim();
    if (text.length < 20 || text.length > 3000) return false;
    if (!KEYWORDS.test(text)) return false;
    // Ohne Knopf ist es kein Consent-Dialog, sondern nur Text.
    return !!el.querySelector("button,a,[role=button],input[type=button],input[type=submit]");
  }

  /* Halbtransparente Vollfläche hinter dem Banner. Wird nur angefasst,
     wenn vorher wirklich ein Banner gefallen ist. */
  function isBackdrop(el) {
    if (!el || seen.has(el)) return false;
    var cs = getComputedStyle(el);
    if (cs.position !== "fixed") return false;
    var r = box(el);
    if (!r || r.width < innerWidth * 0.9 || r.height < innerHeight * 0.9) return false;
    if ((el.innerText || "").trim().length > 40) return false;
    var bg = cs.backgroundColor || "";
    var sichtbar = bg && bg !== "transparent" && !/rgba\(0,\s*0,\s*0,\s*0\)/.test(bg);
    return sichtbar || parseFloat(cs.opacity) < 1;
  }

  function drop(el) {
    if (!el || seen.has(el)) return;
    if (el === document.documentElement || el === document.body) return;
    if (/^(HTML|BODY|HEAD|SCRIPT|STYLE)$/.test(el.tagName)) return;
    seen.add(el);
    try { el.remove(); removed++; } catch (e) { /* egal */ }
  }

  function gesperrt() {
    var root = document.documentElement, body = document.body;
    if (!body) return false;
    for (var i = 0; i < LOCK_CLASSES.length; i++) {
      if (root.classList.contains(LOCK_CLASSES[i])) return true;
      if (body.classList.contains(LOCK_CLASSES[i])) return true;
    }
    return getComputedStyle(body).overflow === "hidden" ||
           getComputedStyle(body).position === "fixed";
  }

  function unlockScroll() {
    var ziele = [document.documentElement, document.body];
    for (var i = 0; i < ziele.length; i++) {
      var el = ziele[i];
      if (!el) continue;
      var cs = getComputedStyle(el);
      if (cs.overflow === "hidden" || cs.overflowY === "hidden") {
        el.style.setProperty("overflow", "visible", "important");
        el.style.setProperty("overflow-y", "auto", "important");
      }
      // Manche Seiten frieren die Position ein und merken sich den Offset in top.
      if (cs.position === "fixed") {
        var top = parseInt(el.style.top || "0", 10) || 0;
        el.style.setProperty("position", "static", "important");
        if (top < 0) scrollTo(0, -top);
      }
      el.style.removeProperty("padding-right");
      for (var k = 0; k < LOCK_CLASSES.length; k++) el.classList.remove(LOCK_CLASSES[k]);
    }
  }

  function sweep() {
    if (!document.body) return;
    var vorher = removed;

    var i, liste = document.querySelectorAll(KNOWN);
    for (i = 0; i < liste.length; i++) drop(liste[i]);

    liste = document.querySelectorAll(HINTS);
    for (i = 0; i < liste.length && i < 400; i++) {
      if (isOverlay(liste[i])) drop(liste[i]);
    }

    // Freie Suche in den oberen Ebenen: dort hängen Banner fast immer.
    liste = document.querySelectorAll("body > *, body > * > *, dialog[open]");
    for (i = 0; i < liste.length; i++) {
      if (looksLikeBanner(liste[i])) drop(liste[i]);
    }

    if (removed > vorher) {
      liste = document.querySelectorAll("body > *");
      for (i = 0; i < liste.length; i++) {
        if (isBackdrop(liste[i])) drop(liste[i]);
      }
      unlockScroll();
    } else if (gesperrt()) {
      unlockScroll();
    }
  }

  function start() {
    sweep();

    /* Viele CMPs laden nach. 20 Sekunden mitschauen reicht erfahrungsgemäss,
       danach abschalten, damit die Seite nicht dauerhaft beobachtet wird. */
    var geplant = false;
    var beobachter = new MutationObserver(function () {
      if (geplant) return;
      geplant = true;
      setTimeout(function () { geplant = false; sweep(); }, 250);
    });
    beobachter.observe(document.documentElement, { childList: true, subtree: true });

    [600, 1500, 3000, 6000, 10000].forEach(function (ms) { setTimeout(sweep, ms); });
    setTimeout(function () { beobachter.disconnect(); }, 20000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start, { once: true });
  } else {
    start();
  }
})();
