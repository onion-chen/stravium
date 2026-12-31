/* ==========================================================================
   GIS Console — Futuristic Sci-Fi UI System Prototype
   Zero-dependency ES6 Interactivity
   ========================================================================== */

(() => {
  'use strict';

  const VIEW_TITLES = {
    dashboard: 'Operations Overview',
    analytics: 'Analytics & Telemetry',
    settings: 'Settings & Configuration',
    states: 'System States',
    system: 'UI System & Aura Spec',
  };

  const ASSETS = {
    'sh-coastal-dem': {
      title: 'SH_Coastal_DEM_2026.tif',
      category: 'Terrain',
      categoryClass: 'badge-teal',
      status: 'Ready',
      statusClass: 'badge-emerald',
      version: 'v4',
      crs: 'EPSG:4326',
      resolution: '2.5 m / px',
      format: 'Quantized-Mesh',
      size: '418.6 MB',
      bucket: 'gis-terrain/coastal',
      updated: '2026-12-25 21:40',
      bbox: '120.85°E–122.12°E · 30.67°N–31.88°N',
      slug: 'sh_coastal_dem',
      ep3Label: 'Terrain / 3D Distribution',
      ep3: '/terrain/sh_coastal_dem/layer.json?v=4',
    },
    'yangtze-parcels': {
      title: 'Yangtze_Vector_Parcels.gpkg',
      category: 'Vector',
      categoryClass: 'badge-cyan',
      status: 'Processing',
      statusClass: 'badge-blue',
      version: 'v9',
      crs: 'EPSG:3857',
      resolution: '1 : 2,000',
      format: 'PostGIS / MVT',
      size: '1.24 GB',
      bucket: 'gis-data/layer_1048',
      updated: '2026-12-25 22:18',
      bbox: '119.40°E–121.95°E · 30.82°N–32.14°N',
      slug: 'yangtze_parcels',
      ep3Label: 'WFS Read-Only Feature Feed',
      ep3: '/ogc/wfs?service=WFS&typeName=yangtze_parcels&v=9',
    },
    'east-china-cog': {
      title: 'EastChina_Sentinel2_COG.tif',
      category: 'Imagery',
      categoryClass: 'badge-blue',
      status: 'Published',
      statusClass: 'badge-emerald',
      version: 'v2',
      crs: 'EPSG:4326',
      resolution: '10.0 m / px',
      format: 'Cloud Optimized GeoTIFF',
      size: '2.81 GB',
      bucket: 'gis-cog/imagery-2026q4',
      updated: '2026-12-25 19:05',
      bbox: '118.20°E–123.00°E · 29.10°N–33.40°N',
      slug: 'east_china_s2',
      ep3Label: 'XYZ Tile Service',
      ep3: '/tiles/east_china_s2/{z}/{x}/{y}.webp?v=2',
    },
    'lujiazui-3dtiles': {
      title: 'Lujiazui_3DTiles_v2.zip',
      category: '3D Model',
      categoryClass: 'badge-violet',
      status: 'Queued',
      statusClass: 'badge-amber',
      version: 'v3',
      crs: 'EPSG:4978',
      resolution: 'LOD 0–4',
      format: '3D Tiles 1.1 (GLB)',
      size: '942.0 MB',
      bucket: 'gis-models/urban-core',
      updated: '2026-12-25 22:02',
      bbox: '121.48°E–121.53°E · 31.22°N–31.25°N',
      slug: 'lujiazui_3dtiles',
      ep3Label: '3D Tileset Entry',
      ep3: '/3dtiles/lujiazui_3dtiles/tileset.json?v=3',
    },
    'gravity-grid': {
      title: 'Gravity_Anomaly_Grid.asc',
      category: 'Gravity',
      categoryClass: 'badge-amber',
      status: 'Published',
      statusClass: 'badge-emerald',
      version: 'v5',
      crs: 'EPSG:4326',
      resolution: '500 m / px',
      format: 'COG + Contour Vector',
      size: '126.4 MB',
      bucket: 'gis-cog/geophysics',
      updated: '2026-12-25 16:48',
      bbox: '115.60°E–122.40°E · 28.00°N–34.20°N',
      slug: 'gravity_anomaly',
      ep3Label: 'XYZ Heatmap Tiles',
      ep3: '/tiles/gravity_anomaly/{z}/{x}/{y}.png?v=5',
    },
  };

  const TELEMETRY_DATA = {
    '1h': {
      p50: '15.2 ms', p95: '36.8 ms', p99: '58.4 ms', cache: '96.1%', rps: '512 /s',
      blueLine: 'M0,118 C120,104 240,124 360,96 C480,74 600,98 720,82 C840,70 920,88 1000,78',
      cyanLine: 'M0,164 C120,156 240,168 360,148 C480,132 600,148 720,136 C840,126 920,138 1000,128',
      baseP50: 15.2, baseP95: 36.8,
    },
    '24h': {
      p50: '18.4 ms', p95: '42.1 ms', p99: '68.7 ms', cache: '94.6%', rps: '428 /s',
      blueLine: 'M0,108 C110,94 200,118 320,86 C440,56 540,92 660,74 C780,58 880,82 1000,66',
      cyanLine: 'M0,158 C120,148 210,164 330,138 C450,114 550,142 680,126 C800,112 900,128 1000,118',
      baseP50: 18.4, baseP95: 42.1,
    },
    '7d': {
      p50: '21.0 ms', p95: '49.5 ms', p99: '82.3 ms', cache: '92.8%', rps: '384 /s',
      blueLine: 'M0,96 C130,112 250,74 370,88 C500,102 610,58 750,72 C870,86 930,62 1000,74',
      cyanLine: 'M0,148 C130,158 250,134 370,144 C500,152 610,120 750,130 C870,140 930,122 1000,130',
      baseP50: 21.0, baseP95: 49.5,
    },
    '30d': {
      p50: '23.6 ms', p95: '54.2 ms', p99: '91.0 ms', cache: '91.4%', rps: '349 /s',
      blueLine: 'M0,88 C140,78 240,106 380,68 C520,46 640,86 780,62 C880,48 940,72 1000,58',
      cyanLine: 'M0,142 C140,136 240,154 380,128 C520,114 640,138 780,122 C880,112 940,126 1000,118',
      baseP50: 23.6, baseP95: 54.2,
    },
  };

  let activeTf = '24h';
  let toastTimer = null;

  /* ------------------------------------------------------------------------
     Toast Helper
     ------------------------------------------------------------------------ */
  const toastEl = document.getElementById('toast');
  const toastTextEl = document.getElementById('toastText');

  function showToast(message) {
    if (!toastEl || !toastTextEl) return;
    toastTextEl.textContent = message;
    toastEl.classList.add('visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('visible'), 2200);
  }

  function copyText(text, label) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        () => showToast(`Copied ${label || text}`),
        () => showToast(`Ready to copy: ${label || text}`)
      );
    } else {
      showToast(`Copied ${label || text}`);
    }
  }

  /* ------------------------------------------------------------------------
     Navigation & View Switching
     ------------------------------------------------------------------------ */
  const pageTitleEl = document.getElementById('pageTitle');
  const navButtons = document.querySelectorAll('[data-nav]');
  const views = document.querySelectorAll('.view');

  function switchView(viewName) {
    if (!VIEW_TITLES[viewName]) return;
    views.forEach((v) => v.classList.toggle('active', v.id === `view-${viewName}`));
    navButtons.forEach((btn) => {
      if (btn.classList.contains('nav-item')) {
        btn.classList.toggle('active', btn.dataset.nav === viewName);
      }
    });
    if (pageTitleEl) pageTitleEl.textContent = VIEW_TITLES[viewName];
    const vp = document.querySelector('.viewport');
    if (vp) vp.scrollTop = 0;
  }

  navButtons.forEach((btn) => {
    btn.addEventListener('click', () => switchView(btn.dataset.nav));
  });

  /* ------------------------------------------------------------------------
     Selective Large Panel Hover Aura: Cursor-Tracked Rim Sheen
     Strictly applied ONLY to .panel-large (never small cards/badges/rows)
     ------------------------------------------------------------------------ */
  document.querySelectorAll('.panel-large').forEach((panel) => {
    let rafId = null;
    panel.addEventListener('pointermove', (e) => {
      if (rafId) return;
      rafId = requestAnimationFrame(() => {
        const rect = panel.getBoundingClientRect();
        const x = ((e.clientX - rect.left) / rect.width) * 100;
        const y = ((e.clientY - rect.top) / rect.height) * 100;
        panel.style.setProperty('--mx', `${x.toFixed(2)}%`);
        panel.style.setProperty('--my', `${y.toFixed(2)}%`);
        rafId = null;
      });
    });
  });

  /* Pin aura toggle in System Spec sandbox */
  const btnPinAura = document.getElementById('btnPinAura');
  const auraDemoPanel = document.getElementById('auraDemoLargePanel');
  if (btnPinAura && auraDemoPanel) {
    btnPinAura.addEventListener('click', () => {
      const pinned = auraDemoPanel.classList.toggle('aura-pinned');
      btnPinAura.textContent = pinned ? 'Unpin Aura State' : 'Pin Aura State';
    });
  }

  /* ------------------------------------------------------------------------
     Spatial Viewport Layer Toggles & Live Coordinate Readout
     ------------------------------------------------------------------------ */
  const spatialViewport = document.getElementById('spatialViewport');
  const mapCursorHud = document.getElementById('mapCursorHud');
  const liveCoordText = document.getElementById('liveCoordText');

  document.querySelectorAll('[data-layer-toggle]').forEach((chip) => {
    chip.addEventListener('click', () => {
      const key = chip.dataset.layerToggle;
      const off = chip.classList.toggle('off');
      const layer = document.querySelector(`[data-layer="${key}"]`);
      if (layer) layer.classList.toggle('is-hidden', off);
    });
  });

  if (spatialViewport && mapCursorHud) {
    spatialViewport.addEventListener('pointermove', (e) => {
      const r = spatialViewport.getBoundingClientRect();
      const nx = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
      const ny = Math.max(0, Math.min(1, (e.clientY - r.top) / r.height));
      const lon = (120.85 + nx * (122.12 - 120.85)).toFixed(4);
      const lat = (31.88 - ny * (31.88 - 30.67)).toFixed(4);
      const text = `${lat}°N · ${lon}°E`;
      mapCursorHud.textContent = text;
      if (liveCoordText) liveCoordText.textContent = text;
    });
  }

  /* ------------------------------------------------------------------------
     Slide-Over Inspection Drawer
     ------------------------------------------------------------------------ */
  const drawer = document.getElementById('inspectorDrawer');
  const scrim = document.getElementById('drawerScrim');
  const btnCloseDrawer = document.getElementById('btnCloseDrawer');

  function openInspector(assetId) {
    const asset = ASSETS[assetId] || ASSETS['sh-coastal-dem'];
    const catEl = document.getElementById('drawerCategory');
    const stEl = document.getElementById('drawerStatus');
    if (catEl) {
      catEl.className = `badge ${asset.categoryClass}`;
      catEl.textContent = asset.category;
    }
    if (stEl) {
      stEl.className = `badge ${asset.statusClass}`;
      stEl.textContent = asset.status;
    }
    document.getElementById('drawerTitle').textContent = asset.title;
    document.getElementById('drawerVersion').textContent = asset.version;
    document.getElementById('drawerCrs').textContent = asset.crs;
    document.getElementById('drawerRes').textContent = asset.resolution;
    document.getElementById('drawerFormat').textContent = asset.format;
    document.getElementById('drawerSize').textContent = asset.size;
    document.getElementById('drawerBucket').textContent = asset.bucket;
    document.getElementById('drawerUpdated').textContent = asset.updated;
    document.getElementById('drawerBbox').textContent = asset.bbox;
    document.getElementById('epWmts').textContent = `/ogc/wmts/${asset.slug}/{z}/{x}/{y}.png?v=${asset.version.slice(1)}`;
    document.getElementById('epWms').textContent = `/ogc/wms?service=WMS&layers=${asset.slug}&v=${asset.version.slice(1)}`;
    document.getElementById('epTerrain').textContent = asset.ep3;

    drawer.classList.add('open');
    scrim.classList.add('open');
    scrim.setAttribute('aria-hidden', 'false');
  }

  function closeInspector() {
    drawer.classList.remove('open');
    scrim.classList.remove('open');
    scrim.setAttribute('aria-hidden', 'true');
  }

  document.querySelectorAll('[data-open-inspector]').forEach((el) => {
    el.addEventListener('click', () => openInspector(el.dataset.openInspector));
  });
  if (btnCloseDrawer) btnCloseDrawer.addEventListener('click', closeInspector);
  if (scrim) scrim.addEventListener('click', closeInspector);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && drawer.classList.contains('open')) closeInspector();
  });

  /* Drawer Tabs */
  document.querySelectorAll('[data-drawer-tab]').forEach((tab) => {
    tab.addEventListener('click', () => {
      const target = tab.dataset.drawerTab;
      tab.closest('.tab-strip').querySelectorAll('.tab-btn').forEach((t) => t.classList.toggle('active', t === tab));
      document.querySelectorAll('.drawer-pane').forEach((p) => p.classList.toggle('active', p.id === `drawer-${target}`));
    });
  });

  /* Drawer CTA Toasts */
  const btnPublish = document.getElementById('btnPublishLayer');
  const btn3d = document.getElementById('btnOpen3dPreview');
  const btnUpload = document.getElementById('btnUploadAsset');
  const btnEmptyUpload = document.getElementById('btnEmptyUpload');
  if (btnPublish) btnPublish.addEventListener('click', () => showToast('Layer published · cache version bumped'));
  if (btn3d) btn3d.addEventListener('click', () => showToast('3D viewport preview initialized'));
  if (btnUpload) btnUpload.addEventListener('click', () => showToast('Upload modal ready (GeoTIFF / GPKG / 3D Tiles)'));
  if (btnEmptyUpload) btnEmptyUpload.addEventListener('click', () => showToast('Select spatial archive to ingest'));

  /* ------------------------------------------------------------------------
     Telemetry Timeframe Switcher & Interactive Crosshair Tooltip
     ------------------------------------------------------------------------ */
  const chartStage = document.getElementById('telemetryChartStage');
  const chartTooltip = document.getElementById('chartTooltip');
  const chartCrosshair = document.getElementById('chartCrosshair');

  document.querySelectorAll('[data-tf]').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeTf = btn.dataset.tf;
      btn.parentElement.querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('active', b === btn));
      const d = TELEMETRY_DATA[activeTf];
      if (!d) return;
      document.getElementById('statP50').textContent = d.p50;
      document.getElementById('statP95').textContent = d.p95;
      document.getElementById('statP99').textContent = d.p99;
      document.getElementById('statCache').textContent = d.cache;
      document.getElementById('statRps').textContent = d.rps;
      document.getElementById('chartLineBlue').setAttribute('d', d.blueLine);
      document.getElementById('chartAreaBlue').setAttribute('d', `${d.blueLine} L1000,230 L0,230 Z`);
      document.getElementById('chartLineCyan').setAttribute('d', d.cyanLine);
      document.getElementById('chartAreaCyan').setAttribute('d', `${d.cyanLine} L1000,230 L0,230 Z`);
      showToast(`Telemetry switched to ${activeTf.toUpperCase()} window`);
    });
  });

  if (chartStage && chartTooltip && chartCrosshair) {
    chartStage.addEventListener('pointermove', (e) => {
      const r = chartStage.getBoundingClientRect();
      const nx = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
      const d = TELEMETRY_DATA[activeTf];
      const xSvg = nx * 1000;
      chartCrosshair.setAttribute('x1', xSvg.toFixed(1));
      chartCrosshair.setAttribute('x2', xSvg.toFixed(1));
      chartCrosshair.setAttribute('opacity', '1');

      const wave = Math.sin(nx * Math.PI * 3.1) * 3.2;
      const p50 = (d.baseP50 + wave).toFixed(1);
      const p95 = (d.baseP95 + wave * 1.9).toFixed(1);
      const hour = String(Math.floor(nx * 23)).padStart(2, '0');
      const min = String(Math.floor((nx * 60) % 60)).padStart(2, '0');

      document.getElementById('ttTime').textContent = `${hour}:${min} UTC+8`;
      document.getElementById('ttP50').textContent = `${p50} ms`;
      document.getElementById('ttP95').textContent = `${p95} ms`;

      const leftPos = Math.min(r.width - 156, Math.max(12, e.clientX - r.left + 14));
      chartTooltip.style.left = `${leftPos}px`;
      chartTooltip.classList.add('visible');
    });

    chartStage.addEventListener('pointerleave', () => {
      chartTooltip.classList.remove('visible');
      chartCrosshair.setAttribute('opacity', '0');
    });
  }

  /* ------------------------------------------------------------------------
     Settings Tabs, Toggles & API Key Generation
     ------------------------------------------------------------------------ */
  document.querySelectorAll('[data-settings-tab]').forEach((tab) => {
    tab.addEventListener('click', () => {
      const target = tab.dataset.settingsTab;
      tab.closest('.tab-strip').querySelectorAll('.tab-btn').forEach((t) => t.classList.toggle('active', t === tab));
      document.querySelectorAll('.settings-pane').forEach((p) => p.classList.toggle('active', p.id === `settings-${target}`));
    });
  });

  document.querySelectorAll('.toggle').forEach((tgl) => {
    tgl.addEventListener('click', () => {
      const checked = tgl.getAttribute('aria-checked') === 'true';
      tgl.setAttribute('aria-checked', String(!checked));
      showToast(`${tgl.dataset.setting} → ${!checked ? 'enabled' : 'disabled'}`);
    });
  });

  const btnGenApiKey = document.getElementById('btnGenApiKey');
  const apiKeysTableBody = document.getElementById('apiKeysTableBody');
  let keyCounter = 1;
  if (btnGenApiKey && apiKeysTableBody) {
    btnGenApiKey.addEventListener('click', () => {
      const rand = Math.random().toString(16).slice(2, 6);
      const token = `gis_live_${rand}${Math.random().toString(16).slice(2, 10)}`;
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td class="cell-primary">Generated Client #${keyCounter++}</td>
        <td class="mono">gis_live_${rand}••••</td>
        <td><span class="badge badge-cyan">layers:read</span> <span class="badge badge-slate">ogc:wmts</span></td>
        <td class="mono">2027-12-25</td>
        <td><span class="badge badge-emerald">Active</span></td>
        <td style="text-align:right">
          <button class="btn btn-ghost" data-copy="${token}">Copy</button>
          <button class="btn btn-danger-ghost" data-revoke-key>Revoke</button>
        </td>
      `;
      apiKeysTableBody.prepend(tr);
      bindDynamicRowActions(tr);
      copyText(token, 'new API key');
    });
  }

  function bindDynamicRowActions(scope) {
    scope.querySelectorAll('[data-copy]').forEach((el) => {
      el.addEventListener('click', () => copyText(el.dataset.copy, el.dataset.copy));
    });
    scope.querySelectorAll('[data-revoke-key]').forEach((el) => {
      el.addEventListener('click', () => {
        const row = el.closest('tr');
        if (row) row.remove();
        showToast('API key revoked');
      });
    });
  }
  bindDynamicRowActions(document);

  document.querySelectorAll('[data-copy-target]').forEach((el) => {
    el.addEventListener('click', () => {
      const target = document.getElementById(el.dataset.copyTarget);
      if (target) copyText(target.textContent.trim(), 'endpoint URL');
    });
  });

  /* ------------------------------------------------------------------------
     System States Simulator
     ------------------------------------------------------------------------ */
  const btnSim = document.getElementById('btnSimulateProgress');
  let simTimerId = null;
  if (btnSim) {
    btnSim.addEventListener('click', () => {
      clearInterval(simTimerId);
      let pct = 12;
      let sec = 8;
      const pctEl = document.getElementById('simPctText');
      const barEl = document.getElementById('simProgressBar');
      const tileEl = document.getElementById('simTileText');
      const timerEl = document.getElementById('simTimer');
      const logEl = document.getElementById('simLogTail');

      const update = () => {
        pctEl.textContent = `${pct.toFixed(1)}%`;
        barEl.style.width = `${pct}%`;
        tileEl.textContent = `${Math.round((pct / 100) * 2000).toLocaleString()} / 2,000 terrain tiles written`;
        const mm = String(Math.floor(sec / 60)).padStart(2, '0');
        const ss = String(sec % 60).padStart(2, '0');
        timerEl.textContent = `00:${mm}:${ss}`;
      };
      update();
      logEl.innerHTML = '<div><span class="ts">22:25:01</span> <span class="cy">[INFO]</span> Restarted Quantized-Mesh pipeline...</div>';
      simTimerId = setInterval(() => {
        pct = Math.min(100, pct + 11.5);
        sec += 6;
        update();
        if (pct >= 100) {
          clearInterval(simTimerId);
          logEl.innerHTML += '<div><span class="ts">22:25:12</span> <span class="ok">[DONE]</span> All 2,000 tiles committed to gis-terrain</div>';
          showToast('Simulated tile job completed');
        }
      }, 280);
    });
  }

  /* ------------------------------------------------------------------------
     Motion Spec Interactive Curves
     ------------------------------------------------------------------------ */
  function toggleTrack(track) {
    track.classList.toggle('is-at-end');
  }

  document.querySelectorAll('[data-play-one]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const track = btn.closest('.motion-row').querySelector('.motion-track');
      if (track) toggleTrack(track);
    });
  });

  const btnReplayMotion = document.getElementById('btnReplayMotion');
  if (btnReplayMotion) {
    btnReplayMotion.addEventListener('click', () => {
      const tracks = document.querySelectorAll('.motion-track');
      const anyAtStart = Array.from(tracks).some((t) => !t.classList.contains('is-at-end'));
      tracks.forEach((t) => t.classList.toggle('is-at-end', anyAtStart));
    });
  }
})();
