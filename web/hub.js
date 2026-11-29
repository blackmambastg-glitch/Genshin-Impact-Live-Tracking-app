(() => {
  "use strict";

  const hubState = {
    planner: null,
    deadZones: [],
    deadZoneLayer: null,
    heatmapLayer: null,
    lastPingPinId: null,
    lastGuidePinId: null,
    audioCtx: null,
  };

  function fmtDuration(sec) {
    const s = Math.max(0, Math.floor(sec));
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    if (d > 0) return `${d}d ${h}h`;
    if (h > 0) return `${h}h ${m}m`;
    return `${m}m`;
  }

  function playCue(labelName) {
    const sel = document.getElementById("audioCueSelect");
    const mode = sel ? sel.value : "off";
    if (mode === "off") return;
    if (mode === "voice" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(`Near ${labelName || "target"}`);
      u.rate = 1.1;
      u.volume = 0.7;
      window.speechSynthesis.speak(u);
      return;
    }
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!hubState.audioCtx) hubState.audioCtx = new Ctx();
      const ctx = hubState.audioCtx;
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

  function wireTabs() {
    const tabs = document.querySelectorAll(".hub-tab");
    const panes = document.querySelectorAll(".tab-pane");
    tabs.forEach((btn) => {
      btn.onclick = () => {
        const target = btn.getAttribute("data-tab");
        tabs.forEach((b) => b.classList.toggle("active", b === btn));
        panes.forEach((p) => p.classList.toggle("hidden", p.id !== target));
        if (target === "tabRegions") loadRegionsDashboard();
        if (target === "tabChecklist" || target === "tabPlanner") loadPlanner();
      };
    });
  }

  async function loadSessionStats() {
    try {
      const r = await fetch("/api/session");
      renderSessionStats(await r.json());
    } catch (_e) {}
  }

  function renderSessionStats(s) {
    const el = document.getElementById("sessionStatsBar");
    if (!el || !s) return;
    el.textContent = `${s.pins_collected} pins • ~${Math.round(s.primogems_earned)} Primos • ${Math.round(s.primogems_per_hour)}/hr`;
  }

  // --- Dead Zones ---
  async function loadDeadZones() {
    const r = await fetch("/api/dead_zones");
    const data = await r.json();
    renderDeadZones(data.dead_zones || []);
  }

  function renderDeadZones(zones) {
    hubState.deadZones = zones;
    const g = window.__gsync;
    if (g && g.state && g.state.map) {
      if (!hubState.deadZoneLayer) {
        hubState.deadZoneLayer = L.layerGroup().addTo(g.state.map);
      }
      hubState.deadZoneLayer.clearLayers();
      zones.forEach((dz) => {
        L.circle(g.hoyoToLatLng(dz.x, dz.y), {
          radius: dz.radius,
          color: "#f472b6",
          weight: 1.5,
          dashArray: "4 4",
          fillColor: "#f472b6",
          fillOpacity: 0.10,
        })
          .bindTooltip(`Cleared: ${dz.name}`)
          .addTo(hubState.deadZoneLayer);
      });
    }

    const list = document.getElementById("deadZonesList");
    if (!list) return;
    list.innerHTML = "";
    zones.forEach((dz) => {
      const row = document.createElement("div");
      row.className = "hub-row";
      row.innerHTML = `<span>${dz.name} (r=${Math.round(dz.radius)})</span>`;
      const del = document.createElement("button");
      del.className = "link-btn";
      del.textContent = "Remove";
      del.onclick = async () => {
        const res = await fetch(`/api/dead_zones/${dz.id}`, { method: "DELETE" });
        renderDeadZones((await res.json()).dead_zones || []);
      };
      row.appendChild(del);
      list.appendChild(row);
    });
  }

  // --- Regions Primogem Dashboard ---
  const REGION_COORDS = {
    Mondstadt: [450, 200],
    Liyue: [-1200, 1700],
    Inazuma: [2200, 6200],
    Sumeru: [-4800, 3200],
    Fontaine: [-4600, -900],
    Natlan: [-11500, 2800],
    "Nod-Krai": [-10500, -1600],
    Snezhnaya: [-5800, -6800],
  };

  async function loadRegionsDashboard() {
    const box = document.getElementById("regionsDashboard");
    const totalEl = document.getElementById("totalRemainingBadge");
    if (!box) return;
    const res = await fetch("/api/regions/dashboard");
    const data = await res.json();
    if (totalEl) {
      totalEl.textContent = `Total Remaining: ~${data.total_primogems_remaining.toLocaleString()} Primos`;
    }
    box.innerHTML = "";
    (data.regions || []).forEach((reg) => {
      const row = document.createElement("div");
      row.className = "hub-row";
      row.innerHTML = `
        <div class="hub-row-col">
          <strong>${reg.region} (~${reg.primogems_remaining} Primos)</strong>
          <span class="muted">Chests: ${reg.chests_remaining} • Oculi: ${reg.oculi_remaining} • WP: ${reg.waypoints_remaining}</span>
        </div>
      `;
      const goBtn = document.createElement("button");
      goBtn.className = "btn btn-blue btn-sm";
      goBtn.textContent = "Farm";
      goBtn.onclick = async () => {
        const coords = REGION_COORDS[reg.region] || [0, 0];
        const g = window.__gsync;
        if (g && g.state && g.state.map) {
          g.state.map.setView(g.hoyoToLatLng(coords[0], coords[1]), -1);
          const rr = await fetch("/api/route/compute", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              preset: "chests",
              mode: "value_per_min",
              start_x: coords[0],
              start_y: coords[1],
              max_stops: 25,
            }),
          });
          g.renderBlueRoute(await rr.json(), true);
          document.querySelector('[data-tab="tabMap"]').click();
        }
      };
      row.appendChild(goBtn);
      box.appendChild(row);
    });
  }

  // --- Planner, Checklists, Timers, Achievements ---
  async function loadPlanner() {
    const res = await fetch("/api/planner");
    hubState.planner = await res.json();
    renderPlanner(hubState.planner);
  }

  async function savePlanner(stateObj) {
    const res = await fetch("/api/planner", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(stateObj),
    });
    hubState.planner = await res.json();
    renderPlanner(hubState.planner);
  }

  function renderChecklistContainer(containerId, items, keyName) {
    const el = document.getElementById(containerId);
    if (!el) return;
    el.innerHTML = "";
    items.forEach((item) => {
      const row = document.createElement("label");
      row.className = "hub-row";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = Boolean(item.done);
      chk.onchange = () => {
        item.done = chk.checked;
        savePlanner(hubState.planner);
      };
      const span = document.createElement("span");
      span.style.flex = "1";
      span.textContent = item.name;
      const badge = document.createElement("span");
      badge.className = "muted";
      badge.textContent = item.primo ? `+${item.primo}` : "";
      row.append(chk, span, badge);
      el.appendChild(row);
    });
  }

  function renderPlanner(st) {
    if (!st) return;
    const srvSel = document.getElementById("serverSelect");
    if (srvSel) srvSel.value = st.server || "Asia";

    // Reset timers
    const rBox = document.getElementById("resetTimersBox");
    if (rBox && st.resets) {
      rBox.innerHTML = `
        <div class="hub-row"><span>Daily Reset</span><strong>${fmtDuration(st.resets.daily_seconds)}</strong></div>
        <div class="hub-row"><span>Weekly Reset</span><strong>${fmtDuration(st.resets.weekly_seconds)}</strong></div>
        <div class="hub-row"><span>Spiral Abyss</span><strong>${fmtDuration(st.resets.abyss_seconds)}</strong></div>
        <div class="hub-row"><span>Imaginarium Theater</span><strong>${fmtDuration(st.resets.theater_seconds)}</strong></div>
      `;
    }

    // Resin & Realm timers
    if (st.live_timers) {
      document.getElementById("resinLiveText").textContent = `${st.live_timers.resin_now}/200`;
      document.getElementById("resinCapText").textContent =
        st.live_timers.resin_cap_seconds > 0 ? `full in ${fmtDuration(st.live_timers.resin_cap_seconds)}` : "FULL";
      document.getElementById("realmLiveText").textContent = `${st.live_timers.realm_now}/2400`;
      document.getElementById("realmCapText").textContent =
        st.live_timers.realm_cap_seconds > 0 ? `full in ${fmtDuration(st.live_timers.realm_cap_seconds)}` : "FULL";
    }

    renderChecklistContainer("dailyTasksList", st.daily_tasks || [], "daily_tasks");
    renderChecklistContainer("weeklyTasksList", st.weekly_tasks || [], "weekly_tasks");
    renderChecklistContainer("endgameTasksList", st.endgame_tasks || [], "endgame_tasks");
    renderChecklistContainer("patchChecklist", st.patch_checklist || [], "patch_checklist");

    // Wish & Patch summary
    const wp = st.wish_planner || {};
    document.getElementById("wpPrimos").value = wp.current_primogems || 0;
    document.getElementById("wpFates").value = wp.intertwined_fates || 0;
    document.getElementById("wpPity").value = wp.pity || 0;
    document.getElementById("wpDays").value = wp.days_until_banner ?? 21;
    document.getElementById("wpWelkin").checked = Boolean(wp.welkin_active);
    document.getElementById("wpBp").checked = Boolean(wp.bp_active);

    const proj = st.projection || {};
    document.getElementById("wishSummaryCard").innerHTML = `
      <div><strong>Collectable Before Banner:</strong> ~${(proj.remaining_before_banner || 0).toLocaleString()} Primos</div>
      <div class="muted">Dailies/Welkin: +${proj.daily_and_welkin_primos || 0} • Patch Checklist Left: +${proj.checklist_remaining_primos || 0} • Codes: +${proj.unredeemed_code_primos || 0}</div>
      <div><strong>Total Projected Wishes:</strong> <span style="color:#38bdf8;font-weight:700;">${proj.projected_pulls || 0} pulls</span> (${proj.total_primogem_equiv || 0} equiv)</div>
    `;

    // Events & Codes
    const evList = document.getElementById("eventsList");
    evList.innerHTML = "";
    (st.events || []).forEach((ev) => {
      const row = document.createElement("label");
      row.className = "hub-row";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = Boolean(ev.done);
      chk.onchange = () => { ev.done = chk.checked; savePlanner(hubState.planner); };
      row.append(chk);
      const info = document.createElement("span");
      info.style.flex = "1";
      info.textContent = `${ev.name} (ends ${ev.end_date})`;
      const pr = document.createElement("span");
      pr.className = "muted";
      pr.textContent = `+${ev.primo}`;
      row.append(info, pr);
      evList.appendChild(row);
    });

    const cdList = document.getElementById("codesList");
    cdList.innerHTML = "";
    (st.codes || []).forEach((cd) => {
      const row = document.createElement("label");
      row.className = "hub-row";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = Boolean(cd.redeemed);
      chk.onchange = () => { cd.redeemed = chk.checked; savePlanner(hubState.planner); };
      const txt = document.createElement("span");
      txt.style.flex = "1";
      txt.innerHTML = `<code>${cd.code}</code> (${cd.notes || "Code"})`;
      const pr = document.createElement("span");
      pr.className = "muted";
      pr.textContent = `+${cd.primo}`;
      row.append(chk, txt, pr);
      cdList.appendChild(row);
    });

    // Achievements
    const filterVal = document.getElementById("achFilter").value;
    const achBox = document.getElementById("achievementsList");
    achBox.innerHTML = "";
    (st.achievements || [])
      .filter((a) => filterVal === "all" || (filterVal === "easy" && a.easy) || (filterVal === "missable" && a.missable))
      .forEach((a) => {
        const row = document.createElement("div");
        row.className = "hub-row";
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = Boolean(a.done);
        chk.onchange = () => { a.done = chk.checked; savePlanner(hubState.planner); };
        const col = document.createElement("div");
        col.className = "hub-row-col";
        col.style.flex = "1";
        const tag = a.missable ? `<span class="tag-missable">[MISSABLE]</span>` : a.easy ? `<span class="tag-easy">[EASY]</span>` : "";
        col.innerHTML = `<strong>${a.title} ${tag}</strong><span class="muted">${a.hint} (+${a.primo})</span>`;
        const go = document.createElement("button");
        go.className = "btn btn-secondary btn-sm";
        go.textContent = "Go";
        go.onclick = () => {
          const g = window.__gsync;
          if (g && g.state && g.state.map) {
            g.state.map.setView(g.hoyoToLatLng(a.x, a.y), -1);
          }
        };
        row.append(chk, col, go);
        achBox.appendChild(row);
      });
  }

  function wireHubEvents() {
    document.getElementById("resetSessionBtn").onclick = async () => {
      const r = await fetch("/api/session/reset", { method: "POST" });
      renderSessionStats(await r.json());
    };

    document.getElementById("addDeadZoneBtn").onclick = async () => {
      const g = window.__gsync;
      if (!g) return;
      const pos = g.state.lastPos;
      const center = pos && pos.found ? { x: pos.hoyo_x, y: pos.hoyo_y } : (() => {
        const ll = g.state.map.getCenter();
        const [ox, oy] = g.state.meta.origin;
        return { x: ll.lng - ox, y: -ll.lat - oy };
      })();
      const name = prompt("Name this cleared dead zone:", "Cleared Area") || "Cleared Area";
      const r = await fetch("/api/dead_zones", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, x: center.x, y: center.y, radius: 220 }),
      });
      renderDeadZones((await r.json()).dead_zones || []);
    };

    document.getElementById("exportBackupBtn").onclick = () => {
      window.open("/api/backup/export", "_blank");
    };
    document.getElementById("importBackupBtn").onclick = () => {
      document.getElementById("importFileInput").click();
    };
    document.getElementById("importFileInput").onchange = async (ev) => {
      const file = ev.target.files[0];
      if (!file) return;
      const json = JSON.parse(await file.text());
      await fetch("/api/backup/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(json),
      });
      await loadDeadZones();
      await loadPlanner();
      if (window.__gsync) await window.__gsync.loadVisiblePins();
    };

    document.getElementById("refreshRegionsBtn").onclick = loadRegionsDashboard;
    document.getElementById("serverSelect").onchange = (ev) => {
      if (!hubState.planner) return;
      hubState.planner.server = ev.target.value;
      savePlanner(hubState.planner);
    };

    document.getElementById("setResinBtn").onclick = () => {
      if (!hubState.planner) return;
      hubState.planner.timers.resin_val = Number(document.getElementById("resinInput").value || 0);
      hubState.planner.timers.resin_updated_ts = Date.now() / 1000;
      savePlanner(hubState.planner);
    };
    document.getElementById("setRealmBtn").onclick = () => {
      if (!hubState.planner) return;
      hubState.planner.timers.realm_val = Number(document.getElementById("realmInput").value || 0);
      hubState.planner.timers.realm_updated_ts = Date.now() / 1000;
      savePlanner(hubState.planner);
    };

    document.getElementById("saveWishBtn").onclick = () => {
      if (!hubState.planner) return;
      hubState.planner.wish_planner = {
        ...hubState.planner.wish_planner,
        current_primogems: Number(document.getElementById("wpPrimos").value || 0),
        intertwined_fates: Number(document.getElementById("wpFates").value || 0),
        pity: Number(document.getElementById("wpPity").value || 0),
        days_until_banner: Number(document.getElementById("wpDays").value || 0),
        welkin_active: document.getElementById("wpWelkin").checked,
        bp_active: document.getElementById("wpBp").checked,
      };
      savePlanner(hubState.planner);
    };

    document.getElementById("addCodeBtn").onclick = () => {
      if (!hubState.planner) return;
      const code = prompt("Enter livestream/redeem code:");
      if (!code) return;
      const primo = Number(prompt("Primogem reward:", "100") || 100);
      hubState.planner.codes.unshift({
        code: code.trim().toUpperCase(),
        primo,
        redeemed: false,
        notes: "Added code",
      });
      savePlanner(hubState.planner);
    };

    document.getElementById("achFilter").onchange = () => renderPlanner(hubState.planner);

    const farmBtn = document.getElementById("farmPresetBtn");
    if (farmBtn) {
      farmBtn.onclick = async () => {
        const preset = document.getElementById("farmPresetSelect").value;
        if (!preset) return;
        const g = window.__gsync;
        const rr = await fetch("/api/route/compute", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            preset,
            max_stops: Number(document.getElementById("routeStopsSelect")?.value || 25),
            mode: "distance",
            skip_farmed_today: true,
            use_teleports: document.getElementById("useTeleportsToggle")?.checked ?? true,
            group_layers: document.getElementById("groupLayersToggle")?.checked ?? true,
          }),
        });
        const route = await rr.json();
        if (g) g.renderBlueRoute(route, true);
      };
    }

    const heatmapChk = document.getElementById("heatmapToggle");
    if (heatmapChk) {
      heatmapChk.onchange = () => {
        if (heatmapChk.checked) {
          refreshHeatmap();
        } else if (hubState.heatmapLayer) {
          hubState.heatmapLayer.clearLayers();
        }
      };
    }

    const autoRoiBtn = document.getElementById("autoRoiBtn");
    if (autoRoiBtn) {
      autoRoiBtn.onclick = async () => {
        autoRoiBtn.textContent = "Scanning...";
        try {
          const r = await fetch("/api/calibration/auto_roi", { method: "POST" });
          const cfg = await r.json();
          if (window.__gsync) {
            if (cfg.detected) await window.__gsync.openCalibration();
            window.__gsync.refreshPreview();
          }
          autoRoiBtn.textContent = cfg.detected ? "Detected ✓" : "Not Found";
        } catch (_e) {
          autoRoiBtn.textContent = "Auto-Detect Failed";
        }
        setTimeout(() => { autoRoiBtn.textContent = "Auto-Detect (UW / 16:10)"; }, 2200);
      };
    }
  }

  async function refreshHeatmap() {
    const g = window.__gsync;
    if (!g || !g.state || !g.state.map) return;
    if (!hubState.heatmapLayer) {
      hubState.heatmapLayer = L.layerGroup().addTo(g.state.map);
    }
    hubState.heatmapLayer.clearLayers();
    try {
      const res = await fetch("/api/trail");
      const data = await res.json();
      const pts = data.points || [];
      pts.forEach(([x, y]) => {
        L.circleMarker(g.hoyoToLatLng(x, y), {
          radius: 14,
          stroke: false,
          fillColor: "#f59e0b",
          fillOpacity: 0.14,
        }).addTo(hubState.heatmapLayer);
      });
    } catch (_e) {}
  }

  async function refreshRouteGuideCard(route) {
    const card = document.getElementById("routeGuideCard");
    const titleEl = document.getElementById("routeGuideTitle");
    const hintEl = document.getElementById("routeGuideHint");
    const imgEl = document.getElementById("routeGuideImg");
    if (!card || !titleEl || !hintEl || !imgEl) return;

    const first = route && route.stops && route.stops[0];
    if (!first) {
      hubState.lastGuidePinId = null;
      card.classList.add("hidden");
      return;
    }
    if (hubState.lastGuidePinId === first.id) return;
    hubState.lastGuidePinId = first.id;

    try {
      const r = await fetch(`/api/pin/${first.id}/guide`);
      const g = await r.json();
      const layerTag = first.is_underground ? " [Underground]" : "";
      titleEl.textContent = `#1 ${first.label_name || g.label_name || "Target"}${layerTag}`;
      hintEl.textContent = g.hint || "Follow the blue GPS line on the map.";
      if (g.img) {
        imgEl.src = g.img;
        imgEl.classList.remove("hidden");
      } else {
        imgEl.classList.add("hidden");
      }
      card.classList.remove("hidden");
    } catch (_e) {
      card.classList.add("hidden");
    }
  }

  function initHubHooks() {
    wireTabs();
    wireHubEvents();
    const waitApp = setInterval(() => {
      if (!window.__gsync) return;
      clearInterval(waitApp);
      window.__gsync.onSessionUpdate = renderSessionStats;
      window.__gsync.onRouteUpdate = refreshRouteGuideCard;
      window.__gsync.onPosition = (pos) => {
        const route = window.__gsync.state.activeRoute;
        if (!pos.found || !route || !route.stops || route.stops.length === 0) return;
        const first = route.stops[0];
        const dist = Math.hypot(first.x - (pos.hoyo_x || 0), first.y - (pos.hoyo_y || 0));
        if (dist <= 32 && hubState.lastPingPinId !== first.id) {
          hubState.lastPingPinId = first.id;
          playCue(first.label_name);
        }
      };
      loadDeadZones();
      loadSessionStats();
      loadPlanner();
      if (window.__gsync.state.activeRoute) {
        refreshRouteGuideCard(window.__gsync.state.activeRoute);
      }
    }, 150);
  }

  initHubHooks();
})();
