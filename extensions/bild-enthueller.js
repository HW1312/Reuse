// ==UserScript==
// @name         Bild-Enthüller
// @description  Löst Lazy-Loading auf: data-src, srcset, noscript-Fallbacks und Hintergrundbilder werden zu echten Bildquellen.
// @version      1.0
// @author       Reuse
// @icon         image
// @match        *
// @run-at       document-end
// ==/UserScript==

(function () {
  "use strict";

  /* Attribute, in denen Lazy-Loader die echte Bildadresse parken. */
  var SRC_ATTRS = [
    "data-src", "data-original", "data-original-src", "data-lazy-src", "data-lazy",
    "data-echo", "data-url", "data-image", "data-img", "data-hi-res-src",
    "data-full-src", "data-actualsrc", "data-defer-src", "data-flickity-lazyload",
    "data-cfsrc", "data-large", "data-zoom-src", "data-hires"
  ];
  var SET_ATTRS = [
    "data-srcset", "data-lazy-srcset", "data-original-set", "data-responsive-src"
  ];
  var BG_ATTRS = ["data-bg", "data-background", "data-background-image", "data-bg-src"];

  /* Platzhalter, die nicht als "echtes Bild" durchgehen sollen. */
  var MUELL = /^(data:image\/gif|data:image\/svg)|(blank|spacer|placeholder|lazy|loading|dummy|pixel|transparent|1x1)[\w-]*\.(gif|png|jpe?g|svg|webp)(\?|$)/i;

  var enthuellt = 0;
  var gemeldet = false;

  function brauchbar(url) {
    if (!url) return false;
    url = ("" + url).trim();
    if (url.length < 5) return false;
    if (/^(javascript|about):/i.test(url)) return false;
    if (MUELL.test(url)) return false;
    return true;
  }

  /* Aus einem srcset den Eintrag mit der höchsten Auflösung ziehen —
     genau den will man beim Scrapen. */
  function groesstesAusSet(set) {
    var best = null, bestWert = -1;
    ("" + set).split(",").forEach(function (teil) {
      var stueck = teil.trim().split(/\s+/);
      var url = stueck[0];
      if (!brauchbar(url)) return;
      var w = 1;
      if (stueck[1]) {
        var m = /^(\d+(?:\.\d+)?)(w|x)$/i.exec(stueck[1]);
        if (m) w = parseFloat(m[1]) * (m[2].toLowerCase() === "x" ? 1000 : 1);
      }
      if (w > bestWert) { bestWert = w; best = url; }
    });
    return best;
  }

  function setzeSrc(img, url) {
    if (!brauchbar(url)) return false;
    var absolut;
    try { absolut = new URL(url, location.href).href; } catch (e) { return false; }
    if (img.src === absolut) return false;
    img.src = absolut;
    enthuellt++;
    return true;
  }

  function bild(img) {
    var i, wert;

    // 1. Direkte Ersatzattribute
    for (i = 0; i < SRC_ATTRS.length; i++) {
      wert = img.getAttribute(SRC_ATTRS[i]);
      if (brauchbar(wert)) { setzeSrc(img, wert); break; }
    }

    // 2. srcset aus Datenattributen übernehmen
    for (i = 0; i < SET_ATTRS.length; i++) {
      wert = img.getAttribute(SET_ATTRS[i]);
      if (wert) {
        img.setAttribute("srcset", wert);
        setzeSrc(img, groesstesAusSet(wert));
        break;
      }
    }

    // 3. Aus einem vorhandenen srcset die grösste Variante als src setzen
    if (img.srcset && (!img.src || MUELL.test(img.src))) {
      setzeSrc(img, groesstesAusSet(img.srcset));
    }

    // 4. Bremsen lösen
    if (img.getAttribute("loading") === "lazy") img.setAttribute("loading", "eager");
    if (img.hasAttribute("decoding")) img.setAttribute("decoding", "sync");
    SRC_ATTRS.concat(SET_ATTRS).forEach(function (a) { img.removeAttribute(a); });
  }

  /* <picture><source data-srcset=...> braucht dieselbe Behandlung, sonst
     gewinnt die Quelle gegen das aufgelöste <img>. */
  function quelle(src) {
    for (var i = 0; i < SET_ATTRS.length; i++) {
      var wert = src.getAttribute(SET_ATTRS[i]);
      if (wert) {
        src.setAttribute("srcset", wert);
        src.removeAttribute(SET_ATTRS[i]);
        enthuellt++;
        return;
      }
    }
    var d = src.getAttribute("data-src");
    if (brauchbar(d)) { src.setAttribute("srcset", d); src.removeAttribute("data-src"); enthuellt++; }
  }

  function hintergrund(el) {
    for (var i = 0; i < BG_ATTRS.length; i++) {
      var wert = el.getAttribute(BG_ATTRS[i]);
      if (!brauchbar(wert)) continue;
      try {
        el.style.backgroundImage = 'url("' + new URL(wert, location.href).href + '")';
        el.removeAttribute(BG_ATTRS[i]);
        enthuellt++;
      } catch (e) { /* egal */ }
      return;
    }
  }

  /* Klassiker ohne JavaScript: das echte Bild steckt in <noscript>. */
  function ausNoscript(ns) {
    if (ns.dataset.reuseDone) return;
    ns.dataset.reuseDone = "1";
    var text = ns.textContent || "";
    if (!/<img/i.test(text)) return;
    try {
      var doc = new DOMParser().parseFromString(text, "text/html");
      var img = doc.querySelector("img");
      if (!img) return;
      var neu = document.createElement("img");
      for (var i = 0; i < img.attributes.length; i++) {
        neu.setAttribute(img.attributes[i].name, img.attributes[i].value);
      }
      neu.setAttribute("loading", "eager");
      var alt = ns.previousElementSibling;
      if (alt && alt.tagName === "IMG") alt.replaceWith(neu);
      else ns.parentNode.insertBefore(neu, ns);
      enthuellt++;
    } catch (e) { /* egal */ }
  }

  function durchlauf() {
    var i, liste;

    liste = document.querySelectorAll("img");
    for (i = 0; i < liste.length; i++) bild(liste[i]);

    liste = document.querySelectorAll("picture source, source[data-srcset]");
    for (i = 0; i < liste.length; i++) quelle(liste[i]);

    liste = document.querySelectorAll("[" + BG_ATTRS.join("],[") + "]");
    for (i = 0; i < liste.length; i++) hintergrund(liste[i]);

    liste = document.querySelectorAll("noscript");
    for (i = 0; i < liste.length && i < 300; i++) ausNoscript(liste[i]);

    if (enthuellt > 0 && !gemeldet) {
      gemeldet = true;
      hinweis(enthuellt + " Bilder enthüllt");
    }
  }

  function hinweis(text) {
    if (!document.body) return;
    var box = document.createElement("div");
    box.textContent = text;
    box.style.cssText = [
      "position:fixed", "left:14px", "bottom:14px", "z-index:2147483647",
      "background:rgba(18,20,26,.93)", "color:#e8ecf4",
      "font:600 12px/1.4 Segoe UI,system-ui,sans-serif",
      "padding:7px 11px", "border-radius:9px",
      "border:1px solid rgba(255,255,255,.14)", "pointer-events:none"
    ].join(";");
    document.body.appendChild(box);
    setTimeout(function () { box.remove(); }, 2200);
  }

  /* Lazy-Klassen halten Bilder oft zusätzlich unsichtbar. */
  var style = document.createElement("style");
  style.textContent =
    "img.lazy,img.lazyload,img.lazyloading,img[data-src],img[data-srcset]" +
    "{opacity:1!important;visibility:visible!important;filter:none!important}";
  (document.head || document.documentElement).appendChild(style);

  durchlauf();

  // Nachgeladene Inhalte ebenfalls auflösen, aber gedrosselt.
  var geplant = false;
  new MutationObserver(function () {
    if (geplant) return;
    geplant = true;
    setTimeout(function () { geplant = false; durchlauf(); }, 400);
  }).observe(document.documentElement, {
    childList: true, subtree: true,
    attributes: true, attributeFilter: SRC_ATTRS.concat(SET_ATTRS, BG_ATTRS)
  });
})();
