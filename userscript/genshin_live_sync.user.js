// ==UserScript==
// @name         Genshin Live Sync Map Companion (HoYoLAB)
// @namespace    https://localhost:8765/
// @version      1.0.0
// @description  Displays your live in-game position and facing direction on the Official HoYoLAB Interactive Map via local passive CV tracker.
// @match        https://act.hoyolab.com/ys/app/interactive-map/*
// @grant        none
// @run-at       document-idle
// ==/UserScript==

(function () {
  "use strict";

  const WS_URL = "ws://localhost:8765/ws/position";
  let ws = null;
  let followPlayer = true;
  let leafletMap = null;
  let playerMarkerEl = null;
  let routeSvgEl = null;
  let activeRoute = null;
  let lastPos = null;

  // Floating status HUD inside HoYoLAB
  const hud = document.createElement("div");
  hud.id = "gsync-hud";
  hud.style.cssText = [
    "position:fixed",
    "bottom:18px",
    "right:18px",
    "z-index:99999",
    "background:rgba(14,20,34,0.92)",
    "color:#eef2f9",
    "border:1px solid rgba(229,198,135,0.45)",
    "border-radius:999px",
    "padding:7px 14px",
    "font:600 12px/1.2 'Segoe UI',sans-serif",
    "display:flex",
    "align-items:center",
    "gap:9px",
    "box-shadow:0 8px 24px rgba(0,0,0,0.45)",
  ].join(";");
  hud.innerHTML = `
    <span id="gsync-dot" style="width:9px;height:9px;border-radius:50%;background:#7f8ca3;display:inline-block;"></span>
    <span id="gsync-state">Connecting...</span>
    <span id="gsync-xy" style="color:#9aa7bd;">(0, 0)</span>
    <button id="gsync-follow" style="background:rgba(58,211,193,0.25);color:#3ad3c1;border:1px solid #3ad3c1;border-radius:999px;padding:2px 8px;cursor:pointer;font-size:11px;">Follow: ON</button>
    <button id="gsync-sync-marks" style="background:rgba(56,189,248,0.22);color:#38bdf8;border:1px solid #38bdf8;border-radius:999px;padding:2px 8px;cursor:pointer;font-size:11px;">Sync Marks</button>
  `;
  document.body.appendChild(hud);

  const dotEl = document.getElementById("gsync-dot");
  const stateEl = document.getElementById("gsync-state");
  const xyEl = document.getElementById("gsync-xy");
  const followBtn = document.getElementById("gsync-follow");
  const syncMarksBtn = document.getElementById("gsync-sync-marks");

  followBtn.onclick = () => {
    followPlayer = !followPlayer;
    followBtn.textContent = followPlayer ? "Follow: ON" : "Follow: OFF";
    followBtn.style.opacity = followPlayer ? "1" : "0.6";
  };

  syncMarksBtn.onclick = async () => {
    try {
      const foundIds = [];
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i) || "";
        if (!k.toLowerCase().includes("ys_obc") && !k.toLowerCase().includes("map")) continue;
        try {
          const val = JSON.parse(localStorage.getItem(k) || "null");
          if (Array.isArray(val)) {
            val.forEach((v) => {
              const id = typeof v === "number" ? v : v && (v.id || v.point_id);
              if (Number.isInteger(id)) foundIds.push(id);
            });
          } else if (val && typeof val === "object") {
            Object.entries(val).forEach(([idKey, flag]) => {
              const num = Number(idKey);
              if (flag && Number.isInteger(num) && num > 10) foundIds.push(num);
            });
          }
        } catch (_e) {}
      }
      const res = await fetch("http://localhost:8765/api/sync/hoyolab", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ found_ids: Array.from(new Set(foundIds)), replace: false }),
      });
      const data = await res.json();
      syncMarksBtn.textContent = `Synced ${data.synced_count}`;
      setTimeout(() => { syncMarksBtn.textContent = "Sync Marks"; }, 2200);
    } catch (_err) {
      syncMarksBtn.textContent = "Sync Failed";
      setTimeout(() => { syncMarksBtn.textContent = "Sync Marks"; }, 2200);
    }
  };

  function findLeafletMapInstance() {
    if (leafletMap && typeof leafletMap.latLngToContainerPoint === "function") {
      return leafletMap;
    }
    const container = document.querySelector(".leaflet-container");
    if (!container) return null;

    // Search Vue 2 component instances attached to DOM elements
    const seen = new Set();
    function scanVue(vm) {
      if (!vm || seen.has(vm)) return null;
      seen.add(vm);
      for (const key of Object.keys(vm)) {
        if (key.startsWith("_")) continue;
        const val = vm[key];
        if (
          val &&
          typeof val === "object" &&
          typeof val.latLngToContainerPoint === "function" &&
          typeof val.panTo === "function"
        ) {
          return val;
        }
      }
      if (Array.isArray(vm.$children)) {
        for (const ch of vm.$children) {
          const hit = scanVue(ch);
          if (hit) return hit;
        }
      }
      return null;
    }

    let node = container;
    while (node) {
      if (node.__vue__) {
        const hit = scanVue(node.__vue__);
        if (hit) {
          leafletMap = hit;
          return hit;
        }
      }
      node = node.parentElement;
    }

    // Fallback: inspect Leaflet container own properties
    for (const k of Object.keys(container)) {
      const v = container[k];
      if (v && typeof v === "object" && typeof v.latLngToContainerPoint === "function") {
        leafletMap = v;
        return v;
      }
    }
    return null;
  }

  function ensureOverlayMarker() {
    if (playerMarkerEl && playerMarkerEl.isConnected) return playerMarkerEl;
    const container = document.querySelector(".leaflet-container");
    if (!container) return null;
    const el = document.createElement("div");
    el.id = "gsync-player-marker";
    el.style.cssText = [
      "position:absolute",
      "width:44px",
      "height:44px",
      "margin-left:-22px",
      "margin-top:-22px",
      "pointer-events:none",
      "z-index:800",
      "display:none",
    ].join(";");
    el.innerHTML = `
      <svg viewBox="0 0 64 64" width="44" height="44">
        <path d="M32 32 L12 6 A28 28 0 0 1 52 6 Z" fill="rgba(58,211,193,0.38)"/>
        <circle cx="32" cy="32" r="9" fill="#0d1320" stroke="#e5c687" stroke-width="2.5"/>
        <polygon points="32,16 39,35 32,31 25,35" fill="#e5c687"/>
      </svg>
    `;
    container.appendChild(el);
    playerMarkerEl = el;
    return el;
  }

  function ensureRouteSvg() {
    if (routeSvgEl && routeSvgEl.isConnected) return routeSvgEl;
    const container = document.querySelector(".leaflet-container");
    if (!container) return null;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.id = "gsync-blue-route";
    svg.style.cssText = "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:780;";
    container.appendChild(svg);
    routeSvgEl = svg;
    return svg;
  }

  function drawBlueRouteOnHoYoLAB() {
    const map = findLeafletMapInstance();
    const svg = ensureRouteSvg();
    if (!map || !svg) return;
    const stops = (activeRoute && activeRoute.stops) || [];
    if (stops.length === 0) {
      svg.innerHTML = "";
      return;
    }
    try {
      const pts = [];
      if (lastPos) {
        const p0 = map.latLngToContainerPoint([-(lastPos.hoyo_y || 0), lastPos.hoyo_x || 0]);
        pts.push(`${p0.x},${p0.y}`);
      }
      const circles = [];
      stops.forEach((s, i) => {
        const p = map.latLngToContainerPoint([-(s.y || 0), s.x || 0]);
        pts.push(`${p.x},${p.y}`);
        const r = i === 0 ? 7 : 5;
        const fill = i === 0 ? "#38bdf8" : "#0284c7";
        circles.push(`<circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${fill}" stroke="#ffffff" stroke-width="2"/>`);
      });
      const polyStr = pts.join(" ");
      svg.innerHTML = `
        <polyline points="${polyStr}" fill="none" stroke="rgba(0,119,255,0.35)" stroke-width="9" stroke-linejoin="round"/>
        <polyline points="${polyStr}" fill="none" stroke="#38bdf8" stroke-width="4" stroke-linejoin="round"/>
        ${circles.join("")}
      `;
    } catch (_e) {}
  }

  function renderPositionOnHoYoLAB(pos) {
    lastPos = pos;
    const found = Boolean(pos.found);
    dotEl.style.background = found ? "#37e08d" : "#f3b844";
    stateEl.textContent = pos.state || "IDLE";
    xyEl.textContent = `(${Math.round(pos.hoyo_x || 0)}, ${Math.round(pos.hoyo_y || 0)})`;

    const map = findLeafletMapInstance();
    const marker = ensureOverlayMarker();
    if (!map || !marker || !found) return;

    // HoYoLAB uses Leaflet CRS.Simple with [-y_pos, x_pos] (or [y_pos, x_pos] scaled)
    // Try standard [-hoyo_y, hoyo_x] LatLng used by HoYoLAB point_list
    const latLng = [-(pos.hoyo_y || 0), pos.hoyo_x || 0];
    try {
      if (followPlayer) {
        map.panTo(latLng, { animate: true, duration: 0.25 });
      }
      const pt = map.latLngToContainerPoint(latLng);
      marker.style.display = "block";
      marker.style.left = `${pt.x}px`;
      marker.style.top = `${pt.y}px`;
      marker.style.transform = `rotate(${pos.angle_deg || 0}deg)`;
      drawBlueRouteOnHoYoLAB();
    } catch (_err) {
      // Ignore transient map state during map switches
    }
  }

  function connect() {
    fetch("http://localhost:8765/api/route").then((r) => r.json()).then((r) => {
      activeRoute = r;
      drawBlueRouteOnHoYoLAB();
    }).catch(() => {});
    ws = new WebSocket(WS_URL);
    ws.onopen = () => {
      stateEl.textContent = "Connected";
      dotEl.style.background = "#3ad3c1";
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "route") {
          activeRoute = msg.route;
          drawBlueRouteOnHoYoLAB();
        } else {
          renderPositionOnHoYoLAB(msg);
        }
      } catch (_e) {}
    };
    ws.onclose = () => {
      stateEl.textContent = "Disconnected";
      dotEl.style.background = "#e45b67";
      setTimeout(connect, 2000);
    };
  }

  // Re-project marker & blue route smoothly whenever the user pans/zooms HoYoLAB
  setInterval(() => {
    if (lastPos && lastPos.found && leafletMap && playerMarkerEl) {
      try {
        const pt = leafletMap.latLngToContainerPoint([-(lastPos.hoyo_y || 0), lastPos.hoyo_x || 0]);
        playerMarkerEl.style.left = `${pt.x}px`;
        playerMarkerEl.style.top = `${pt.y}px`;
        drawBlueRouteOnHoYoLAB();
      } catch (_e) {}
    }
  }, 100);

  connect();
})();
