// ==UserScript==
// @name         Link-Sammler
// @description  Sammelt alle Links, Bilder und Medien der Seite in einer kopierbaren Liste. Öffnen mit Alt+L.
// @version      1.0
// @author       Reuse
// @icon         link
// @match        *
// @run-at       document-idle
// ==/UserScript==

(function () {
  "use strict";

  var PANEL_ID = "__reuse_linksammler";
  var MEDIEN_RE = /\.(mp4|webm|mkv|mov|avi|m3u8|mpd|mp3|m4a|wav|flac|ogg|opus)(\?|#|$)/i;
  var DOK_RE = /\.(pdf|docx?|xlsx?|pptx?|csv|zip|rar|7z|epub)(\?|#|$)/i;

  var panel = null, aktiv = "links", daten = null, filter = "";
  var markiert = null;

  function absolut(url) {
    if (!url) return null;
    url = ("" + url).trim();
    if (!url || /^(javascript|about|data|blob):/i.test(url) || url === "#") return null;
    try { return new URL(url, location.href).href; } catch (e) { return null; }
  }

  function groesstesAusSet(set) {
    var best = null, bestWert = -1;
    ("" + set).split(",").forEach(function (teil) {
      var stueck = teil.trim().split(/\s+/);
      if (!stueck[0]) return;
      var w = 1, m = stueck[1] && /^(\d+(?:\.\d+)?)(w|x)$/i.exec(stueck[1]);
      if (m) w = parseFloat(m[1]) * (m[2].toLowerCase() === "x" ? 1000 : 1);
      if (w > bestWert) { bestWert = w; best = stueck[0]; }
    });
    return best;
  }

  /* Sammelt alles ein und entfernt Dubletten anhand der URL. */
  function sammeln() {
    var gruppen = { links: [], bilder: [], medien: [], dokumente: [] };
    var gesehen = { links: {}, bilder: {}, medien: {}, dokumente: {} };

    function rein(gruppe, url, text, el) {
      if (!url || gesehen[gruppe][url]) return;
      gesehen[gruppe][url] = true;
      gruppen[gruppe].push({ url: url, text: (text || "").replace(/\s+/g, " ").trim().slice(0, 90), el: el });
    }

    var liste = document.querySelectorAll("a[href]"), i;
    for (i = 0; i < liste.length; i++) {
      var url = absolut(liste[i].getAttribute("href"));
      if (!url) continue;
      var beschriftung = liste[i].innerText || liste[i].title || liste[i].getAttribute("aria-label") || "";
      if (MEDIEN_RE.test(url)) rein("medien", url, beschriftung, liste[i]);
      else if (DOK_RE.test(url)) rein("dokumente", url, beschriftung, liste[i]);
      else rein("links", url, beschriftung, liste[i]);
    }

    liste = document.querySelectorAll("img");
    for (i = 0; i < liste.length; i++) {
      var img = liste[i];
      var beste = img.srcset ? groesstesAusSet(img.srcset) : null;
      rein("bilder", absolut(beste || img.currentSrc || img.src ||
           img.getAttribute("data-src")), img.alt, img);
    }
    liste = document.querySelectorAll("picture source[srcset]");
    for (i = 0; i < liste.length; i++) {
      rein("bilder", absolut(groesstesAusSet(liste[i].getAttribute("srcset"))), "", liste[i]);
    }

    liste = document.querySelectorAll("video,audio,video source,audio source,embed[src]");
    for (i = 0; i < liste.length; i++) {
      var m = liste[i];
      rein("medien", absolut(m.currentSrc || m.src || m.getAttribute("src")),
           m.tagName.toLowerCase(), m);
    }

    return gruppen;
  }

  function kopieren(text, knopf) {
    function fertig(ok) {
      var alt = knopf.textContent;
      knopf.textContent = ok ? "kopiert" : "fehlgeschlagen";
      setTimeout(function () { knopf.textContent = alt; }, 1400);
    }
    try {
      navigator.clipboard.writeText(text).then(function () { fertig(true); },
                                              function () { fertig(notfall(text)); });
    } catch (e) {
      fertig(notfall(text));
    }
  }

  function notfall(text) {
    try {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.style.cssText = "position:fixed;top:-2000px;opacity:0";
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (e) { return false; }
  }

  function sichtbareEintraege() {
    var eintraege = daten[aktiv] || [];
    if (!filter) return eintraege;
    var f = filter.toLowerCase();
    return eintraege.filter(function (e) {
      return e.url.toLowerCase().indexOf(f) >= 0 || e.text.toLowerCase().indexOf(f) >= 0;
    });
  }

  function markieren(el) {
    entmarkieren();
    if (!el || !el.style) return;
    markiert = { el: el, outline: el.style.outline, offset: el.style.outlineOffset };
    el.style.outline = "3px solid #4c8dff";
    el.style.outlineOffset = "2px";
    try { el.scrollIntoView({ block: "center", behavior: "smooth" }); } catch (e) { /* egal */ }
  }

  function entmarkieren() {
    if (!markiert) return;
    markiert.el.style.outline = markiert.outline;
    markiert.el.style.outlineOffset = markiert.offset;
    markiert = null;
  }

  function zeichnen() {
    var liste = panel.querySelector("#__reuse_ls_liste");
    var eintraege = sichtbareEintraege();
    liste.textContent = "";

    if (!eintraege.length) {
      var leer = document.createElement("div");
      leer.textContent = "Nichts gefunden.";
      leer.style.cssText = "padding:18px;color:#8b94a7";
      liste.appendChild(leer);
    }

    eintraege.forEach(function (e, i) {
      var reihe = document.createElement("div");
      reihe.style.cssText = "padding:7px 12px;border-bottom:1px solid rgba(255,255,255,.06);cursor:pointer";
      reihe.addEventListener("mouseenter", function () {
        reihe.style.background = "rgba(76,141,255,.14)";
        if (e.el && e.el.isConnected) markieren(e.el);
      });
      reihe.addEventListener("mouseleave", function () {
        reihe.style.background = "";
        entmarkieren();
      });
      reihe.addEventListener("click", function () {
        notfall(e.url);
        reihe.style.background = "rgba(80,200,120,.22)";
        setTimeout(function () { reihe.style.background = ""; }, 500);
      });

      var kopf = document.createElement("div");
      kopf.textContent = (i + 1) + ". " + (e.text || "(ohne Text)");
      kopf.style.cssText = "color:#e8ecf4;font-size:12px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap";

      var url = document.createElement("div");
      url.textContent = e.url;
      url.style.cssText = "color:#8fb6ff;font:11px/1.4 Consolas,monospace;word-break:break-all";

      reihe.appendChild(kopf);
      reihe.appendChild(url);
      liste.appendChild(reihe);
    });

    panel.querySelectorAll("[data-tab]").forEach(function (t) {
      var an = t.dataset.tab === aktiv;
      t.style.background = an ? "#4c8dff" : "rgba(255,255,255,.07)";
      t.style.color = an ? "#fff" : "#c3cbdb";
    });
    panel.querySelector("#__reuse_ls_zahl").textContent =
      eintraege.length + " von " + (daten[aktiv] || []).length;
  }

  function schliessen() {
    entmarkieren();
    if (panel) { panel.remove(); panel = null; }
  }

  function oeffnen() {
    schliessen();
    daten = sammeln();
    filter = "";

    panel = document.createElement("div");
    panel.id = PANEL_ID;
    panel.style.cssText = [
      "position:fixed", "top:0", "right:0", "bottom:0", "width:440px",
      "max-width:92vw", "z-index:2147483647", "background:#12141a",
      "border-left:1px solid rgba(255,255,255,.12)",
      "box-shadow:-8px 0 32px rgba(0,0,0,.5)",
      "font:13px/1.5 Segoe UI,system-ui,sans-serif", "color:#e8ecf4",
      "display:flex", "flex-direction:column"
    ].join(";");

    var kopf = document.createElement("div");
    kopf.style.cssText = "padding:12px 14px;border-bottom:1px solid rgba(255,255,255,.09);display:flex;align-items:center;gap:8px";
    var titel = document.createElement("div");
    titel.textContent = "Link-Sammler";
    titel.style.cssText = "font-weight:700;flex:1";
    var zu = knopf("Schliessen", schliessen);
    kopf.appendChild(titel);
    kopf.appendChild(zu);

    var tabs = document.createElement("div");
    tabs.style.cssText = "display:flex;gap:6px;padding:10px 14px 0";
    [["links", "Links"], ["bilder", "Bilder"], ["medien", "Medien"], ["dokumente", "Dateien"]]
      .forEach(function (paar) {
        var t = document.createElement("button");
        t.dataset.tab = paar[0];
        t.textContent = paar[1] + " (" + daten[paar[0]].length + ")";
        t.style.cssText = "flex:1;border:0;border-radius:7px;padding:6px 4px;font:600 11px/1.4 inherit;cursor:pointer";
        t.addEventListener("click", function () { aktiv = paar[0]; zeichnen(); });
        tabs.appendChild(t);
      });

    var suche = document.createElement("input");
    suche.type = "search";
    suche.placeholder = "Filtern ...";
    suche.style.cssText = "margin:10px 14px;padding:7px 10px;border-radius:7px;border:1px solid rgba(255,255,255,.14);background:rgba(255,255,255,.05);color:#e8ecf4;font:12px inherit;outline:none";
    suche.addEventListener("input", function () { filter = suche.value; zeichnen(); });

    var liste = document.createElement("div");
    liste.id = "__reuse_ls_liste";
    liste.style.cssText = "flex:1;overflow-y:auto;border-top:1px solid rgba(255,255,255,.07)";

    var fuss = document.createElement("div");
    fuss.style.cssText = "padding:10px 14px;border-top:1px solid rgba(255,255,255,.09);display:flex;gap:8px;align-items:center";
    var zahl = document.createElement("div");
    zahl.id = "__reuse_ls_zahl";
    zahl.style.cssText = "flex:1;color:#8b94a7;font-size:11px";
    fuss.appendChild(zahl);
    fuss.appendChild(knopf("URLs kopieren", function (e) {
      kopieren(sichtbareEintraege().map(function (x) { return x.url; }).join("\n"), e.target);
    }));
    fuss.appendChild(knopf("CSV", function (e) {
      var zeilen = ['"text","url"'].concat(sichtbareEintraege().map(function (x) {
        return '"' + x.text.replace(/"/g, '""') + '","' + x.url.replace(/"/g, '""') + '"';
      }));
      kopieren(zeilen.join("\r\n"), e.target);
    }));

    panel.appendChild(kopf);
    panel.appendChild(tabs);
    panel.appendChild(suche);
    panel.appendChild(liste);
    panel.appendChild(fuss);
    document.body.appendChild(panel);

    zeichnen();
    suche.focus();
  }

  function knopf(text, fn) {
    var b = document.createElement("button");
    b.textContent = text;
    b.style.cssText = "border:1px solid rgba(255,255,255,.16);background:rgba(255,255,255,.07);color:#e8ecf4;border-radius:7px;padding:6px 11px;font:600 11px/1.4 inherit;cursor:pointer";
    b.addEventListener("click", fn);
    return b;
  }

  addEventListener("keydown", function (e) {
    if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === "l" || e.key === "L")) {
      e.preventDefault();
      e.stopPropagation();
      if (panel) schliessen(); else oeffnen();
    } else if (e.key === "Escape" && panel) {
      e.stopPropagation();
      schliessen();
    }
  }, true);
})();
