/* Dodávatelia produktu, zhody na kontrolu a priebeh importu Škoda-diely.sk. Len v HQ. */
(function () {
  "use strict";
  var cache = {}, busy = {}, ids = {}, modal = null, pane = "progress", reviewPage = 1, reviewReason = "", reviewSupplier = "", timer = null;
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function num(n) { return Number(n || 0).toLocaleString("sk-SK"); }
  function date(s) { if (!s) return "—"; var d = new Date(s); return isNaN(d) ? esc(s) : esc(d.toLocaleString("sk-SK", { timeZone: "Europe/Bratislava", day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" })); }
  function link(u, t) { return /^https?:\/\//i.test(String(u || "")) ? '<a href="' + esc(u) + '" target="_blank" rel="noreferrer">' + esc(t) + "</a>" : esc(t); }
  function get(qs, fresh) {
    var c = cache[qs];
    if (!fresh && c && Date.now() - c.t < 60000) return Promise.resolve(c.d);
    return fetch("/api/hq/multi-suppliers?" + qs, { credentials: "same-origin", cache: "no-store" }).then(function (r) {
      if (!r.ok) { var e = new Error("HTTP " + r.status); e.status = r.status; throw e; }
      return r.json();
    }).then(function (d) { cache[qs] = { t: Date.now(), d: d }; return d; });
  }
  var denied = false;
  function fail(e) { if (e && (e.status === 401 || e.status === 403)) denied = true; }

  /* Map exported? Capture product lists so each card gets the exact product id. */
  var originalFetch = window.fetch;
  window.fetch = function () {
    var args = arguments, p = originalFetch.apply(this, args);
    try {
      var u = typeof args[0] === "string" ? args[0] : (args[0] && args[0].url) || "";
      if (/\/api\/hq\/products(?:[?\/]|$)/.test(u)) {
        p.then(function (r) {
          if (!r.ok) return;
          return r.clone().json().then(function (d) {
            (d.items || []).forEach(function (x) { if (x && x.id) ids[keyOf(x.name, x.sku)] = x.id; });
          });
        }).catch(function () {});
      }
    } catch (e) {}
    return p;
  };
  function clean(s) { return String(s || "").replace(/\s+/g, " ").trim(); }
  function keyOf(name, sku) { return clean(name) + "|" + clean(sku); }
  function cardId(card) {
    var fk = Object.keys(card).find(function (k) { return k.indexOf("__reactFiber$") === 0 || k.indexOf("__reactInternalInstance$") === 0; });
    if (fk) {
      var f = card[fk], n = 0;
      while (f && n++ < 8) {
        var pr = f.memoizedProps;
        if (pr && pr.p && pr.p.id && Object.prototype.hasOwnProperty.call(pr, "onToggle")) return Number(pr.p.id);
        f = f.return;
      }
    }
    var nm = card.querySelector(".head .name"), mono = card.querySelector(".head .mono");
    var t = mono ? mono.textContent || "" : "", m = t.match(/^SKU (.*?)(?: · |$)/);
    return ids[keyOf(nm && nm.textContent, m ? m[1] : "")] || 0;
  }

  function css() {
    if (document.getElementById("sgms-css")) return;
    var s = document.createElement("style"); s.id = "sgms-css";
    s.textContent = ".sgms{margin:12px 0;text-align:left}.sgms h3{margin:0 0 8px;font-size:16px}.sgms-wrap{overflow-x:auto}.sgms table{width:100%;border-collapse:collapse;font-size:13px}.sgms th,.sgms td{padding:7px 6px;border-bottom:1px solid rgba(128,128,128,.25);text-align:left;vertical-align:top}.sgms tr.current{background:rgba(22,163,74,.12)}.sgms .muted{opacity:.72;font-size:12px}.sgms .tag{display:inline-block;font-size:11px;font-weight:700;padding:1px 6px;border-radius:8px;background:rgba(22,163,74,.18);margin-top:3px}.sgms-bar{height:9px;border-radius:8px;background:rgba(128,128,128,.22);overflow:hidden;margin:6px 0 12px}.sgms-bar i{display:block;height:100%;background:#2563eb}.sgms-launch{display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;margin:0 0 14px}.sgms-overlay{position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:10000;display:flex;align-items:flex-start;justify-content:center;padding:12px;overflow:auto}.sgms-dialog{background:var(--bg,var(--card,#fff));color:inherit;border-radius:14px;width:100%;max-width:1050px;max-height:calc(100vh - 24px);overflow:auto;padding:16px;box-sizing:border-box;margin:8px 0}.sgms-dialog .tabs{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0 14px}.sgms-dialog button.active{outline:2px solid #2563eb}.sgms-dialog .toprow{display:flex;justify-content:space-between;gap:8px;align-items:center}.sgms-dialog .filters{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}.sgms-dialog select,.sgms-dialog input{max-width:100%;padding:7px;border-radius:8px;border:1px solid rgba(128,128,128,.4);background:transparent;color:inherit}.sgms-product{margin-top:14px;border-top:1px solid rgba(128,128,128,.3);padding-top:12px}";
    document.head.appendChild(s);
  }
  function sourcesHtml(d) {
    var rows = d.sources || [];
    var h = "<p><b>Aktuálny zdroj dostupnosti:</b> " + (d.current ? esc(d.current) : "žiadny – produkt je nedostupný") + "</p>";
    if (!rows.length) return h + '<p class="muted">Produkt nemá priradeného dodávateľa.</p>';
    h += '<div class="sgms-wrap"><table><thead><tr><th>Dodávateľ</th><th>Sklad</th><th>Doručenie</th><th>Nákupná cena</th></tr></thead><tbody>';
    rows.forEach(function (r) {
      var stock = Number(r.in_stock) ? ("Skladom" + (r.stock_qty != null ? " · " + num(r.stock_qty) + " ks" : "")) : "Nedostupné";
      var delivery = Number(r.in_stock) ? (r.delivery_days ? "do " + esc(r.delivery_days) + " prac. dní" : esc(r.delivery_text || "—")) : "—";
      h += '<tr class="' + (r.current ? "current" : "") + '"><td><b>' + esc(r.supplier_name) + "</b>" + (r.current ? '<div class="tag">Zdroj dostupnosti</div>' : "") +
        '<div class="muted">' + link(r.url, r.supplier_code || "otvoriť") + (r.checked_at ? " · kontrola " + date(r.checked_at) : "") + "</div></td><td>" + esc(stock) +
        "</td><td>" + delivery + "</td><td>" + (r.nc != null && r.nc !== "" ? esc(Number(r.nc).toFixed(2).replace(".", ",")) + " €" : "—") + "</td></tr>";
    });
    return h + "</tbody></table></div>";
  }
  function productHtml(d) {
    var h = sourcesHtml(d);
    if ((d.review || []).length) {
      h += '<details><summary>Možné zhody na kontrolu (' + d.review.length + ')</summary><ul>';
      d.review.forEach(function (r) { h += "<li>" + esc(r.supplier_name) + " " + link(r.url, r.supplier_code) + " — <b>" + esc(r.reasons || "nepotvrdená zhoda") + "</b></li>"; });
      h += "</ul></details>";
    }
    return h;
  }
  function progressHtml(d) {
    var p = d.progress || {}, total = Number(p.total || 0), done = Number(p.downloaded || 0);
    function bar(label, a, b) {
      var pct = b ? Math.min(100, a * 100 / b) : 0;
      return "<div><b>" + esc(label) + ":</b> " + num(a) + " / " + num(b) + " (" + esc(pct.toFixed(1).replace(".", ",")) + '%)</div><div class="sgms-bar"><i style="width:' + pct.toFixed(2) + '%"></i></div>';
    }
    if (!total) return '<p class="muted">Priebeh importu zatiaľ nie je zaznamenaný.</p>';
    var h = bar("Prečítané stránky katalógu", done, total);
    h += bar("Spracované diely na import", Number(p.processed || 0), total);
    h += '<div class="sgms-wrap"><table><tbody>' +
      "<tr><th>Nové produkty v e-shope</th><td>" + num(p.created) + " (zverejnené: " + num(p.published) + ")</td></tr>" +
      "<tr><th>Existujúce produkty, ku ktorým pribudol dodávateľ</th><td>" + num(p.linked) + "</td></tr>" +
      "<tr><th>Nové produkty bez fotky</th><td>" + num(p.no_photo) + "</td></tr>" +
      "<tr><th>Stav</th><td>" + (p.running ? "Prebieha" : "Nebeží") + (p.message ? " · " + esc(p.message) : "") + "</td></tr>" +
      "<tr><th>Posledná aktualizácia</th><td>" + date(p.updated) + "</td></tr></tbody></table></div>";
    var l = d.last;
    h += "<h3 style='margin-top:16px'>Pravidelná obnova cien a skladu</h3>";
    h += "<p>" + (d.enabled ? "Zapnutá, priebežne na hostingu." : "Vypnutá.") + " Produkty s viacerými dodávateľmi: " + num(d.multi) + ".</p>";
    if (l) {
      h += '<p class="muted">Posledný beh: ' + date(l.finished) + " · Škoda-diely.sk skontrolované: " + num((l.skoda || {}).refreshed) +
        " · zmenená dostupnosť: " + num((l.fastest || {}).changed) + " · chyby: " + num((l.errors || []).length) + "</p>";
      if ((l.errors || []).length) h += "<details><summary>Chyby</summary><ul>" + l.errors.map(function (e) { return "<li>" + esc(e) + "</li>"; }).join("") + "</ul></details>";
    }
    return h;
  }
  function close() { if (modal) modal.remove(); modal = null; }
  function open(which, pid) {
    css(); close(); pane = which || "progress";
    modal = document.createElement("div"); modal.className = "sgms-overlay";
    modal.innerHTML = '<div class="sgms-dialog" role="dialog" aria-modal="true" aria-label="Dodávatelia a import"><div class="toprow"><h2 style="margin:0">Dodávatelia a import</h2><button type="button" class="btn" data-close>Zavrieť</button></div><div class="tabs"><button type="button" class="btn" data-tab="progress">Import Škoda-diely.sk</button><button type="button" class="btn" data-tab="review">Zhody na kontrolu</button></div><div class="sgms" data-content></div><div class="sgms" data-product></div></div>';
    modal.addEventListener("click", function (e) {
      if (e.target === modal || e.target.closest("[data-close]")) { close(); return; }
      var t = e.target.closest("[data-tab]"); if (t) { pane = t.getAttribute("data-tab"); modal.querySelector("[data-product]").innerHTML = ""; render(true); return; }
      var pg = e.target.closest("[data-page]"); if (pg) { reviewPage = Number(pg.getAttribute("data-page")); render(false); return; }
      var pr = e.target.closest("[data-pid]"); if (pr) showProduct(Number(pr.getAttribute("data-pid")));
    });
    modal.addEventListener("change", function (e) {
      if (e.target.matches("[data-reason]")) { reviewReason = e.target.value; reviewPage = 1; render(false); }
      if (e.target.matches("[data-supplier]")) { reviewSupplier = e.target.value; reviewPage = 1; render(false); }
    });
    document.body.appendChild(modal);
    render(true);
    if (pid) showProduct(pid);
  }
  function showProduct(pid) {
    if (!modal) return;
    var host = modal.querySelector("[data-product]"); host.innerHTML = '<div class="sgms-product">Načítavam…</div>';
    get("view=product&id=" + pid, true).then(function (d) {
      host.innerHTML = '<div class="sgms-product"><h3>' + esc(d.product.name) + "</h3>" + productHtml(d) +
        '<p><a href="#produkty?q=' + encodeURIComponent(d.product.sku || "") + '&open=' + pid + '" data-open>Otvoriť produkt</a></p></div>';
      var a = host.querySelector("[data-open]"); if (a) a.addEventListener("click", close);
      host.scrollIntoView({ block: "nearest" });
    }).catch(function (e) { host.textContent = "Produkt sa nepodarilo načítať (" + e.message + ")."; });
  }
  function render(fresh) {
    if (!modal) return;
    var host = modal.querySelector("[data-content]"), current = pane;
    modal.querySelectorAll("[data-tab]").forEach(function (b) { b.classList.toggle("active", b.getAttribute("data-tab") === pane); });
    if (!host.innerHTML || fresh) host.innerHTML = "Načítavam…";
    var qs = pane === "review" ? "view=review&page=" + reviewPage + "&reason=" + encodeURIComponent(reviewReason) + "&supplier=" + encodeURIComponent(reviewSupplier) : "view=overview";
    get(qs, fresh).then(function (d) {
      if (!modal || current !== pane) return;
      if (current === "progress") { host.innerHTML = progressHtml(d); return; }
      var reasons = ["iná alebo neznáma značka", "iný EAN", "iná strana L/P", "iné balenie", "iný variant"];
      var h = '<p class="muted">Tieto diely nie sú automaticky prepojené. Automaticky sa prepojí iba rovnaké číslo dielu od rovnakého výrobcu bez rozdielnych vlastností.</p><div class="filters"><select data-reason aria-label="Dôvod"><option value="">Všetky dôvody</option>' +
        reasons.map(function (r) { return '<option value="' + esc(r) + '"' + (r === reviewReason ? " selected" : "") + ">" + esc(r) + "</option>"; }).join("") +
        '</select><select data-supplier aria-label="Dodávateľ"><option value="">Všetci dodávatelia</option>' +
        (d.suppliers || []).map(function (s) { return '<option value="' + esc(s.supplier) + '"' + (s.supplier === reviewSupplier ? " selected" : "") + ">" + esc(s.name) + " (" + num(s.n) + ")</option>"; }).join("") +
        "</select></div><p><b>" + num(d.total) + "</b> zhôd na kontrolu</p>";
      h += '<div class="sgms-wrap"><table><thead><tr><th>Náš produkt</th><th>Možná zhoda</th><th>Dôvod</th></tr></thead><tbody>';
      (d.items || []).forEach(function (r) {
        h += '<tr><td><a href="#" data-pid="' + Number(r.product_id) + '">' + esc(r.product_name || ("Produkt #" + r.product_id)) + '</a><div class="muted">' + esc(r.product_sku || "") + " · " + esc(r.product_brand || "bez značky") + " · " + esc(r.product_supplier_name || "") + "</div></td>" +
          "<td>" + esc(r.supplier_name) + "<div>" + link(r.url, r.candidate_name || r.supplier_code || "otvoriť") + '</div><div class="muted">' + esc(r.candidate_name ? r.supplier_code : "") + (r.brand ? " · " + esc(r.brand) : "") + "</div></td>" +
          "<td><b>" + esc(r.reasons || "nepotvrdená zhoda") + "</b></td></tr>";
      });
      if (!(d.items || []).length) h += '<tr><td colspan="3">Žiadne záznamy.</td></tr>';
      h += "</tbody></table></div>";
      var pages = Math.max(1, Math.ceil(d.total / d.size));
      h += '<div class="filters" style="margin-top:10px;align-items:center">' +
        (d.page > 1 ? '<button class="btn" type="button" data-page="' + (d.page - 1) + '">Predchádzajúce</button>' : "") +
        "<span>Strana " + num(d.page) + " / " + num(pages) + "</span>" +
        (d.page < pages ? '<button class="btn" type="button" data-page="' + (d.page + 1) + '">Ďalšie</button>' : "") + "</div>";
      host.innerHTML = h;
    }).catch(function (e) { fail(e); if (host) host.textContent = "Nepodarilo sa načítať (" + e.message + ")."; });
  }
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && modal) close(); });

  function scan() {
    if (denied) return;
    var main = document.querySelector("main"); if (!main) return;
    var hash = (location.hash || "").replace(/^#/, "");
    var tab = hash.split(/[/?]/)[0];
    css();
    main.querySelectorAll("article.card.open").forEach(function (card) {
      if (!card.querySelector(':scope > button.head[aria-expanded="true"]')) return;
      var body = card.querySelector(":scope > .body"); if (!body) return;
      var id = cardId(card); if (!id) return;
      var ex = body.querySelector(":scope > .sgms[data-sgms]");
      if (ex && ex.getAttribute("data-sgms") === String(id)) return;
      if (ex) ex.remove();
      var h3 = Array.prototype.find.call(body.children, function (x) { return x.tagName === "H3" && clean(x.textContent) === "Nákupná cena"; });
      var box = document.createElement("div"); box.className = "sgms"; box.setAttribute("data-sgms", String(id));
      box.innerHTML = "<h3>Všetci dodávatelia</h3><p class='muted'>Načítavam…</p>";
      if (h3) body.insertBefore(box, h3); else body.appendChild(box);
      get("view=product&id=" + id).then(function (d) { box.innerHTML = "<h3>Všetci dodávatelia</h3>" + productHtml(d); },
        function (e) { fail(e); if (denied) box.remove(); else box.innerHTML = "<h3>Všetci dodávatelia</h3><p class='muted'>Dodávateľov sa nepodarilo načítať.</p>"; });
    });

    var sm = hash.match(/(?:[?&/])supplier=(\d+)/) || hash.match(/dodavatelia\/(\d+)/);
    var sid = sm ? sm[1] : "";
    var show = !tab || tab === "prehlad" || tab === "produkty" || tab === "dalsie" || tab === "dodavatelia";
    var launch = main.querySelector(".sgms-launch");
    if (!show) { if (launch) launch.remove(); return; }
    if (!launch) {
      launch = document.createElement("div"); launch.className = "sgms-launch card";
      launch.style.padding = "12px";
      launch.innerHTML = '<span class="sgms-summary">Dodávatelia a import Škoda-diely.sk</span><span><button type="button" class="btn" data-ms="progress">Import Škoda-diely.sk</button> <button type="button" class="btn" data-ms="review">Zhody na kontrolu</button></span>';
      launch.addEventListener("click", function (e) { var b = e.target.closest("[data-ms]"); if (b) open(b.getAttribute("data-ms")); });
      if (tab === "produkty" || tab === "dodavatelia" || /dodavatelia|suppliers/.test(hash)) main.insertBefore(launch, main.firstChild);
      else main.appendChild(launch);
    }
    get("view=overview").then(function (d) {
      var p = d.progress || {}, s = launch.querySelector(".sgms-summary");
      if (s && p.total) s.textContent = "Import Škoda-diely.sk: " + num(p.processed) + " / " + num(p.total) + " · Zhody na kontrolu: " + num(d.review);
    }, function (e) { fail(e); if (denied) launch.remove(); });
  }
  function schedule() { if (timer) return; timer = setTimeout(function () { timer = null; observer.disconnect(); try { scan(); } finally { observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] }); } }, 250); }
  var observer = new MutationObserver(function (muts) {
    for (var i = 0; i < muts.length; i++) {
      var t = muts[i].target;
      if (t && t.closest && t.closest(".sgms,.sgms-launch,.sgms-overlay")) continue;
      schedule(); return;
    }
  });
  function start() {
    observer.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] }); scan();
    setInterval(function () {
      if (document.hidden || denied) return;
      if (modal && pane === "progress") render(true);
    }, 30000);
  }
  if (document.body) start(); else document.addEventListener("DOMContentLoaded", start);
  window.addEventListener("hashchange", schedule);
})();
