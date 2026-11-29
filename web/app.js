(() => {
  "use strict";

  const state = {
    meta: null,
    map: null,
    playerMarker: null,
    trailLine: null,
    trailPoints: [],
    followPlayer: true,
    showTrail: true,
    hideFound: true,
    selectedLabels: new Set([2, 3]), // Statue of The Seven & Teleport Waypoints by default
    labelsById: {},
    tree: [],
    foundIds: new Set(),
    pinLayerGroup: null,
    routeLayerGroup: null,
    activeRoute: null,
    lastPos: null,
  };

  const els = {
    sidebar: document.getElementById("sidebar"),
    sidebarToggle: document.getElementById("sidebarToggle"),
    closeSidebarBtn: document.getElementById("closeSidebarBtn"),
    statusDot: document.getElementById("statusDot"),
    statusText: document.getElementById("statusText"),
    coordsText: document.getElementById("coordsText"),
    confText: document.getElementById("confText"),
    followBtn: document.getElementById("followBtn"),
    centerBtn: document.getElementById("centerBtn"),
    startBtn: document.getElementById("startBtn"),
    stopBtn: document.getElementById("stopBtn"),
    relockBtn: document.getElementById("relockBtn"),
    quitAppBtn: document.getElementById("quitAppBtn"),
    windowBadge: document.getElementById("windowBadge"),
    trailToggle: document.getElementById("trailToggle"),
    clearTrailBtn: document.getElementById("clearTrailBtn"),
    initBanner: document.getElementById("initBanner"),
    initStageText: document.getElementById("initStageText"),
    initPctText: document.getElementById("initPctText"),
    initProgressBar: document.getElementById("initProgressBar"),
    categoryTree: document.getElementById("categoryTree"),
    pinSearch: document.getElementById("pinSearch"),
    hideFoundToggle: document.getElementById("hideFoundToggle"),
    foundCounter: document.getElementById("foundCounter"),
    visiblePinsCount: document.getElementById("visiblePinsCount"),
    lanUrlCode: document.getElementById("lanUrlCode"),
    radarLanCode: document.getElementById("radarLanCode"),
    routeStopsSelect: document.getElementById("routeStopsSelect"),
    routeModeSelect: document.getElementById("routeModeSelect"),
    skipFarmedToggle: document.getElementById("skipFarmedToggle"),
    useTeleportsToggle: document.getElementById("useTeleportsToggle"),
    groupLayersToggle: document.getElementById("groupLayersToggle"),
    routeSelectedBtn: document.getElementById("routeSelectedBtn"),
    routeChestsBtn: document.getElementById("routeChestsBtn"),
    routePrimoBtn: document.getElementById("routePrimoBtn"),
    clearRouteBtn: document.getElementById("clearRouteBtn"),
    routeSummaryRow: document.getElementById("routeSummaryRow"),
    routeSummaryText: document.getElementById("routeSummaryText"),
    markNextBtn: document.getElementById("markNextBtn"),
    calibModal: document.getElementById("calibModal"),
    calibOpenBtn: document.getElementById("calibOpenBtn"),
    calibCloseBtn: document.getElementById("calibCloseBtn"),
    minimapPreviewImg: document.getElementById("minimapPreviewImg"),
    refreshPreviewBtn: document.getElementById("refreshPreviewBtn"),
    calibSaveBtn: document.getElementById("calibSaveBtn"),
    calibResetBtn: document.getElementById("calibResetBtn"),
    rngX: document.getElementById("rngX"),
    rngY: document.getElementById("rngY"),
    rngSize: document.getElementById("rngSize"),
    rngFps: document.getElementById("rngFps"),
    rngSmooth: document.getElementById("rngSmooth"),
    chkAutoWin: document.getElementById("chkAutoWin"),
    valX: document.getElementById("valX"),
    valY: document.getElementById("valY"),
    valSize: document.getElementById("valSize"),
    valFps: document.getElementById("valFps"),
    valSmooth: document.getElementById("valSmooth"),
  };

  function hoyoToLatLng(hoyoX, hoyoY) {
    const [ox, oy] = state.meta.origin;
    const p0x = ox + hoyoX;
    const p0y = oy + hoyoY;
    return L.latLng(-p0y, p0x);
  }

  function createPlayerIcon(angleDeg) {
    const svg = `
      <div style="width:44px;height:44px;transform:rotate(${angleDeg}deg);transform-origin:center;">
        <svg viewBox="0 0 64 64" width="44" height="44">
          <defs>
            <linearGradient id="fovGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#3ad3c1" stop-opacity="0.05"/>
              <stop offset="100%" stop-color="#3ad3c1" stop-opacity="0.55"/>
            </linearGradient>
          </defs>
          <path d="M32 32 L12 6 A28 28 0 0 1 52 6 Z" fill="url(#fovGrad)"/>
          <circle cx="32" cy="32" r="9" fill="#0d1320" stroke="#e5c687" stroke-width="2.5"/>
          <polygon points="32,16 39,35 32,31 25,35" fill="#e5c687"/>
        </svg>
      </div>`;
    return L.divIcon({
      className: "player-div-icon",
      html: svg,
      iconSize: [44, 44],
      iconAnchor: [22, 22],
    });
  }

  function initMap(meta) {
    state.meta = meta;
    const [totW, totH] = meta.total_size;
    const bounds = L.latLngBounds(L.latLng(-totH, 0), L.latLng(0, totW));

    const map = L.map("map", {
      crs: L.CRS.Simple,
      minZoom: meta.min_zoom,
      maxZoom: meta.max_zoom,
      zoomSnap: 0.25,
      zoomDelta: 0.5,
      attributionControl: false,
      maxBounds: bounds,
      maxBoundsViscosity: 0.85,
      preferCanvas: true,
    });

    const TeyvatLayer = L.TileLayer.extend({
      getTileUrl(coords) {
        return `/api/tile/${coords.z}/${coords.x}/${coords.y}.webp`;
      },
    });

    new TeyvatLayer("", {
      tileSize: meta.tile_size || 256,
      minZoom: meta.min_zoom,
      maxZoom: meta.max_zoom,
      noWrap: true,
      bounds: bounds,
    }).addTo(map);

    map.setView(hoyoToLatLng(0, 0), -2);
    state.map = map;
    state.pinLayerGroup = L.layerGroup().addTo(map);
    state.routeLayerGroup = L.layerGroup().addTo(map);
    state.trailLine = L.polyline([], {
      color: "#3ad3c1",
      weight: 3,
      opacity: 0.75,
      dashArray: "6 6",
    }).addTo(map);

    state.playerMarker = L.marker(hoyoToLatLng(0, 0), {
      icon: createPlayerIcon(0),
      zIndexOffset: 1000,
    }).addTo(map);

    // Disable auto-follow if the user manually drags the map
    map.on("dragstart", () => {
      state.followPlayer = false;
      els.followBtn.classList.remove("active");
    });
  }

  function updatePosition(pos) {
    state.lastPos = pos;
    const st = (pos.state || "IDLE").toLowerCase();
    els.statusDot.className = `dot dot-${st}`;
    els.statusText.textContent = pos.state || "IDLE";
    els.coordsText.textContent = `X: ${Math.round(pos.hoyo_x || 0)}, Y: ${Math.round(pos.hoyo_y || 0)}`;
    els.confText.textContent = `${Math.round((pos.confidence || 0) * 100)}%`;

    if (!state.map || !state.playerMarker) return;
    const ll = hoyoToLatLng(pos.hoyo_x || 0, pos.hoyo_y || 0);
    state.playerMarker.setLatLng(ll);
    state.playerMarker.setIcon(createPlayerIcon(pos.angle_deg || 0));

    if (pos.found && state.showTrail) {
      const prev = state.trailPoints[state.trailPoints.length - 1];
      if (!prev || prev.distanceTo(ll) > 8) {
        if (prev && prev.distanceTo(ll) > 800) {
          state.trailPoints = [ll];
        } else {
          state.trailPoints.push(ll);
          if (state.trailPoints.length > 400) state.trailPoints.shift();
        }
        state.trailLine.setLatLngs(state.trailPoints);
      }
    }

    if (pos.found && state.followPlayer) {
      state.map.panTo(ll, { animate: true, duration: 0.05 });
    }
    if (state.activeRoute && state.activeRoute.stops && state.activeRoute.stops.length > 0 && state.routeGlowLine) {
      const pts = [ll, ...state.routeStopLLs];
      state.routeGlowLine.setLatLngs(pts);
      state.routeCoreLine.setLatLngs(pts);
      const first = state.activeRoute.stops[0];
      const distToFirst = Math.round(Math.hypot(first.x - (pos.hoyo_x || 0), first.y - (pos.hoyo_y || 0)));
      els.routeSummaryText.textContent = `${state.activeRoute.stops.length} stops • Next: ${first.label_name || "Pin"} (${distToFirst}m)`;
    }
    if (window.__gsync && window.__gsync.onPosition) {
      window.__gsync.onPosition(pos);
    }
  }

  function renderBlueRoute(route, fitBounds = false) {
    state.activeRoute = route;
    if (!state.routeLayerGroup) return;
    state.routeLayerGroup.clearLayers();
    state.routeGlowLine = null;
    state.routeCoreLine = null;
    state.routeStopLLs = [];

    const stops = (route && route.stops) || [];
    if (stops.length === 0) {
      els.routeSummaryRow.classList.add("hidden");
      return;
    }

    const playerX = state.lastPos ? state.lastPos.hoyo_x || 0 : route.start.x;
    const playerY = state.lastPos ? state.lastPos.hoyo_y || 0 : route.start.y;
    const playerLL = hoyoToLatLng(playerX, playerY);
    state.routeStopLLs = stops.map((s) => hoyoToLatLng(s.x, s.y));
    const allPoints = [playerLL, ...state.routeStopLLs];

    // Electric blue outer glow + crisp inner blue GPS line
    state.routeGlowLine = L.polyline(allPoints, {
      color: "#0077ff",
      weight: 9,
      opacity: 0.32,
      lineJoin: "round",
    }).addTo(state.routeLayerGroup);

    state.routeCoreLine = L.polyline(allPoints, {
      color: "#38bdf8",
      weight: 4,
      opacity: 0.95,
      lineJoin: "round",
    }).addTo(state.routeLayerGroup);

    stops.forEach((stop, idx) => {
      const isNext = idx === 0;
      const isTp = Boolean(stop.teleport);
      const badgeLabel = isTp ? "TP" : String(idx + 1);
      const icon = L.divIcon({
        className: "",
        html: `<div class="route-stop-badge ${isNext ? "next-stop" : ""} ${isTp ? "tp-stop" : ""}">${badgeLabel}</div>`,
        iconSize: isNext ? [26, 26] : [22, 22],
        iconAnchor: isNext ? [13, 13] : [11, 11],
      });
      const marker = L.marker(state.routeStopLLs[idx], { icon, zIndexOffset: isNext ? 900 : 700 });
      marker.bindPopup(() => {
        const div = document.createElement("div");
        div.className = "pin-popup";
        const layerBadge = stop.is_underground ? " [Cave]" : "";
        div.innerHTML = `
          <strong>#${idx + 1}: ${stop.label_name || "Target"}${layerBadge}</strong>
          <span class="muted">Distance: ${Math.round(stop.leg_distance || 0)} px</span>
          <button class="btn btn-primary btn-sm">${isTp ? "Arrived / Skip TP" : "Mark Collected"}</button>
        `;
        div.querySelector("button").onclick = () => markPinCollected(stop.id, true);
        return div;
      });
      marker.addTo(state.routeLayerGroup);
    });

    const first = stops[0];
    const distToFirst = Math.round(Math.hypot(first.x - playerX, first.y - playerY));
    els.routeSummaryRow.classList.remove("hidden");
    const primoTxt = route.estimated_primogems ? ` • ~${Math.round(route.estimated_primogems)}✦` : "";
    const tpTxt = route.teleport_count ? ` • ${route.teleport_count} TP` : "";
    els.routeSummaryText.textContent = `${stops.length} stops${primoTxt}${tpTxt} • Next: ${first.label_name || "Pin"} (${distToFirst}m)`;

    if (window.__gsync && window.__gsync.onRouteUpdate) {
      window.__gsync.onRouteUpdate(route);
    }

    if (fitBounds && allPoints.length > 1) {
      state.map.fitBounds(L.latLngBounds(allPoints).pad(0.18));
    }
  }

  async function markPinCollected(pinId, found) {
    const fRes = await fetch("/api/found_pins", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin_id: pinId, found }),
    });
    const fData = await fRes.json();
    state.foundIds = new Set(fData.found_ids || []);
    els.foundCounter.textContent = `Found: ${state.foundIds.size}`;
    if (fData.route) renderBlueRoute(fData.route, false);
    if (window.__gsync && window.__gsync.onSessionUpdate && fData.session) {
      window.__gsync.onSessionUpdate(fData.session);
    }
    state.map.closePopup();
    await loadVisiblePins();
  }

  function connectWebSocket() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/position`);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "route") {
          renderBlueRoute(msg.route, false);
        } else {
          updatePosition(msg);
        }
      } catch (e) {
        console.error(e);
      }
    };
    ws.onclose = () => {
      setTimeout(connectWebSocket, 1500);
    };
  }

  async function refreshStatus() {
    try {
      const res = await fetch("/api/status");
      const st = await res.json();
      if (st.running) {
        els.startBtn.classList.add("hidden");
        els.stopBtn.classList.remove("hidden");
      } else {
        els.startBtn.classList.remove("hidden");
        els.stopBtn.classList.add("hidden");
      }

      if (!st.ready) {
        els.initBanner.classList.remove("hidden");
        els.initStageText.textContent = st.init_stage || "Initializing...";
        const pct = Math.round((st.init_progress || 0) * 100);
        els.initPctText.textContent = `${pct}%`;
        els.initProgressBar.style.width = `${pct}%`;
      } else {
        els.initBanner.classList.add("hidden");
      }

      if (st.window) {
        els.windowBadge.textContent = `Game: ${st.window.width}×${st.window.height}`;
      } else {
        els.windowBadge.textContent = "Window: Standby";
      }

      if (st.lan_urls && st.lan_urls.length > 0) {
        els.lanUrlCode.textContent = st.lan_urls[0];
        if (els.radarLanCode) els.radarLanCode.textContent = `${st.lan_urls[0]}/radar`;
      } else {
        els.lanUrlCode.textContent = st.local_url;
        if (els.radarLanCode) els.radarLanCode.textContent = `${st.local_url}/radar`;
      }
    } catch (e) {
      console.error(e);
    }
  }

  async function loadCategoriesAndFound() {
    try {
      const [treeRes, foundRes] = await Promise.all([
        fetch("/api/label_tree"),
        fetch("/api/found_pins"),
      ]);
      const treeJson = await treeRes.json();
      const foundJson = await foundRes.json();
      state.tree = treeJson.tree || [];
      state.labelsById = treeJson.labels || {};
      state.foundIds = new Set(foundJson.found_ids || []);
      els.foundCounter.textContent = `Found: ${state.foundIds.size}`;
      renderCategoryTree();
      await loadVisiblePins();
    } catch (e) {
      console.error("Failed loading label tree:", e);
    }
  }

  function renderCategoryTree() {
    const q = els.pinSearch.value.trim().toLowerCase();
    els.categoryTree.innerHTML = "";

    for (const grp of state.tree) {
      const matchingChildren = (grp.children || []).filter(
        (ch) => !q || ch.name.toLowerCase().includes(q) || grp.name.toLowerCase().includes(q)
      );
      if (matchingChildren.length === 0) continue;

      const wrap = document.createElement("div");
      wrap.className = "cat-group";

      const hdr = document.createElement("div");
      hdr.className = "cat-group-hdr";
      hdr.innerHTML = `<span>${grp.name}</span><span class="muted">${matchingChildren.length}</span>`;

      const itemsDiv = document.createElement("div");
      itemsDiv.className = "cat-items";
      const startOpen = q.length > 0 || matchingChildren.some((c) => state.selectedLabels.has(c.id));
      if (!startOpen) itemsDiv.classList.add("hidden");

      hdr.onclick = () => itemsDiv.classList.toggle("hidden");

      for (const ch of matchingChildren) {
        const row = document.createElement("div");
        row.className = `cat-item ${state.selectedLabels.has(ch.id) ? "selected" : ""}`;
        row.innerHTML = `
          <div class="cat-left">
            ${ch.icon ? `<img src="${ch.icon}" loading="lazy" alt="" />` : ""}
            <span title="${ch.name}">${ch.name}</span>
          </div>
          <span class="muted">${ch.point_count}</span>
        `;
        row.onclick = async () => {
          if (state.selectedLabels.has(ch.id)) {
            state.selectedLabels.delete(ch.id);
          } else {
            state.selectedLabels.add(ch.id);
          }
          renderCategoryTree();
          await loadVisiblePins();
        };
        itemsDiv.appendChild(row);
      }

      wrap.appendChild(hdr);
      wrap.appendChild(itemsDiv);
      els.categoryTree.appendChild(wrap);
    }
  }

  async function loadVisiblePins() {
    if (!state.pinLayerGroup) return;
    state.pinLayerGroup.clearLayers();
    if (state.selectedLabels.size === 0) {
      els.visiblePinsCount.textContent = "0 shown";
      return;
    }

    const ids = Array.from(state.selectedLabels).join(",");
    const res = await fetch(`/api/pins?labels=${encodeURIComponent(ids)}`);
    const data = await res.json();
    let shown = 0;

    for (const pt of data.points || []) {
      const isFound = state.foundIds.has(pt.id);
      if (state.hideFound && isFound) continue;
      shown++;
      const lbl = state.labelsById[pt.l] || { name: "Pin" };
      const ll = hoyoToLatLng(pt.x, pt.y);

      const marker = L.circleMarker(ll, {
        radius: 6,
        color: isFound ? "#62708a" : "#e5c687",
        weight: 2,
        fillColor: isFound ? "#394458" : "#1f8f82",
        fillOpacity: isFound ? 0.45 : 0.9,
      });

      marker.bindPopup(() => {
        const div = document.createElement("div");
        div.className = "pin-popup";
        const collected = state.foundIds.has(pt.id);
        div.innerHTML = `
          <strong>${lbl.name}</strong>
          <span class="muted">ID: ${pt.id} (${Math.round(pt.x)}, ${Math.round(pt.y)})</span>
          <button class="btn btn-sm ${collected ? "btn-secondary" : "btn-primary"}">
            ${collected ? "Unmark Collected" : "Mark Collected"}
          </button>
        `;
        div.querySelector("button").onclick = async () => {
          const nextFound = !state.foundIds.has(pt.id);
          const fRes = await fetch("/api/found_pins", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pin_id: pt.id, found: nextFound }),
          });
          const fData = await fRes.json();
          state.foundIds = new Set(fData.found_ids || []);
          els.foundCounter.textContent = `Found: ${state.foundIds.size}`;
          mapCloseAndRefresh();
        };
        return div;
      });

      marker.addTo(state.pinLayerGroup);
    }

    els.visiblePinsCount.textContent = `${shown} shown`;
  }

  function mapCloseAndRefresh() {
    state.map.closePopup();
    loadVisiblePins();
  }

  function applyPreset(preset) {
    if (preset === "clear") {
      state.selectedLabels.clear();
    } else if (preset === "waypoints") {
      state.selectedLabels = new Set([2, 3, 154]);
    } else if (preset === "oculi") {
      const oculi = [];
      for (const grp of state.tree) {
        for (const ch of grp.children || []) {
          if (ch.name.toLowerCase().includes("culus")) oculi.push(ch.id);
        }
      }
      state.selectedLabels = new Set(oculi);
    } else if (preset === "chests") {
      const chests = [];
      for (const grp of state.tree) {
        const gname = (grp.name || "").toLowerCase();
        for (const ch of grp.children || []) {
          const cname = (ch.name || "").toLowerCase();
          if (gname === "chests" || (cname.includes("chest") && !cname.includes("mora"))) {
            chests.push(ch.id);
          }
        }
      }
      state.selectedLabels = new Set(chests);
    }
    renderCategoryTree();
    loadVisiblePins();
  }

  async function openCalibration() {
    const res = await fetch("/api/calibration");
    const cfg = await res.json();
    els.rngX.value = cfg.minimap_x;
    els.rngY.value = cfg.minimap_y;
    els.rngSize.value = cfg.minimap_size;
    els.rngFps.value = cfg.target_fps;
    els.rngSmooth.value = cfg.smoothing_alpha;
    els.chkAutoWin.checked = cfg.auto_window_detect;
    syncCalibLabels();
    refreshPreview();
    els.calibModal.classList.remove("hidden");
  }

  function syncCalibLabels() {
    els.valX.textContent = els.rngX.value;
    els.valY.textContent = els.rngY.value;
    els.valSize.textContent = els.rngSize.value;
    els.valFps.textContent = els.rngFps.value;
    els.valSmooth.textContent = els.rngSmooth.value;
  }

  function refreshPreview() {
    els.minimapPreviewImg.src = `/api/minimap_preview.jpg?t=${Date.now()}`;
  }

  async function saveCalibration() {
    await fetch("/api/calibration", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        minimap_x: Number(els.rngX.value),
        minimap_y: Number(els.rngY.value),
        minimap_size: Number(els.rngSize.value),
        target_fps: Number(els.rngFps.value),
        smoothing_alpha: Number(els.rngSmooth.value),
        auto_window_detect: els.chkAutoWin.checked,
      }),
    });
    refreshPreview();
  }

  function wireEvents() {
    els.sidebarToggle.onclick = () => els.sidebar.classList.toggle("collapsed");
    els.closeSidebarBtn.onclick = () => els.sidebar.classList.add("collapsed");

    els.followBtn.onclick = () => {
      state.followPlayer = !state.followPlayer;
      els.followBtn.classList.toggle("active", state.followPlayer);
    };

    els.centerBtn.onclick = () => {
      if (state.lastPos && state.map) {
        state.map.setView(
          hoyoToLatLng(state.lastPos.hoyo_x || 0, state.lastPos.hoyo_y || 0),
          Math.max(-1, state.map.getZoom())
        );
      }
    };

    els.startBtn.onclick = async () => {
      await fetch("/api/tracker/start", { method: "POST" });
      refreshStatus();
    };
    els.stopBtn.onclick = async () => {
      await fetch("/api/tracker/stop", { method: "POST" });
      refreshStatus();
    };
    els.relockBtn.onclick = () => fetch("/api/tracker/relock", { method: "POST" });
    if (els.quitAppBtn) {
      els.quitAppBtn.onclick = async () => {
        await fetch("/api/shutdown", { method: "POST" });
        els.statusText.textContent = "SHUT DOWN";
      };
    }

    els.trailToggle.onchange = () => {
      state.showTrail = els.trailToggle.checked;
      if (!state.showTrail && state.trailLine) {
        state.trailLine.setLatLngs([]);
      }
    };
    els.clearTrailBtn.onclick = () => {
      state.trailPoints = [];
      if (state.trailLine) state.trailLine.setLatLngs([]);
    };

    els.hideFoundToggle.onchange = () => {
      state.hideFound = els.hideFoundToggle.checked;
      loadVisiblePins();
    };
    els.pinSearch.oninput = renderCategoryTree;

    document.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.onclick = () => applyPreset(btn.getAttribute("data-preset"));
    });

    els.routeSelectedBtn.onclick = async () => {
      const labels = Array.from(state.selectedLabels);
      if (labels.length === 0) {
        alert("Select at least one pin category (e.g. Chests or Oculi) first.");
        return;
      }
      const res = await fetch("/api/route/compute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          labels,
          max_stops: Number(els.routeStopsSelect.value || 25),
          mode: els.routeModeSelect ? els.routeModeSelect.value : "value_per_min",
          skip_farmed_today: els.skipFarmedToggle ? els.skipFarmedToggle.checked : true,
          use_teleports: els.useTeleportsToggle ? els.useTeleportsToggle.checked : true,
          group_layers: els.groupLayersToggle ? els.groupLayersToggle.checked : true,
        }),
      });
      const route = await res.json();
      renderBlueRoute(route, true);
    };

    els.routeChestsBtn.onclick = async () => {
      if (els.routeModeSelect) els.routeModeSelect.value = "distance";
      const res = await fetch("/api/route/compute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          preset: "chests",
          max_stops: Number(els.routeStopsSelect.value || 25),
          mode: "distance",
          skip_farmed_today: els.skipFarmedToggle ? els.skipFarmedToggle.checked : true,
          use_teleports: els.useTeleportsToggle ? els.useTeleportsToggle.checked : true,
          group_layers: els.groupLayersToggle ? els.groupLayersToggle.checked : true,
        }),
      });
      const route = await res.json();
      renderBlueRoute(route, true);
    };

    if (els.routePrimoBtn) {
      els.routePrimoBtn.onclick = async () => {
        if (els.routeModeSelect) els.routeModeSelect.value = "value_per_min";
        const res = await fetch("/api/route/compute", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            preset: "chests",
            max_stops: Number(els.routeStopsSelect.value || 25),
            mode: "value_per_min",
            skip_farmed_today: els.skipFarmedToggle ? els.skipFarmedToggle.checked : true,
            use_teleports: els.useTeleportsToggle ? els.useTeleportsToggle.checked : true,
            group_layers: els.groupLayersToggle ? els.groupLayersToggle.checked : true,
          }),
        });
        const route = await res.json();
        renderBlueRoute(route, true);
      };
    }

    els.clearRouteBtn.onclick = async () => {
      const res = await fetch("/api/route/clear", { method: "POST" });
      const route = await res.json();
      renderBlueRoute(route, false);
      if (window.__gsync && window.__gsync.onRouteUpdate) {
        window.__gsync.onRouteUpdate(route);
      }
    };

    els.markNextBtn.onclick = async () => {
      if (state.activeRoute && state.activeRoute.stops && state.activeRoute.stops.length > 0) {
        await markPinCollected(state.activeRoute.stops[0].id, true);
      }
    };

    els.calibOpenBtn.onclick = openCalibration;
    els.calibCloseBtn.onclick = () => els.calibModal.classList.add("hidden");
    els.refreshPreviewBtn.onclick = refreshPreview;
    els.calibSaveBtn.onclick = saveCalibration;
    els.calibResetBtn.onclick = async () => {
      els.rngX.value = 62;
      els.rngY.value = 19;
      els.rngSize.value = 210;
      els.rngFps.value = 15;
      els.rngSmooth.value = 0.82;
      els.chkAutoWin.checked = true;
      syncCalibLabels();
      await saveCalibration();
    };
    [els.rngX, els.rngY, els.rngSize, els.rngFps, els.rngSmooth].forEach((el) => {
      el.oninput = syncCalibLabels;
    });
  }

  async function boot() {
    wireEvents();
    const metaRes = await fetch("/api/map_meta");
    const meta = await metaRes.json();
    initMap(meta);
    connectWebSocket();
    await refreshStatus();
    setInterval(refreshStatus, 2500);
    await loadCategoriesAndFound();
    const routeRes = await fetch("/api/route");
    renderBlueRoute(await routeRes.json(), false);
    window.__gsync = {
      state,
      hoyoToLatLng,
      renderBlueRoute,
      applyPreset,
      loadVisiblePins,
      openCalibration,
      refreshPreview,
      onPosition: null,
      onSessionUpdate: null,
      onRouteUpdate: null,
    };
  }

  boot();
})();
