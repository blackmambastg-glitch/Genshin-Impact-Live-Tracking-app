(() => {
  "use strict";

  const state = {
    meta: null,
    map: null,
    routeLayer: null,
    pinsLayer: null,
    activeRoute: null,
    lastPos: { hoyo_x: 0, hoyo_y: 0, angle_deg: 0, found: false, state: "IDLE" },
    displayPos: { hoyo_x: 0, hoyo_y: 0, angle_deg: 0, initialized: false },
    routeGlowLine: null,
    routeCoreLine: null,
    routeStopLatLngs: [],
    headingUp: false,
    tilted: true,
    circleMode: false,
    zoomLevel: -0.5,
    currentRotDeg: 0,
    currentArrowDeg: 0,
    lastRafTs: 0,
    routeMode: "value_per_min",
    cueMode: "beep",
    lastCuePinId: null,
    lastGuidePinId: null,
    guideCollapsed: false,
    audioCtx: null,
  };

  const els = {
    liveDot: document.getElementById("liveDot"),
    liveState: document.getElementById("liveState"),
    liveCoords: document.getElementById("liveCoords"),
    radarPerspective: document.getElementById("radarPerspective"),
    radarFrame: document.getElementById("radarFrame"),
    radarRotator: document.getElementById("radarRotator"),
    centerPlayer: document.getElementById("centerPlayer"),
    northRing: document.getElementById("northRing"),
    shapeBtn: document.getElementById("shapeBtn"),
    phoneUrlBtn: document.getElementById("phoneUrlBtn"),
    modeBtn: document.getElementById("modeBtn"),
    cueBtn: document.getElementById("cueBtn"),
    tiltBtn: document.getElementById("tiltBtn"),
    headingBtn: document.getElementById("headingBtn"),
    zoomInBtn: document.getElementById("zoomInBtn"),
    zoomOutBtn: document.getElementById("zoomOutBtn"),
    quitBtn: document.getElementById("quitBtn"),
    nextTargetName: document.getElementById("nextTargetName"),
    nextTargetMeta: document.getElementById("nextTargetMeta"),
    doneStopBtn: document.getElementById("doneStopBtn"),
    pathChestsBtn: document.getElementById("pathChestsBtn"),
    pathPrimoBtn: document.getElementById("pathPrimoBtn"),
    pathOculiBtn: document.getElementById("pathOculiBtn"),
    pathWaypointsBtn: document.getElementById("pathWaypointsBtn"),
    pathClearBtn: document.getElementById("pathClearBtn"),
    radarGuideCard: document.getElementById("radarGuideCard"),
    radarGuideImg: document.getElementById("radarGuideImg"),
    radarGuideTitle: document.getElementById("radarGuideTitle"),
    radarGuideText: document.getElementById("radarGuideText"),
    radarGuideToggle: document.getElementById("radarGuideToggle"),
  };

  function hoyoToLatLng(hx, hy) {
    const [ox, oy] = state.meta.origin;
    return L.latLng(-(oy + hy), ox + hx);
  }

  function initMap(meta) {
    state.meta = meta;
    const [totW, totH] = meta.total_size;
    const bounds = L.latLngBounds(L.latLng(-totH, 0), L.latLng(0, totW));

    const map = L.map("radarMap", {
      crs: L.CRS.Simple,
      minZoom: meta.min_zoom,
      maxZoom: meta.max_zoom,
      zoomSnap: 0.25,
      zoomControl: false,
      attributionControl: false,
      dragging: false,
      scrollWheelZoom: false,
      doubleClickZoom: false,
      touchZoom: false,
      keyboard: false,
      maxBounds: bounds,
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

    map.setView(hoyoToLatLng(0, 0), state.zoomLevel);
    state.map = map;
    state.routeLayer = L.layerGroup().addTo(map);
    state.pinsLayer = L.layerGroup().addTo(map);
  }

  function applyRotation(angleDeg) {
    if (state.headingUp) {
      const targetMap = -angleDeg;
      const dMap = ((targetMap - state.currentRotDeg + 540) % 360) - 180;
      state.currentRotDeg += dMap;
      els.radarRotator.style.transform = `translate(-50%, -50%) rotate(${state.currentRotDeg.toFixed(2)}deg)`;
      els.northRing.style.transform = `rotate(${state.currentRotDeg.toFixed(2)}deg)`;
      if (els.centerPlayer) {
        els.centerPlayer.style.transform = "translate(-50%, -50%) rotate(0deg)";
      }
    } else {
      // Keep map North-Up fixed; rotate ONLY the player arrow smoothly
      if (state.currentRotDeg !== 0) {
        state.currentRotDeg = 0;
        els.radarRotator.style.transform = "translate(-50%, -50%) rotate(0deg)";
        els.northRing.style.transform = "rotate(0deg)";
      }
      const dArr = ((angleDeg - state.currentArrowDeg + 540) % 360) - 180;
      state.currentArrowDeg += dArr;
      if (els.centerPlayer) {
        els.centerPlayer.style.transform = `translate(-50%, -50%) rotate(${state.currentArrowDeg.toFixed(2)}deg)`;
      }
    }
  }

  function playProximityCue(labelName) {
    if (state.cueMode === "off") return;
    if (state.cueMode === "voice" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(`Near ${labelName || "target"}`);
      u.rate = 1.1;
      window.speechSynthesis.speak(u);
      return;
    }
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!state.audioCtx) state.audioCtx = new Ctx();
      const ctx = state.audioCtx;
      if (ctx.state === "suspended") ctx.resume();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(660, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(880, ctx.currentTime + 0.12);
      gain.gain.setValueAtTime(0.08, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.24);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.25);
    } catch (_e) {}
  }

  function updateRouteStartOnly(hx, hy) {
    if (!state.activeRoute || !state.routeStopLatLngs.length || !state.routeGlowLine) return;
    const pts = [hoyoToLatLng(hx, hy), ...state.routeStopLatLngs];
    state.routeGlowLine.setLatLngs(pts);
    state.routeCoreLine.setLatLngs(pts);
    const first = state.activeRoute.stops[0];
    const dist = Math.round(Math.hypot(first.x - hx, first.y - hy));
    els.nextTargetName.textContent = `#1 ${first.label_name || "Target"} (${dist}m)`;
    if (dist <= 32 && state.lastPos.found && state.lastCuePinId !== first.id) {
      state.lastCuePinId = first.id;
      playProximityCue(first.label_name);
    }
  }

  async function refreshRadarGuide(stops) {
    if (!els.radarGuideCard) return;
    if (!stops || stops.length === 0) {
      state.lastGuidePinId = null;
      els.radarGuideCard.classList.add("hidden");
      return;
    }
    const first = stops[0];
    if (state.lastGuidePinId === first.id) return;
    state.lastGuidePinId = first.id;
    try {
      const r = await fetch(`/api/pin/${first.id}/guide`);
      const g = await r.json();
      const ug = first.is_underground ? " [Underground]" : "";
      els.radarGuideTitle.textContent = `#1 ${first.label_name || g.label_name || "Target"}${ug}`;
      els.radarGuideText.textContent = g.hint || "Follow the blue GPS line.";
      if (g.img && !state.guideCollapsed) {
        els.radarGuideImg.src = g.img;
        els.radarGuideImg.classList.remove("hidden");
      } else {
        els.radarGuideImg.classList.add("hidden");
      }
      els.radarGuideCard.classList.remove("hidden");
    } catch (_e) {
      els.radarGuideCard.classList.add("hidden");
    }
  }

  function renderPosition(pos) {
    state.lastPos = pos;
    const ok = Boolean(pos.found || pos.state === "SIMULATED");
    els.liveDot.className = `live-dot ${ok ? "ok" : ""}`;
    els.liveState.textContent = pos.state || "IDLE";
    els.liveCoords.textContent = `${Math.round(pos.hoyo_x || 0)}, ${Math.round(pos.hoyo_y || 0)}`;

    const tx = pos.hoyo_x || 0;
    const ty = pos.hoyo_y || 0;
    const ta = pos.angle_deg || 0;
    const jump = Math.hypot(tx - state.displayPos.hoyo_x, ty - state.displayPos.hoyo_y);
    if (!state.displayPos.initialized || jump > 220) {
      state.displayPos.hoyo_x = tx;
      state.displayPos.hoyo_y = ty;
      state.displayPos.angle_deg = ta;
      state.displayPos.initialized = true;
      if (state.map) {
        state.map.setView(hoyoToLatLng(tx, ty), state.zoomLevel, { animate: false });
        applyRotation(ta);
        updateRouteStartOnly(tx, ty);
      }
    }
  }

  function animationTick(ts) {
    requestAnimationFrame(animationTick);
    if (!state.map || !state.displayPos.initialized) return;
    const dt = state.lastRafTs ? Math.min(0.1, (ts - state.lastRafTs) / 1000) : 0.016;
    state.lastRafTs = ts;

    const tx = state.lastPos.hoyo_x || 0;
    const ty = state.lastPos.hoyo_y || 0;
    const ta = state.lastPos.angle_deg || 0;

    const dx = tx - state.displayPos.hoyo_x;
    const dy = ty - state.displayPos.hoyo_y;
    const dAng = ((ta - state.displayPos.angle_deg + 540) % 360) - 180;

    if (Math.abs(dx) < 0.05 && Math.abs(dy) < 0.05 && Math.abs(dAng) < 0.1) return;

    const k = 1.0 - Math.exp(-dt * 18.0);
    state.displayPos.hoyo_x += dx * k;
    state.displayPos.hoyo_y += dy * k;
    state.displayPos.angle_deg = (state.displayPos.angle_deg + dAng * k + 360) % 360;

    state.map.setView(
      hoyoToLatLng(state.displayPos.hoyo_x, state.displayPos.hoyo_y),
      state.zoomLevel,
      { animate: false }
    );
    applyRotation(state.displayPos.angle_deg);
    updateRouteStartOnly(state.displayPos.hoyo_x, state.displayPos.hoyo_y);
  }

  function renderRoute(route) {
    state.activeRoute = route;
    if (!state.routeLayer) return;
    state.routeLayer.clearLayers();
    state.routeGlowLine = null;
    state.routeCoreLine = null;
    state.routeStopLatLngs = [];

    const stops = (route && route.stops) || [];
    refreshRadarGuide(stops);
    if (stops.length === 0) {
      els.nextTargetName.textContent = "No active path";
      els.nextTargetMeta.textContent = "Tap All Chests or Primo Path below to start";
      els.doneStopBtn.classList.add("hidden");
      return;
    }

    const px = state.displayPos.initialized ? state.displayPos.hoyo_x : (state.lastPos.hoyo_x || 0);
    const py = state.displayPos.initialized ? state.displayPos.hoyo_y : (state.lastPos.hoyo_y || 0);
    state.routeStopLatLngs = stops.map((s) => hoyoToLatLng(s.x, s.y));
    const allPts = [hoyoToLatLng(px, py), ...state.routeStopLatLngs];

    state.routeGlowLine = L.polyline(allPts, { color: "#0066ff", weight: 10, opacity: 0.35 }).addTo(state.routeLayer);
    state.routeCoreLine = L.polyline(allPts, { color: "#38bdf8", weight: 4.5, opacity: 0.98 }).addTo(state.routeLayer);

    stops.forEach((s, idx) => {
      const isFirst = idx === 0;
      const isTp = Boolean(s.teleport);
      const icon = L.divIcon({
        className: "",
        html: `<div class="radar-stop-dot ${isFirst ? "first" : ""} ${isTp ? "tp" : ""}">${isTp ? "TP" : idx + 1}</div>`,
        iconSize: isFirst ? [24, 24] : [20, 20],
        iconAnchor: isFirst ? [12, 12] : [10, 10],
      });
      L.marker(state.routeStopLatLngs[idx], { icon }).addTo(state.routeLayer);
    });

    const first = stops[0];
    const dist = Math.round(Math.hypot(first.x - px, first.y - py));
    els.nextTargetName.textContent = `#1 ${first.label_name || "Target"} (${dist}m)`;
    const primoStr = route.estimated_primogems ? ` • ~${Math.round(route.estimated_primogems)}✦` : "";
    els.nextTargetMeta.textContent = `${stops.length} stops${primoStr} • Total ${Math.round(route.total_distance || 0)}m`;
    els.doneStopBtn.classList.remove("hidden");
  }

  async function computePreset(preset, modeOverride = null) {
    const mode = modeOverride || state.routeMode;
    const res = await fetch("/api/route/compute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset, max_stops: 25, mode, use_teleports: true, group_layers: true }),
    });
    renderRoute(await res.json());
  }

  function connectWS() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws/position`);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "route") {
          renderRoute(msg.route);
        } else {
          renderPosition(msg);
        }
      } catch (_e) {}
    };
    ws.onclose = () => setTimeout(connectWS, 1500);
  }

  function wireControls() {
    if (els.modeBtn) {
      els.modeBtn.onclick = () => {
        state.routeMode = state.routeMode === "value_per_min" ? "distance" : "value_per_min";
        els.modeBtn.textContent = state.routeMode === "value_per_min" ? "Primo/Min" : "Shortest";
      };
    }

    if (els.cueBtn) {
      els.cueBtn.onclick = () => {
        const modes = ["beep", "voice", "off"];
        state.cueMode = modes[(modes.indexOf(state.cueMode) + 1) % modes.length];
        const label = state.cueMode === "beep" ? "Cue: Beep" : state.cueMode === "voice" ? "Cue: Voice" : "Cue: Off";
        els.cueBtn.textContent = label;
        els.cueBtn.classList.toggle("active", state.cueMode !== "off");
      };
    }

    els.shapeBtn.onclick = () => {
      state.circleMode = !state.circleMode;
      els.radarFrame.classList.toggle("circle-mode", state.circleMode);
      els.radarFrame.classList.toggle("rect-mode", !state.circleMode);
      els.shapeBtn.textContent = state.circleMode ? "Circle HUD" : "Wide HUD";
      setTimeout(() => state.map && state.map.invalidateSize(), 50);
    };

    els.tiltBtn.onclick = () => {
      state.tilted = !state.tilted;
      els.radarPerspective.classList.toggle("tilted", state.tilted);
      els.tiltBtn.classList.toggle("active", state.tilted);
    };

    els.headingBtn.onclick = () => {
      state.headingUp = !state.headingUp;
      els.headingBtn.classList.toggle("active", state.headingUp);
      applyRotation(state.lastPos.angle_deg || 0);
    };

    els.zoomInBtn.onclick = () => {
      state.zoomLevel = Math.min(state.meta.max_zoom, state.zoomLevel + 0.5);
      if (state.map) state.map.setZoom(state.zoomLevel);
    };
    els.zoomOutBtn.onclick = () => {
      state.zoomLevel = Math.max(state.meta.min_zoom, state.zoomLevel - 0.5);
      if (state.map) state.map.setZoom(state.zoomLevel);
    };

    if (els.quitBtn) {
      els.quitBtn.onclick = async () => {
        await fetch("/api/shutdown", { method: "POST" });
        els.liveState.textContent = "STOPPED";
        els.liveDot.className = "live-dot";
      };
    }

    els.pathChestsBtn.onclick = () => computePreset("chests", "distance");
    if (els.pathPrimoBtn) {
      els.pathPrimoBtn.onclick = () => computePreset("chests", "value_per_min");
    }
    els.pathOculiBtn.onclick = () => computePreset("oculi");
    els.pathWaypointsBtn.onclick = () => computePreset("waypoints");
    if (els.radarGuideToggle) {
      els.radarGuideToggle.onclick = () => {
        state.guideCollapsed = !state.guideCollapsed;
        els.radarGuideText.classList.toggle("hidden", state.guideCollapsed);
        if (els.radarGuideImg && els.radarGuideImg.src) {
          els.radarGuideImg.classList.toggle("hidden", state.guideCollapsed);
        }
        els.radarGuideToggle.textContent = state.guideCollapsed ? "Show" : "Hide";
      };
    }
    els.pathClearBtn.onclick = async () => {
      const r = await fetch("/api/route/clear", { method: "POST" });
      renderRoute(await r.json());
    };

    els.doneStopBtn.onclick = async () => {
      if (!state.activeRoute || !state.activeRoute.stops || state.activeRoute.stops.length === 0) return;
      const pinId = state.activeRoute.stops[0].id;
      const r = await fetch("/api/found_pins", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin_id: pinId, found: true }),
      });
      const data = await r.json();
      if (data.route) renderRoute(data.route);
    };
  }

  async function boot() {
    wireControls();
    const [metaRes, statusRes, routeRes] = await Promise.all([
      fetch("/api/map_meta"),
      fetch("/api/status"),
      fetch("/api/route"),
    ]);
    initMap(await metaRes.json());
    const st = await statusRes.json();
    if (st.lan_urls && st.lan_urls.length > 0 && els.phoneUrlBtn) {
      const mobileUrl = `${st.lan_urls[0]}/radar`;
      els.phoneUrlBtn.textContent = `Phone: ${mobileUrl.replace("http://", "")}`;
      els.phoneUrlBtn.classList.remove("hidden");
      els.phoneUrlBtn.onclick = async () => {
        try {
          await navigator.clipboard.writeText(mobileUrl);
          const orig = els.phoneUrlBtn.textContent;
          els.phoneUrlBtn.textContent = "Copied!";
          setTimeout(() => { els.phoneUrlBtn.textContent = orig; }, 1400);
        } catch (_e) {}
      };
    }
    if (st.position) renderPosition(st.position);
    renderRoute(await routeRes.json());
    connectWS();
    requestAnimationFrame(animationTick);
  }

  boot();
})();
