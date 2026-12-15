/* 鸟类图鉴前端 */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const day = t => (t || "").slice(0, 10);
  const thumb = (id, i, s = 360) => `thumb/${id}/${i}?s=${s}`;
  const nameOf = b => b.zh || b.en || b.sci;

  let D = null, lbId = null, modalSci = null, modalYear = null, modalBackYear = null;
  const photoById = new Map();

  // ------------------------------------------------ load
  async function load() {
    const r = await fetch("api/data", { cache: "no-store" });
    D = await r.json();
    if (D.empty) { D = { stats: {}, species: [], photos: [], years: [] }; }
    photoById.clear();
    D.photos.forEach(p => photoById.set(p.id, p));
    renderStats(); renderYears(); renderGrid(); renderUnsure(); fillMapSelect(); renderPlaces();
    if (!$("#lightbox").hidden && lbId != null) {
      if (photoById.has(lbId)) openPhoto(lbId); else $("#lightbox").hidden = true;
    }
    if (!$("#modal").hidden && modalYear) {
      const sc = $("#modal .modal-box").scrollTop;
      openYear(modalYear);
      $("#modal .modal-box").scrollTop = sc;
    } else if (!$("#modal").hidden && modalSci) {
      if (D.species.some(s => s.sci === modalSci)) openSpecies(modalSci, modalBackYear); else $("#modal").hidden = true;
    }
    if (mapReady) drawMarkers();
  }

  // ------------------------------------------------ stats
  function renderStats() {
    const s = D.stats;
    $("#sub").textContent = s.scanned
      ? `已扫描 ${s.scanned.toLocaleString()} 张照片，其中 ${s.bird_photos.toLocaleString()} 张有鸟`
      : "还在准备中：首次运行要下载模型，识别开始后这里会自动出现结果";
    if (s.scanned && s.learn_on) {
      const fill = s.feat_photos < s.bird_photos
        ? `，正在给旧照片补算特征 ${s.feat_photos.toLocaleString()}/${s.bird_photos.toLocaleString()}` : "";
      $("#sub").textContent += s.learned
        ? ` · 🧠 已学习你改过/确认过的 ${s.learned} 只鸟，${s.relearned} 只鸟的识别参考了它们${fill}`
        : ` · 🧠 改鸟种或点“✓ 认得对”，它就会学着认${fill}`;
    }
    const cards = [
      ["hero", s.species ?? 0, "鸟种"],
      ["", s.families ?? 0, "科"],
      ["", s.orders ?? 0, "目"],
      ["", s.bird_photos ?? 0, "鸟类照片"],
      ["", s.gps_photos ?? 0, "带拍摄地点"],
      ["", s.unsure ?? 0, "待确认"],
    ];
    $("#stats").innerHTML = cards.map(([c, n, l]) =>
      `<div class="stat ${c}"><div class="n">${Number(n).toLocaleString()}</div><div class="l">${l}</div></div>`).join("");
    $("#unsureBadge").textContent = s.unsure || "";
    const noLoc = D.photos.filter(p => p.lat == null).length;
    $("#noLocBadge").textContent = noLoc || "";
    $("#minScore").textContent = Math.round((s.min_score || .3) * 100) + "%";
  }

  function renderYears() {
    $("#years").innerHTML = D.years.length > 0 ? D.years.slice().reverse().map(y =>
      `<button class="year" data-year="${esc(y.year)}" title="点击查看这一年拍到的鸟">${esc(y.year)} 年 <b>${y.species}</b> 种${y.new ? `<span class="new">新增 ${y.new}</span>` : ""}</button>`).join("") : "";
  }
  $("#years").addEventListener("click", e => {
    const y = e.target.closest("[data-year]");
    if (y) openYear(y.dataset.year);
  });

  // 某一年拍到的鸟：每种的当年照片数、当年第一次拍到的日期、封面
  function yearSpecies(year) {
    const m = new Map();
    D.photos.forEach(p => {
      if (!(p.t || "").startsWith(year)) return;
      const seen = new Set();
      p.b.forEach(b => {
        if (b.u || seen.has(b.sci)) return;
        seen.add(b.sci);
        let x = m.get(b.sci);
        if (!x) m.set(b.sci, x = { sci: b.sci, photos: 0, first: p.t, last: p.t, cover: [p.id, b.i], best: -1 });
        x.photos++;
        if (p.t < x.first) x.first = p.t;
        if (p.t > x.last) x.last = p.t;
        if (b.s > x.best) { x.best = b.s; x.cover = [p.id, b.i]; }
      });
    });
    return m;
  }

  function yearCard(sp, x, isNew) {
    return `<button class="card" data-sci="${esc(sp.sci)}">
      <img loading="lazy" src="${thumb(x.cover[0], x.cover[1])}" alt="${esc(sp.zh)}">
      <div class="meta">
        <div class="zh">${esc(sp.zh || sp.en)}${isNew ? ` <span class="tag-new">新</span>` : ""}</div>
        <div class="en" title="${esc(sp.en)} · ${esc(sp.sci)}">${esc(sp.en)} · <i>${esc(sp.sci)}</i></div>
        <div class="cnt">${isNew ? "首次" : "当年首次"} ${esc(day(x.first))} · 当年 <b>${x.photos}</b> 张</div>
      </div></button>`;
  }

  function openYear(year) {
    modalYear = year; modalSci = null;
    const m = yearSpecies(year);
    const spBy = new Map(D.species.map(s => [s.sci, s]));
    const rows = [...m.values()].filter(x => spBy.has(x.sci)).sort((a, b) => a.first.localeCompare(b.first));
    const isNew = x => (spBy.get(x.sci).first || "").startsWith(year);
    const fresh = rows.filter(isNew), old = rows.filter(x => !isNew(x));
    const nPhotos = D.photos.filter(p => (p.t || "").startsWith(year) && p.b.some(b => !b.u)).length;
    const grid = list => `<div class="cards">${list.map(x => yearCard(spBy.get(x.sci), x, isNew(x))).join("")}</div>`;
    $("#modalBody").innerHTML = `
      <h2>${esc(year)} 年拍到 ${rows.length} 种鸟</h2>
      <div class="facts">
        <div><b>${fresh.length}</b>新增（第一次拍到）</div>
        <div><b>${old.length}</b>以前拍到过</div>
        <div><b>${nPhotos}</b>张照片</div>
      </div>
      ${fresh.length ? `<h3 class="group-title">🆕 新增 ${fresh.length} 种 <small>按第一次拍到的时间排</small></h3>${grid(fresh)}` : ""}
      ${old.length ? `<h3 class="group-title">以前拍到过的 ${old.length} 种</h3>${grid(old)}` : ""}`;
    $("#modal").hidden = false;
    $("#modal .modal-box").scrollTop = 0;
  }

  // ------------------------------------------------ guide grid
  function card(sp) {
    return `<button class="card" data-sci="${esc(sp.sci)}">
      <img loading="lazy" src="${thumb(sp.cover[0], sp.cover[1])}" alt="${esc(sp.zh)}">
      <div class="meta">
        <div class="zh">${esc(sp.zh || sp.en)}</div>
        <div class="en" title="${esc(sp.en)} · ${esc(sp.sci)}">${esc(sp.en)} · <i>${esc(sp.sci)}</i></div>
        <div class="cnt"><b>${sp.photos}</b> 张 · 最近 ${esc(day(sp.last))}</div>
      </div></button>`;
  }

  function renderGrid() {
    const q = $("#q").value.trim().toLowerCase();
    const sort = $("#sort").value;
    let list = D.species.filter(s => !q ||
      [s.zh, s.en, s.sci, s.family, s.order, s.family_sci].some(v => (v || "").toLowerCase().includes(q)));
    const cmp = {
      photos: (a, b) => b.photos - a.photos,
      last: (a, b) => (b.last || "").localeCompare(a.last || ""),
      first: (a, b) => (a.first || "").localeCompare(b.first || ""),
      name: (a, b) => (a.zh || a.en).localeCompare(b.zh || b.en, "zh-CN"),
      family: (a, b) => b.photos - a.photos,
    }[sort];
    list = list.slice().sort(cmp);
    const grid = $("#grid");
    if (!D.species.length) {
      grid.innerHTML = `<div class="empty">还没有识别到鸟。识别在后台进行，稍后刷新看看。</div>`;
      return;
    }
    if (!list.length) { grid.innerHTML = `<div class="empty">没有匹配的鸟种</div>`; return; }
    if (sort === "family") {
      const groups = new Map();
      list.forEach(s => {
        const k = s.family ? `${s.order} · ${s.family}` : (s.family_sci || "其他");
        if (!groups.has(k)) groups.set(k, []);
        groups.get(k).push(s);
      });
      const keys = [...groups.keys()].sort((a, b) => groups.get(b).length - groups.get(a).length);
      grid.innerHTML = keys.map(k =>
        `<h3 class="group-title">${esc(k)} <small>${groups.get(k).length} 种</small></h3>
         <div class="cards">${groups.get(k).map(card).join("")}</div>`).join("");
    } else {
      grid.innerHTML = `<div class="cards">${list.map(card).join("")}</div>`;
    }
  }

  $("#q").addEventListener("input", renderGrid);
  $("#sort").addEventListener("change", renderGrid);
  $("#grid").addEventListener("click", e => {
    const c = e.target.closest(".card");
    if (c) openSpecies(c.dataset.sci);
  });

  // ------------------------------------------------ species modal
  function speciesPhotos(sci) {
    const out = [];
    D.photos.forEach(p => {
      const b = p.b.find(b => b.sci === sci && !b.u);
      if (b) out.push([p, b]);
    });
    return out.sort((a, b) => (b[0].t || "").localeCompare(a[0].t || ""));
  }

  function openSpecies(sci, fromYear) {
    modalSci = sci;
    modalBackYear = fromYear || null;
    modalYear = null;
    const sp = D.species.find(s => s.sci === sci);
    if (!sp) return;
    const items = speciesPhotos(sci);
    $("#modalBody").innerHTML = `
      ${modalBackYear ? `<button class="back" data-backyear="${esc(modalBackYear)}">← 返回 ${esc(modalBackYear)} 年</button>` : ""}
      <h2>${esc(sp.zh || sp.en)}</h2>
      <div class="sci">${esc(sp.en)} · <i>${esc(sp.sci)}</i>${sp.family ? ` · ${esc(sp.order)} ${esc(sp.family)}` : ""}</div>
      <div class="facts">
        <div><b>${sp.photos}</b>照片</div>
        <div><b>${esc(day(sp.first))}</b>第一次拍到</div>
        <div><b>${esc(day(sp.last))}</b>最近一次</div>
        <div><b>${sp.gps}</b>张有地点</div>
        ${sp.gps ? `<div><button class="btn" data-mapsci="${esc(sp.sci)}">在地图上看</button></div>` : ""}
        <div><button class="btn ghost" data-fixall="${esc(sp.sci)}">整种改成别的鸟…</button></div>
      </div>
      ${sp.places && sp.places.length ? `<div class="places-line">📍 ${sp.places.slice(0, 8).map(([n, c]) => `${esc(n)}（${c}）`).join("、")}</div>` : ""}
      <div class="photos">${items.map(([p, b]) => `
        <button class="ph" data-id="${p.id}"><img loading="lazy" src="${thumb(p.id, b.i, 300)}" alt="">
        <span class="cap">${esc(day(p.t))}</span></button>`).join("")}</div>`;
    $("#modal").hidden = false;
  }

  $("#modal").addEventListener("click", e => {
    if (e.target.id === "modal" || e.target.closest(".close")) { $("#modal").hidden = true; return; }
    const ph = e.target.closest(".ph");
    if (ph) return openPhoto(+ph.dataset.id);
    const by = e.target.closest("[data-backyear]");
    if (by) return openYear(by.dataset.backyear);
    const yc = e.target.closest(".card[data-sci]");
    if (yc) { const y = modalYear; return openSpecies(yc.dataset.sci, y); }
    const fa = e.target.closest("[data-fixall]");
    if (fa) {
      const items = speciesPhotos(fa.dataset.fixall).map(([p, b]) => [p.id, b.i]);
      return openChooser(items, fa.dataset.fixall);
    }
    const m = e.target.closest("[data-mapsci]");
    if (m) { $("#modal").hidden = true; showOnMap(m.dataset.mapsci); }
  });

  // ------------------------------------------------ unsure
  function renderUnsure() {
    const items = [];
    D.photos.forEach(p => p.b.forEach(b => { if (b.u) items.push([p, b]); }));
    items.sort((a, b) => (b[0].t || "").localeCompare(a[0].t || ""));
    $("#unsureGrid").innerHTML = items.length ? items.map(([p, b]) => `
      <button class="ph" data-id="${p.id}"><img loading="lazy" src="${thumb(p.id, b.i, 300)}" alt="">
      <span class="cap">可能是 ${esc(nameOf(b))} ${Math.round(b.s * 100)}%</span></button>`).join("")
      : `<div class="empty">没有待确认的照片 👍</div>`;
  }
  $("#unsureGrid").addEventListener("click", e => {
    const ph = e.target.closest(".ph");
    if (ph) openPhoto(+ph.dataset.id);
  });

  // ------------------------------------------------ lightbox
  function openPhoto(id) {
    const p = photoById.get(id);
    if (!p) return;
    $("#lbImg").src = `photo/${id}`;
    lbId = id;
    const birds = p.b.map(b => {
      const alt = !b.c && b.alt && b.alt.length ? `<div class="alt">其他可能：${b.alt.map(([n, s]) => `${esc(n)} ${Math.round(s * 100)}%`).join("，")}</div>` : "";
      const fix = b.c === "set" ? ` <span class="fix">✏️ 已手动修改（AI 认为是 ${esc(b.orig[0])} ${Math.round(b.orig[1] * 100)}%）</span>`
        : b.c === "confirm" ? ` <span class="fix">✓ 已确认</span>` : "";
      const score = b.c ? "" : ` · ${Math.round(b.s * 100)}%`;
      const mem = b.mem ? `<div class="alt mem">🧠 参考了你确认过的 ${b.mem.n} 只${esc(nameOf(b))}（最像的一只相似度 ${Math.round(b.mem.sim * 100)}%）</div>` : "";
      const acts = (!b.c ? `<a class="act" data-confirm="${id}:${b.i}">✓ 认得对</a>` : "")
        + `<a class="act" data-fix="${id}:${b.i}">✏️ 改鸟种</a>`;
      return `<div class="b">${b.u ? "❓ " : ""}${esc(nameOf(b))} <span class="alt">${esc(b.en)} · ${esc(b.sci)}${score}</span>${fix}${acts}</div>${mem}${alt}`;
    }).join("");
    const where = p.place ? `📍 ${esc(p.place)} · ` : (p.lat != null ? "📍 " : "");
    const loc = (p.lat != null ? ` · <a data-loc="${id}">在地图上定位</a>` : "")
      + ` · <a data-setloc="${id}">${p.lat != null ? "修改地点" : "设置地点"}</a>`;
    $("#lbInfo").innerHTML = `${birds}<div class="p">${where}${esc(p.t)}${loc}</div><div class="p">${esc(p.path)}</div>`;
    $("#lightbox").hidden = false;
  }
  $("#lightbox").addEventListener("click", e => {
    const fx = e.target.closest("[data-fix]");
    if (fx) { const [pid, i] = fx.dataset.fix.split(":").map(Number); openChooser([[pid, i]]); return; }
    const cf = e.target.closest("[data-confirm]");
    if (cf) { const [pid, i] = cf.dataset.confirm.split(":").map(Number); correct([[pid, i]], "confirm"); return; }
    const sl = e.target.closest("[data-setloc]");
    if (sl) { $("#lightbox").hidden = true; openPicker([+sl.dataset.setloc]); return; }
    const a = e.target.closest("[data-loc]");
    if (a) {
      const p = photoById.get(+a.dataset.loc);
      $("#lightbox").hidden = true; $("#modal").hidden = true;
      showOnMap("", p);
      return;
    }
    if (e.target.id === "lightbox" || e.target.closest(".close")) $("#lightbox").hidden = true;
  });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    if (!$("#chooser").hidden) $("#chooser").hidden = true;
    else if (!$("#lightbox").hidden) $("#lightbox").hidden = true;
    else if (!$("#picker").hidden) $("#picker").hidden = true;
    else $("#modal").hidden = true;
  });

  // ------------------------------------------------ tabs
  function setTab(name) {
    document.querySelectorAll(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === name));
    document.querySelectorAll(".tab").forEach(t => t.classList.toggle("on", t.id === "tab-" + name));
    if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
    if (name === "map") initMap();
  }
  document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => setTab(b.dataset.tab)));

  // ------------------------------------------------ map
  // 照片 GPS 是 WGS84；高德瓦片是 GCJ-02（国内偏移坐标），显示前要转换，否则会偏几百米
  const PI = Math.PI, A = 6378245.0, EE = 0.00669342162296594323;
  const outOfChina = (lat, lon) => lon < 72.004 || lon > 137.8347 || lat < 0.8293 || lat > 55.8271;
  function tLat(x, y) {
    let r = -100 + 2 * x + 3 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
    r += (20 * Math.sin(6 * x * PI) + 20 * Math.sin(2 * x * PI)) * 2 / 3;
    r += (20 * Math.sin(y * PI) + 40 * Math.sin(y / 3 * PI)) * 2 / 3;
    r += (160 * Math.sin(y / 12 * PI) + 320 * Math.sin(y * PI / 30)) * 2 / 3;
    return r;
  }
  function tLon(x, y) {
    let r = 300 + x + 2 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
    r += (20 * Math.sin(6 * x * PI) + 20 * Math.sin(2 * x * PI)) * 2 / 3;
    r += (20 * Math.sin(x * PI) + 40 * Math.sin(x / 3 * PI)) * 2 / 3;
    r += (150 * Math.sin(x / 12 * PI) + 300 * Math.sin(x / 30 * PI)) * 2 / 3;
    return r;
  }
  function wgs2gcj(lat, lon) {
    if (outOfChina(lat, lon)) return [lat, lon];
    let dLat = tLat(lon - 105, lat - 35), dLon = tLon(lon - 105, lat - 35);
    const rad = lat / 180 * PI;
    let m = Math.sin(rad); m = 1 - EE * m * m;
    const s = Math.sqrt(m);
    dLat = (dLat * 180) / ((A * (1 - EE)) / (m * s) * PI);
    dLon = (dLon * 180) / (A / s * Math.cos(rad) * PI);
    return [lat + dLat, lon + dLon];
  }

  const BASES = {
    "高德地图": { url: "https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}", sub: "1234", gcj: true, attr: "© 高德地图" },
    "高德卫星": { url: "https://webst0{s}.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}", sub: "1234", gcj: true, attr: "© 高德地图" },
    "OpenStreetMap": { url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png", sub: "abc", gcj: false, attr: "© OpenStreetMap" },
  };
  let map, cluster, useGcj = true, mapReady = false, pendingFocus = null;

  function initMap() {
    if (mapReady) { setTimeout(() => map.invalidateSize(), 50); return; }
    map = L.map("map", { zoomControl: true }).setView([35, 105], 4);
    const layers = {};
    let first = null;
    const saved = localStorage.getItem("birdtag-base");
    for (const [name, b] of Object.entries(BASES)) {
      layers[name] = L.tileLayer(b.url, { subdomains: b.sub, maxZoom: 18, attribution: b.attr });
      layers[name]._gcj = b.gcj;
      if (!first || name === saved) first = name;
    }
    layers[first].addTo(map);
    useGcj = layers[first]._gcj;
    L.control.layers(layers, null, { position: "topright" }).addTo(map);
    map.on("baselayerchange", e => {
      localStorage.setItem("birdtag-base", e.name);
      if (useGcj !== e.layer._gcj) { useGcj = e.layer._gcj; drawMarkers(false); }
    });
    cluster = L.markerClusterGroup({ maxClusterRadius: 50, showCoverageOnHover: false });
    map.addLayer(cluster);
    mapReady = true;
    drawMarkers(true);
  }

  function fillMapSelect() {
    const sel = $("#mapSpecies"), cur = sel.value;
    sel.innerHTML = `<option value="">全部鸟种</option>` + D.species.filter(s => s.gps > 0)
      .map(s => `<option value="${esc(s.sci)}">${esc(s.zh || s.en)}（${s.gps}）</option>`).join("");
    sel.value = cur;
  }
  $("#mapSpecies").addEventListener("change", () => drawMarkers(true));

  function drawMarkers(fit = true) {
    if (!mapReady) return;
    const sci = $("#mapSpecies").value;
    cluster.clearLayers();
    const pts = [];
    let target = null;
    D.photos.forEach(p => {
      if (p.lat == null) return;
      const bs = sci ? p.b.filter(b => b.sci === sci && !b.u) : p.b;
      if (!bs.length) return;
      const b = bs.find(x => !x.u) || bs[0];
      const ll = useGcj ? wgs2gcj(p.lat, p.lon) : [p.lat, p.lon];
      const icon = L.divIcon({ className: "", iconSize: [44, 44], iconAnchor: [22, 22],
        html: `<div class="bird-pin" style="width:44px;height:44px"><img src="${thumb(p.id, b.i, 96)}" alt=""></div>` });
      const names = [...new Set(p.b.filter(x => !x.u).map(nameOf))].join("、") || ("可能是 " + nameOf(b));
      const m = L.marker(ll, { icon, title: names }).bindPopup(
        `<div class="pop"><img src="${thumb(p.id, b.i, 400)}" data-open="${p.id}" alt="">
         <div class="zh">${esc(names)}</div><div class="d">${esc(p.t)}</div></div>`);
      cluster.addLayer(m);
      pts.push(ll);
      if (pendingFocus && pendingFocus.id === p.id) target = m;
    });
    $("#mapInfo").textContent = pts.length ? `${pts.length} 张照片有拍摄地点` : "没有带 GPS 的照片（手机拍的一般有，相机需要开定位或连手机）";
    if (target) {
      pendingFocus = null;
      map.setView(target.getLatLng(), 15, { animate: false });
      setTimeout(() => cluster.zoomToShowLayer(target, () => target.openPopup()), 150);
    } else if (fit && pts.length) {
      map.fitBounds(L.latLngBounds(pts).pad(0.15), { maxZoom: 13 });
    }
  }
  $("#map").addEventListener("click", e => {
    const img = e.target.closest("[data-open]");
    if (img) openPhoto(+img.dataset.open);
  });

  function showOnMap(sci, photo) {
    $("#mapSpecies").value = sci || "";
    if (photo) pendingFocus = photo;
    const wasReady = mapReady;
    setTab("map");               // 第一次打开地图时 initMap 会自己画点
    if (wasReady) drawMarkers(true);
  }

  // ------------------------------------------------ places tab
  function renderPlaces() {
    const onlyNone = $("#plFilter").value === "none";
    const byDay = $("#plGroup").value === "day";
    const groups = new Map();
    D.photos.forEach(p => {
      if (onlyNone && p.lat != null) return;
      const k = p.dir + (byDay ? "|" + day(p.t) : "");
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(p);
    });
    const keys = [...groups.keys()].sort((a, b) => {
      const ta = groups.get(a)[0].t || "", tb = groups.get(b)[0].t || "";
      return tb.localeCompare(ta);
    });
    const total = [...groups.values()].reduce((n, g) => n + g.length, 0);
    $("#plInfo").textContent = keys.length ? `${keys.length} 组，${total} 张` : "";
    if (!keys.length) {
      $("#plList").innerHTML = `<div class="empty">${onlyNone ? "所有鸟类照片都有地点了 👍" : "还没有照片"}</div>`;
      return;
    }
    $("#plList").innerHTML = keys.map(k => {
      const g = groups.get(k);
      const folder = g[0].dir.split("/").filter(Boolean).slice(-2).join(" / ");
      const dates = [...new Set(g.map(p => day(p.t)))];
      const dateTxt = dates.length > 1 ? `${dates[dates.length - 1]} ~ ${dates[0]}` : dates[0];
      const placeSet = [...new Set(g.filter(p => p.lat != null).map(p => p.place || "（照片自带 GPS）"))];
      const noneN = g.filter(p => p.lat == null).length;
      const locTxt = placeSet.length
        ? `<span class="pl-loc has">📍 ${esc(placeSet.slice(0, 3).join("、"))}${noneN ? `，另有 ${noneN} 张没有地点` : ""}</span>`
        : `<span class="pl-loc">没有地点</span>`;
      const shown = g.slice(0, 10);
      return `<div class="pl-group">
        <div class="pl-head"><span class="t">📁 ${esc(folder)}</span><span class="muted">${esc(dateTxt)} · ${g.length} 张</span>
          ${locTxt}<span class="grow"></span>
          <button class="btn" data-group="${esc(k)}">${placeSet.length ? "修改地点" : "设置地点"}</button></div>
        <div class="pl-thumbs">${shown.map(p => `<button class="ph" data-id="${p.id}"><img loading="lazy" src="${thumb(p.id, (p.b.find(b => !b.u) || p.b[0]).i, 168)}" alt=""></button>`).join("")}
          ${g.length > shown.length ? `<div class="more">+${g.length - shown.length}</div>` : ""}</div>
      </div>`;
    }).join("");
    plGroups = groups;
  }
  let plGroups = new Map();
  $("#plFilter").addEventListener("change", renderPlaces);
  $("#plGroup").addEventListener("change", renderPlaces);
  $("#plList").addEventListener("click", e => {
    const b = e.target.closest("[data-group]");
    if (b) return openPicker(plGroups.get(b.dataset.group).map(p => p.id));
    const ph = e.target.closest(".ph");
    if (ph) openPhoto(+ph.dataset.id);
  });

  // ------------------------------------------------ location picker
  function gcj2wgs(lat, lon) {   // 高德坐标反算 GPS 坐标（迭代，误差 < 1 米）
    if (outOfChina(lat, lon)) return [lat, lon];
    let wl = lat, wo = lon;
    for (let i = 0; i < 4; i++) {
      const [gl, go] = wgs2gcj(wl, wo);
      wl -= gl - lat; wo -= go - lon;
    }
    return [wl, wo];
  }
  let pk = { map: null, gcj: true, marker: null, wgs: null, ids: [] };
  const toDisp = (lat, lon) => pk.gcj ? wgs2gcj(lat, lon) : [lat, lon];
  const fromDisp = (lat, lon) => pk.gcj ? gcj2wgs(lat, lon) : [lat, lon];

  function pkSet(lat, lon, fly = true) {
    pk.wgs = [+lat.toFixed(6), +lon.toFixed(6)];
    $("#pkCoord").value = `${pk.wgs[0]}, ${pk.wgs[1]}`;
    const ll = toDisp(lat, lon);
    if (!pk.marker) {
      pk.marker = L.marker(ll, { draggable: true }).addTo(pk.map);
      pk.marker.on("dragend", () => { const m = pk.marker.getLatLng(); pkSet(...fromDisp(m.lat, m.lng), false); });
    } else pk.marker.setLatLng(ll);
    if (fly) pk.map.setView(ll, Math.max(pk.map.getZoom(), 13));
  }

  function initPicker() {
    if (pk.map) return;
    pk.map = L.map("pkMap").setView([35, 105], 4);
    const layers = {};
    const saved = localStorage.getItem("birdtag-base");
    let first = null;
    for (const [name, b] of Object.entries(BASES)) {
      layers[name] = L.tileLayer(b.url, { subdomains: b.sub, maxZoom: 18, attribution: b.attr });
      layers[name]._gcj = b.gcj;
      if (!first || name === saved) first = name;
    }
    layers[first].addTo(pk.map);
    pk.gcj = layers[first]._gcj;
    L.control.layers(layers, null, { position: "topright" }).addTo(pk.map);
    pk.map.on("baselayerchange", e => {
      pk.gcj = e.layer._gcj;
      if (pk.wgs) pkSet(pk.wgs[0], pk.wgs[1], false);
    });
    pk.map.on("click", e => pkSet(...fromDisp(e.latlng.lat, e.latlng.lng), false));
  }

  function openPicker(ids) {
    pk.ids = ids;
    const ps = ids.map(i => photoById.get(i)).filter(Boolean);
    $("#pkTitle").textContent = ps.length > 1 ? `设置 ${ps.length} 张照片的拍摄地点` : "设置拍摄地点";
    $("#pkSaved").innerHTML = (D.places || []).map((pl, i) =>
      `<button class="chip" data-pl="${i}">📍 ${esc(pl.name)}</button>`).join("");
    $("#pkName").value = "";
    $("#pkCoord").value = "";
    $("#pkSearch").value = "";
    $("#pkResults").hidden = true;
    $("#pkExif").checked = localStorage.getItem("birdtag-exif") === "1";
    $("#pkClear").hidden = !ps.some(p => p.src === "m");
    $("#picker").hidden = false;
    initPicker();
    setTimeout(() => {
      pk.map.invalidateSize();
      if (pk.marker) { pk.marker.remove(); pk.marker = null; }
      pk.wgs = null;
      const located = ps.find(p => p.lat != null);
      if (located) {
        $("#pkName").value = located.place || "";
        pkSet(located.lat, located.lon);
      } else {
        // 没有地点：定位到最近用过的地点附近
        const last = D.places && D.places[0];
        if (last) pk.map.setView(toDisp(last.lat, last.lon), 11);
      }
    }, 60);
  }

  // 地名搜索：先找记住的地点，再问服务器（高德 / OpenStreetMap）
  let geoRes = [];
  $("#pkSearchForm").addEventListener("submit", async e => {
    e.preventDefault();
    const q = $("#pkSearch").value.trim();
    const box = $("#pkResults");
    if (!q) { box.hidden = true; return; }
    const ql = q.toLowerCase();
    const mine = (D.places || []).filter(pl => pl.name.toLowerCase().includes(ql))
      .map(pl => ({ name: pl.name, addr: `记住的地点 · ${pl.n} 张照片`, lat: pl.lat, lon: pl.lon }));
    box.hidden = false;
    box.innerHTML = `<div class="note">搜索中…</div>`;
    let note = "";
    let found = [];
    try {
      const r = await fetch("api/geocode?q=" + encodeURIComponent(q));
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || r.status);
      found = j.results;
      note = { amap: "结果来自高德地图", tianditu: "结果来自天地图" }[j.source]
        || "结果来自 OpenStreetMap；国内地名搜不到的话，可以在设置里填高德 Key（AMAP_KEY）或天地图 Key（TIANDITU_KEY）";
    } catch (err) {
      // NAS 连不上时，改由浏览器直接查（浏览器所在的网络可能能连上）
      try {
        found = await browserGeocode(q);
        note = "NAS 连不上搜索服务，这是浏览器直接从 OpenStreetMap 查到的结果。想更稳定，可以在设置里填高德 Key（AMAP_KEY）或天地图 Key（TIANDITU_KEY）";
      } catch (e2) {
        note = "在线搜索失败：" + err.message + "。可以直接在地图上点，或粘贴坐标";
      }
    }
    geoRes = mine.concat(found);
    box.innerHTML = (geoRes.length ? geoRes.map((x, i) =>
      `<button class="row" type="button" data-geo="${i}"><b>${esc(x.name)}</b><span>${esc(x.addr)}</span></button>`).join("")
      : `<div class="note">没找到“${esc(q)}”，换个叫法试试（比如加上城市名）</div>`) + `<div class="note">${esc(note)}</div>`;
  });
  async function browserGeocode(q) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 8000);
    try {
      const r = await fetch("https://photon.komoot.io/api/?limit=8&q=" + encodeURIComponent(q), { signal: ctl.signal });
      const j = await r.json();
      return (j.features || []).map(f => {
        const p = f.properties || {};
        const addr = [p.street, p.district, p.city, p.state, p.country].filter(Boolean).join(", ");
        return { name: p.name || addr || q, addr, lat: f.geometry.coordinates[1], lon: f.geometry.coordinates[0] };
      });
    } finally { clearTimeout(t); }
  }

  $("#pkResults").addEventListener("click", e => {
    const b = e.target.closest("[data-geo]");
    if (!b) return;
    const x = geoRes[+b.dataset.geo];
    $("#pkName").value = x.name.slice(0, 60);
    pkSet(x.lat, x.lon);
    pk.map.setView(toDisp(x.lat, x.lon), 14);
    $("#pkResults").hidden = true;
  });

  $("#pkSaved").addEventListener("click", e => {
    const c = e.target.closest("[data-pl]");
    if (!c) return;
    const pl = D.places[+c.dataset.pl];
    $("#pkName").value = pl.name;
    pkSet(pl.lat, pl.lon);
  });
  $("#pkCoord").addEventListener("change", () => {
    const m = $("#pkCoord").value.match(/(-?\d+(?:\.\d+)?)\s*[,，\s]\s*(-?\d+(?:\.\d+)?)/);
    if (m) pkSet(parseFloat(m[1]), parseFloat(m[2]));
    else toast("坐标格式：纬度, 经度，例如 39.99, 116.27");
  });
  $("#picker").addEventListener("click", e => {
    if (e.target.id === "picker" || e.target.closest(".close")) $("#picker").hidden = true;
  });

  async function post(url, body) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-Birdtag": "1" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || r.status);
    return j;
  }
  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg; t.hidden = false;
    clearTimeout(toast._t); toast._t = setTimeout(() => { t.hidden = true; }, 3500);
  }

  $("#pkSave").addEventListener("click", async () => {
    if (!pk.wgs) return toast("先在地图上点一下选择位置");
    const btn = $("#pkSave"); btn.disabled = true; btn.textContent = "保存中…";
    const exif = $("#pkExif").checked;
    localStorage.setItem("birdtag-exif", exif ? "1" : "0");
    try {
      const r = await post("api/location", { ids: pk.ids, lat: pk.wgs[0], lon: pk.wgs[1], place: $("#pkName").value, write_exif: exif });
      $("#picker").hidden = true;
      toast(`已设置 ${r.n} 张照片的地点` + (exif ? `，写入照片 ${r.written} 张` + (r.failed ? `，失败 ${r.failed} 张` : "") : ""));
      await load();
    } catch (err) { toast("保存失败：" + err.message); }
    finally { btn.disabled = false; btn.textContent = "保存"; }
  });
  $("#pkClear").addEventListener("click", async () => {
    try {
      await post("api/location/clear", { ids: pk.ids });
      $("#picker").hidden = true;
      toast("已清除手动设置的地点（照片自带的 GPS 不受影响）");
      await load();
    } catch (err) { toast("操作失败：" + err.message); }
  });

  // ------------------------------------------------ species chooser
  let ch = { items: [], timer: null };
  const recentKey = "birdtag-recent-species";
  const recent = () => JSON.parse(localStorage.getItem(recentKey) || "[]");

  function chip(sci, label) { return `<button class="chip" data-sci="${esc(sci)}">${esc(label)}</button>`; }

  function openChooser(items, fromSci) {
    ch.items = items;
    const [pid, i] = items[0];
    const p = photoById.get(pid);
    const b = p && p.b.find(x => x.i === i);
    $("#chImg").src = thumb(pid, i, 200);
    if (items.length > 1) {
      const sp = D.species.find(s => s.sci === fromSci);
      $("#chTitle").textContent = `把 ${items.length} 只“${sp ? (sp.zh || sp.en) : fromSci}”改成…`;
      $("#chCur").textContent = "会修改这个鸟种下的所有照片，可以之后在单张照片里改回来";
    } else {
      $("#chTitle").textContent = "这只鸟是…";
      $("#chCur").textContent = b ? `现在：${nameOf(b)}${b.c ? "（已手动修改过）" : `（AI ${Math.round(b.s * 100)}%）`}` : "";
    }
    const alts = items.length === 1 && b ? b.alt.filter(a => a[2]) : [];
    $("#chAltWrap").hidden = !alts.length;
    $("#chAlt").innerHTML = alts.map(([n, s, sci]) => chip(sci, `${n} ${Math.round(s * 100)}%`)).join("");
    const rc = recent();
    $("#chRecentWrap").hidden = !rc.length;
    $("#chRecent").innerHTML = rc.map(([sci, n]) => chip(sci, n)).join("");
    $("#chConfirm").hidden = items.length > 1;
    $("#chReset").hidden = !(items.length === 1 && b && b.c);
    $("#chQ").value = "";
    $("#chRes").innerHTML = "";
    $("#chooser").hidden = false;
    setTimeout(() => $("#chQ").focus(), 50);
  }

  $("#chQ").addEventListener("input", () => {
    clearTimeout(ch.timer);
    ch.timer = setTimeout(async () => {
      const q = $("#chQ").value.trim();
      if (!q) { $("#chRes").innerHTML = ""; return; }
      let r = await fetch("api/names?q=" + encodeURIComponent(q)).then(r => r.json()).catch(() => []);
      // 拍过的鸟种排最前（sort 是稳定排序，其余保持服务器的顺序：国内优先）
      const mine = new Set(D.species.map(sp => sp.sci));
      r = r.map((x, k) => [x, k]).sort((a, b) => (mine.has(b[0].sci) - mine.has(a[0].sci)) || a[1] - b[1]).map(a => a[0]);
      $("#chRes").innerHTML = r.length ? r.map(x => `<button class="ch-row" data-sci="${esc(x.sci)}">
        <b>${esc(x.zh || x.en)}</b>${mine.has(x.sci) ? `<span class="cn">拍过</span>` : x.china ? `<span class="cn">国内</span>` : ""}<span>${esc(x.en)} · <i>${esc(x.sci)}</i></span><span class="fam">${esc(x.family)}</span></button>`).join("")
        : `<div class="muted">名录里没找到，换个叫法试试（比如只输入一部分名字）</div>`;
    }, 200);
  });

  async function correct(items, action, sci = "", label = "") {
    try {
      const r = await post("api/correct", { items, action, sci });
      $("#chooser").hidden = true;
      if (action === "set" && label) {
        const rc = recent().filter(([s]) => s !== sci);
        rc.unshift([sci, label]);
        localStorage.setItem(recentKey, JSON.stringify(rc.slice(0, 8)));
      }
      toast({ set: `已改为 ${label}（${r.n} 只）`, confirm: "已确认", remove: "已删掉这条识别", reset: "已恢复 AI 结果" }[action]);
      await load();
    } catch (err) { toast("修改失败：" + err.message); }
  }

  $("#chooser").addEventListener("click", e => {
    if (e.target.id === "chooser" || e.target.closest(".close")) { $("#chooser").hidden = true; return; }
    const pick = e.target.closest("[data-sci]");
    if (pick) {
      const label = pick.querySelector("b") ? pick.querySelector("b").textContent : pick.textContent.replace(/\s*\d+%$/, "");
      return correct(ch.items, "set", pick.dataset.sci, label);
    }
  });
  $("#chConfirm").addEventListener("click", () => correct(ch.items, "confirm"));
  $("#chReset").addEventListener("click", () => correct(ch.items, "reset"));
  $("#chRemove").addEventListener("click", () => {
    if (ch.items.length > 1 && !confirm(`确定这 ${ch.items.length} 条都不是鸟、全部删掉？`)) return;
    correct(ch.items, "remove");
  });

  // ------------------------------------------------ start
  const start = (location.hash || "#guide").slice(1);
  load().then(() => setTab(["guide", "map", "places", "unsure"].includes(start) ? start : "guide"))
    .catch(e => { $("#sub").textContent = "加载失败：" + e; });
  setInterval(() => {
    if (document.visibilityState === "visible" && $("#modal").hidden && $("#lightbox").hidden
        && $("#picker").hidden && $("#chooser").hidden) load();
  }, 5 * 60 * 1000);
})();
