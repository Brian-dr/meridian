(() => {
  'use strict';

  const TZ = 'Asia/Shanghai';
  const MAP_CENTER_LON = 150;
  const MAP_TOP_LAT = 85;
  const MAP_BOTTOM_LAT = -58;
  const FLOW_THRESHOLD_BPS = 5000;
  const RING_RADIUS = 23;
  const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

  const ICON = {
    latency: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.8 12h4l2.2-5.4 4.3 11 2.4-5.6h5.5"/></svg>',
    reach: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4.6 11.2a10.4 10.4 0 0 1 14.8 0"/><path d="M7.8 14.8a5.8 5.8 0 0 1 8.4 0"/><circle cx="12" cy="18.7" r="1.25" fill="currentColor" stroke="none"/></svg>',
    traffic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 8.2h12.5l-3.2-3.1"/><path d="M20 15.8H7.5l3.2 3.1"/></svg>',
    ssh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="3"/><path d="m7.4 9.3 3.1 2.7-3.1 2.7M12.6 14.8h4"/></svg>',
    cpu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="6.5" y="6.5" width="11" height="11" rx="2"/><path d="M9.5 2.8v3.7M14.5 2.8v3.7M9.5 17.5v3.7M14.5 17.5v3.7M2.8 9.5h3.7M2.8 14.5h3.7M17.5 9.5h3.7M17.5 14.5h3.7"/></svg>',
    memory: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4.5" y="7" width="15" height="10" rx="2"/><path d="M8 4.8v2.2M12 4.8v2.2M16 4.8v2.2M8 17v2.2M12 17v2.2M16 17v2.2M8 11.5h3.2M13 11.5h3"/></svg>',
    disk: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="5.2" width="17" height="13.6" rx="2.6"/><path d="M3.5 13.3h17"/><circle cx="16.8" cy="10" r="1.1" fill="currentColor" stroke="none"/><path d="M7.2 16.5h.01"/></svg>',
    network: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.8 12h4l2.2-5.4 4.3 11 2.4-5.6h5.5"/></svg>',
    chevron: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
    copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="8" y="8" width="11" height="11" rx="2.3"/><path d="M16 8V6.3A2.3 2.3 0 0 0 13.7 4H6.3A2.3 2.3 0 0 0 4 6.3v7.4A2.3 2.3 0 0 0 6.3 16H8"/></svg>',
    orbit: '<svg viewBox="0 0 32 32" fill="none" aria-hidden="true"><circle cx="16" cy="16" r="8.5" stroke="currentColor" stroke-opacity=".66" stroke-width="1.35" stroke-dasharray="2.6 3.2"/><circle cx="16" cy="16" r="2.8" fill="currentColor"/><circle cx="25" cy="16" r="1.7" fill="currentColor"/><circle cx="16" cy="7" r="1.7" fill="currentColor"/><circle cx="7" cy="16" r="1.7" fill="currentColor"/><circle cx="16" cy="25" r="1.7" fill="currentColor"/></svg>'
  };

  const CITY_LABEL_OFFSETS = {
    'The Dalles|US': { dx: 13, dy: 21, align: 'left' },
    'Singapore|SG': { dx: 0, dy: 24, align: 'center' },
    'Hong Kong|HK': { dx: 14, dy: 24, align: 'left' },
    'Melbourne|AU': { dx: 14, dy: 22, align: 'left' },
    'Paris|FR': { dx: -12, dy: 21, align: 'right' },
    'Jena|DE': { dx: 13, dy: -26, align: 'left' },
    'Mumbai|IN': { dx: 20, dy: 19, align: 'left' },
    'Wuhan|CN': { dx: -25, dy: 19, align: 'right' }
  };
  const DEFAULT_LABEL_OFFSET = { dx: 13, dy: 16, align: 'left' };
  const STATUS_RANK = { online: 0, degraded: 1, offline: 2 };

  const els = {};
  const state = {
    data: null,
    world: null,
    worldReady: false,
    mapModel: null,
    mapW: 0,
    mapH: 0,
    mapDpr: 1,
    mapBase: null,
    mapCtx: null,
    positions: new Map(),
    collectorPos: null,
    mapCentered: false,
    nodeButtons: new Map(),
    collectorButton: null,
    collectorLabelEl: null,
    expanded: new Set(),
    filter: 'all',
    search: '',
    refreshBusy: false,
    fetching: false,
    fetchingWorld: false,
    raf: 0,
    mapInView: true,
    reduceMotion: false,
    activeTab: 'topology',
    scrollSpyScheduled: false,
    tooltipNodeId: null,
    lastToastAt: 0,
    toastTimer: 0
  };

  const esc = (value) =>
    String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });

  const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
  const $ = (id) => document.getElementById(id);
  const pad2 = (n) => String(n).padStart(2, '0');
  const trimNum = (value, digits) => String(Number(Number(value).toFixed(digits)));

  function cacheEls() {
    [
      'livePill', 'liveText', 'refreshBtn', 'lastUpdated', 'intervalLabel',
      'statOnline', 'statTotal', 'statReachable', 'statCountries', 'statLatency',
      'statLatencyUnit', 'mapStage', 'mapScroller', 'mapCanvas', 'mapLabels',
      'mapTooltip', 'mapLoading', 'collectorMapLabel', 'tabNodeCount',
      'nodesSubtitle', 'shownCount', 'totalCount', 'filterBar', 'searchInput',
      'nodeStack', 'emptyState', 'clearFilters', 'filterCountAll',
      'filterCountOnline', 'filterCountDegraded', 'filterCountOffline',
      'noteInterval', 'noteRetention', 'footerCollector', 'footerTime', 'toast'
    ].forEach((id) => {
      els[id] = $(id);
    });
    els.mapLoadingText = els.mapLoading.querySelector('span:last-child');
    els.filterButtons = Array.from(document.querySelectorAll('[data-filter]'));
    els.tabs = Array.from(document.querySelectorAll('[data-tab]'));
    els.sections = Array.from(document.querySelectorAll('[data-section]'));
  }

  function bindUi() {
    els.refreshBtn.addEventListener('click', refreshNow);
    els.filterBar.addEventListener('click', (event) => {
      const button = event.target.closest('[data-filter]');
      if (!button) return;
      setFilter(button.dataset.filter);
    });
    els.searchInput.addEventListener('input', () => {
      state.search = els.searchInput.value || '';
      renderNodes();
    });
    els.clearFilters.addEventListener('click', () => {
      state.filter = 'all';
      state.search = '';
      els.searchInput.value = '';
      syncFilterUi();
      renderNodes();
    });
    els.nodeStack.addEventListener('click', (event) => {
      const copyButton = event.target.closest('[data-copy]');
      if (copyButton) {
        copyText(copyButton.dataset.copy || '', copyButton.dataset.copyLabel || '内容');
        return;
      }
      const toggle = event.target.closest('.node-toggle');
      if (toggle) {
        const card = toggle.closest('.node-card');
        if (card) toggleNode(card.dataset.nodeId, toggle);
      }
    });
    els.tabs.forEach((tab) => {
      tab.addEventListener('click', () => setActiveTab(tab.dataset.tab));
    });
    els.mapScroller.addEventListener('scroll', hideTooltip, { passive: true });
    window.addEventListener('scroll', scheduleScrollSpy, { passive: true });
    window.addEventListener('resize', () => {
      if (!state.worldReady) return;
      syncMapCanvasSize(false);
      layoutMap();
      drawMapOverlay(performance.now());
    });
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) {
        stopMapAnimation();
      } else {
        startMapAnimation();
        if (!state.fetching && !state.refreshBusy) fetchState();
      }
    });
    document.addEventListener('keydown', (event) => {
      const tag = (event.target && event.target.tagName) || '';
      const typing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (event.target && event.target.isContentEditable);
      if (event.key === '/' && !typing) {
        event.preventDefault();
        els.searchInput.focus();
        els.searchInput.select();
      } else if (event.key === 'Escape' && document.activeElement === els.searchInput) {
        els.searchInput.blur();
      }
    });
  }

  function initMapObservers() {
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(() => {
        if (!state.worldReady) return;
        syncMapCanvasSize(false);
        layoutMap();
        centerMapIfNeeded();
        drawMapOverlay(performance.now());
        startMapAnimation();
      });
      observer.observe(els.mapStage);
    }
    if (typeof IntersectionObserver !== 'undefined') {
      const observer = new IntersectionObserver(
        (entries) => {
          state.mapInView = Boolean(entries[0] && entries[0].isIntersecting);
          if (state.mapInView) startMapAnimation();
          else stopMapAnimation();
        },
        { rootMargin: '100px' }
      );
      observer.observe(els.mapStage);
    }
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    state.reduceMotion = motion.matches;
    if (motion.addEventListener) {
      motion.addEventListener('change', (event) => {
        state.reduceMotion = event.matches;
        if (state.reduceMotion) {
          stopMapAnimation();
          drawMapOverlay(performance.now());
        } else {
          startMapAnimation();
        }
      });
    }
  }

  async function init() {
    cacheEls();
    bindUi();
    initMapObservers();
    setActiveTab('topology');
    await Promise.all([loadWorld(), fetchState()]);
    window.setInterval(() => {
      if (!document.hidden && !state.fetching && !state.refreshBusy) fetchState();
    }, 10000);
  }

  async function fetchJson(url, options) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch(url, Object.assign({ cache: 'no-store', signal: controller.signal }, options || {}));
      if (!response.ok) {
        let detail = '';
        try {
          const payload = await response.json();
          detail = payload && payload.error ? String(payload.error) : '';
        } catch (_) {
          detail = '';
        }
        throw new Error(detail || ('HTTP ' + response.status));
      }
      return await response.json();
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function loadWorld() {
    if (state.fetchingWorld || state.worldReady) return;
    state.fetchingWorld = true;
    try {
      state.world = await fetchJson('/world.json');
      state.worldReady = true;
      syncMapCanvasSize(true);
      if (state.data && state.data.ready) {
        prepareMapScene();
        startMapAnimation();
      } else {
        drawMapOverlay(performance.now());
      }
    } catch (error) {
      els.mapLoadingText.textContent = '地图数据无法载入';
      setConnectionStatus('error', '地图数据加载失败：' + error.message);
    } finally {
      state.fetchingWorld = false;
    }
  }

  async function fetchState() {
    if (state.fetching) return;
    state.fetching = true;
    try {
      const payload = await fetchJson('/api/state');
      if (payload && payload.ready) {
        const samplingError = payload.health && payload.health.last_error;
        if (samplingError) {
          setConnectionStatus('error', '最近一次采样失败：' + samplingError);
          if (Date.now() - state.lastToastAt > 20000) {
            state.lastToastAt = Date.now();
            showToast('最近一次采样失败，当前显示的是上次成功快照', true);
          }
        } else {
          setConnectionStatus('live', '每 ' + Math.round(payload.interval_seconds) + ' 秒主动采样一次');
        }
        applyState(payload);
      } else if (payload && payload.health && payload.health.last_error) {
        setConnectionStatus('error', '采样尚未成功：' + payload.health.last_error);
        els.mapLoadingText.textContent = '采样失败，正在重试…';
      } else {
        setConnectionStatus('connecting', '等待第一次采样');
      }
    } catch (error) {
      setConnectionStatus('error', '无法读取节点状态：' + error.message);
      if (!state.data) {
        els.mapLoadingText.textContent = '无法读取节点数据，正在重试…';
      }
      const now = Date.now();
      if (now - state.lastToastAt > 20000) {
        state.lastToastAt = now;
        showToast('无法更新状态，10 秒后自动重试', true);
      }
    } finally {
      state.fetching = false;
    }
  }

  function setConnectionStatus(kind, detail) {
    if (!els.livePill) return;
    els.livePill.classList.remove('is-live', 'is-error');
    if (kind === 'live') {
      els.livePill.classList.add('is-live');
      els.liveText.textContent = 'LIVE';
    } else if (kind === 'error') {
      els.livePill.classList.add('is-error');
      els.liveText.textContent = state.data ? 'STALE' : 'OFFLINE';
    } else {
      els.liveText.textContent = 'CONNECTING';
    }
    els.livePill.title = detail || '';
  }

  function applyState(payload) {
    if (!payload || payload.ready !== true) return;
    const isNew = !state.data || state.data.generated_at_ms !== payload.generated_at_ms;
    state.data = payload;
    if (!isNew) return;
    renderChrome();
    if (state.worldReady) prepareMapScene();
    renderNodes();
    if (state.worldReady) startMapAnimation();
    scheduleScrollSpy();
  }

  function applyChromeSummary() {
    const data = state.data;
    const summary = data.summary;
    const collector = data.collector;
    els.statOnline.textContent = summary.online == null ? summary.tailnet_online : summary.online;
    els.statTotal.textContent = summary.total;
    els.statReachable.textContent = summary.reachable;
    els.statCountries.textContent = summary.countries;
    els.statLatency.textContent = summary.avg_latency_ms == null ? '—' : Math.round(summary.avg_latency_ms);
    els.statLatencyUnit.textContent = summary.avg_latency_ms == null ? '' : 'ms';
    els.intervalLabel.textContent = Math.round(data.interval_seconds);
    els.noteInterval.textContent = Math.round(data.interval_seconds) + 's';
    if (els.noteRetention) {
      const retention = data.probe_spec && data.probe_spec.history_retention_days;
      if (retention != null) els.noteRetention.textContent = String(retention);
    }
    els.tabNodeCount.textContent = summary.total;
    els.collectorMapLabel.textContent = collector.display_name + ' · ' + collector.city;
    els.collectorMapLabel.title = collector.ip || '';
    els.footerCollector.textContent = collector.display_name + ' · ' + collector.city;
    els.footerTime.textContent = '最近同步 ' + fmtClock(data.generated_at_ms);
    els.lastUpdated.textContent = fmtClock(data.generated_at_ms);
    els.lastUpdated.title = fmtDateTime(data.generated_at_ms) + ' CST';
    els.refreshBtn.title = '最近采样耗时 ' + Math.max(1, Math.round(data.cycle_duration_ms)) + ' ms';
    const attention = summary.degraded + summary.offline;
    document.title = (attention ? '(' + attention + ') ' : '') + 'meridian — Server Operations';
  }

  function renderChrome() {
    const data = state.data;
    if (!data) return;
    applyChromeSummary();
    const summary = data.summary;
    els.filterCountAll.textContent = summary.total;
    els.filterCountOnline.textContent = summary.reachable;
    els.filterCountDegraded.textContent = summary.degraded;
    els.filterCountOffline.textContent = summary.offline;
    els.totalCount.textContent = summary.total;
    updateCounts();
  }

  function renderNodes() {
    if (!state.data) return;
    const data = state.data;
    const focusInfo = captureNodeFocus();
    const all = data.nodes || [];
    const query = state.search.trim().toLowerCase();
    const filtered = all.filter((node) => matchesFilter(node) && matchesSearch(node, query));
    filtered.sort(compareNodes);
    els.nodeStack.innerHTML = filtered.map(nodeCardHtml).join('');
    els.nodeStack.hidden = filtered.length === 0;
    els.emptyState.hidden = filtered.length !== 0;
    updateCounts(filtered.length);
    updateFilterButtons();
    restoreNodeFocus(focusInfo);
    hideTooltip();
    syncMarkerSelection();
  }

  function updateCounts(shown) {
    if (!state.data) return;
    if (typeof shown === 'number') els.shownCount.textContent = shown;
    else els.shownCount.textContent = state.data.summary.total;
    els.totalCount.textContent = state.data.summary.total;
  }

  function matchesFilter(node) {
    return state.filter === 'all' || node.status === state.filter;
  }

  function matchesSearch(node, query) {
    if (!query) return true;
    const fields = [
      node.display_name, node.host_name, node.dns_name, node.city, node.region,
      node.country_code, node.country_name, node.provider, node.ipv4, node.public_ip,
      node.address, node.os, node.status
    ];
    return fields.some((value) => String(value || '').toLowerCase().includes(query));
  }

  function compareNodes(a, b) {
    const difference = (STATUS_RANK[a.status] == null ? 9 : STATUS_RANK[a.status]) - (STATUS_RANK[b.status] == null ? 9 : STATUS_RANK[b.status]);
    if (difference !== 0) return difference;
    return String(a.display_name || '').localeCompare(String(b.display_name || ''), 'en', { sensitivity: 'base' });
  }

  function setFilter(next) {
    const allowed = { all: true, online: true, degraded: true, offline: true };
    state.filter = allowed[next] ? next : 'all';
    syncFilterUi();
    renderNodes();
  }

  function syncFilterUi() {
    els.filterButtons.forEach((button) => {
      const active = button.dataset.filter === state.filter;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }

  function updateFilterButtons() {
    syncFilterUi();
    syncMarkerSelection();
  }

  function captureNodeFocus() {
    const active = document.activeElement;
    if (!active || !els.nodeStack.contains(active)) return null;
    const card = active.closest('.node-card');
    if (!card) return null;
    if (active.classList.contains('node-toggle')) {
      return { nodeId: card.dataset.nodeId, type: 'toggle' };
    }
    if (active.classList.contains('copy-chip')) {
      return { nodeId: card.dataset.nodeId, type: 'copy', copy: active.dataset.copy };
    }
    return null;
  }

  function restoreNodeFocus(info) {
    if (!info) return;
    const card = Array.from(els.nodeStack.querySelectorAll('.node-card'))
      .find((item) => item.dataset.nodeId === info.nodeId);
    if (!card) return;
    let target = null;
    if (info.type === 'toggle') target = card.querySelector('.node-toggle');
    else if (info.type === 'copy') {
      target = Array.from(card.querySelectorAll('.copy-chip'))
        .find((item) => item.dataset.copy === info.copy);
    }
    if (target) target.focus({ preventScroll: true });
  }

  function toggleNode(nodeId, button) {
    const card = button.closest('.node-card');
    if (!card) return;
    const panel = card.querySelector('.node-detail');
    const isOpen = state.expanded.has(nodeId);
    if (isOpen) state.expanded.delete(nodeId);
    else state.expanded.add(nodeId);
    button.setAttribute('aria-expanded', isOpen ? 'false' : 'true');
    const nameNode = card.querySelector('.node-name');
    button.setAttribute('aria-label', (isOpen ? '展开 ' : '收起 ') + (nameNode ? nameNode.textContent : '节点') + ' 的节点详情');
    const label = button.querySelector('span');
    if (label) label.textContent = isOpen ? '详情' : '收起';
    if (panel) panel.hidden = isOpen;
    syncMarkerSelection();
  }

  function syncMarkerSelection() {
    state.nodeButtons.forEach((button, nodeId) => {
      button.classList.toggle('is-selected', state.expanded.has(nodeId));
      button.setAttribute('aria-pressed', state.expanded.has(nodeId) ? 'true' : 'false');
    });
  }

  function openNode(nodeId, scroll) {
    if (!state.data) return;
    const node = (state.data.nodes || []).find((item) => item.id === nodeId);
    if (!node) return;
    let rerender = false;
    if (state.filter !== 'all') {
      state.filter = 'all';
      syncFilterUi();
      rerender = true;
    }
    if (state.search) {
      state.search = '';
      els.searchInput.value = '';
      rerender = true;
    }
    if (rerender) {
      state.expanded.add(nodeId);
      renderNodes();
    } else if (!state.expanded.has(nodeId)) {
      const cardNow = findCard(nodeId);
      if (cardNow) {
        const button = cardNow.querySelector('.node-toggle');
        if (button && button.getAttribute('aria-expanded') !== 'true') toggleNode(nodeId, button);
      }
    }
    const card = findCard(nodeId);
    if (!card) return;
    card.classList.remove('is-flash');
    void card.offsetWidth;
    card.classList.add('is-flash');
    window.setTimeout(() => card.classList.remove('is-flash'), 1900);
    card.scrollIntoView({ behavior: state.reduceMotion ? 'auto' : 'smooth', block: 'center' });
    const toggle = card.querySelector('.node-toggle');
    if (toggle) window.setTimeout(() => toggle.focus({ preventScroll: true }), 60);
  }

  function findCard(nodeId) {
    return Array.from(els.nodeStack.querySelectorAll('.node-card'))
      .find((card) => card.dataset.nodeId === nodeId) || null;
  }

  function metricRing(progress, tone, icon, centerText) {
    const pct = clamp(Number(progress) || 0, 0, 1);
    const dash = (RING_CIRCUMFERENCE * pct).toFixed(2);
    const circ = RING_CIRCUMFERENCE.toFixed(2);
    const center = centerText == null
      ? '<span class="metric-icon">' + icon + '</span>'
      : '<span class="metric-ring-text">' + esc(centerText) + '</span>';
    return (
      '<div class="metric-ring">' +
      '<svg class="ring" viewBox="0 0 54 54" aria-hidden="true">' +
      '<circle class="ring-track" cx="27" cy="27" r="' + RING_RADIUS + '"></circle>' +
      '<circle class="ring-fill ' + tone + '" cx="27" cy="27" r="' + RING_RADIUS + '" ' +
      'stroke-dasharray="' + dash + ' ' + circ + '" transform="rotate(-90 27 27)"></circle>' +
      '</svg>' +
      center +
      '</div>'
    );
  }

  function metricHtml(kind, label, valueHtml, note, progress, tone, icon, muted) {
    return (
      '<div class="metric metric-' + kind + '">' +
      metricRing(progress, tone, icon) +
      '<div class="metric-body">' +
      '<span class="metric-label">' + esc(label) + '</span>' +
      '<strong class="metric-value' + (muted ? ' is-muted' : '') + '">' + valueHtml + '</strong>' +
      '<span class="metric-note" title="' + esc(note) + '">' + esc(note) + '</span>' +
      '</div>' +
      '</div>'
    );
  }

  function latencyParts(value) {
    if (value == null || !Number.isFinite(Number(value))) return null;
    const number = Number(value);
    if (number >= 1000) return { value: trimNum(number / 1000, 1), unit: 's' };
    if (number >= 100) return { value: String(Math.round(number)), unit: 'ms' };
    return { value: trimNum(number, 1), unit: 'ms' };
  }

  function latencyPlain(value) {
    const parts = latencyParts(value);
    return parts ? parts.value + ' ' + parts.unit : '—';
  }

  function latencyValueHtml(value) {
    const parts = latencyParts(value);
    if (!parts) return '—';
    return parts.value + '<span class="unit">' + parts.unit + '</span>';
  }

  function rateParts(bps) {
    const value = Math.max(0, Number(bps) || 0);
    if (value >= 1e6) return { value: (value / 1e6).toFixed(1), unit: 'Mbit/s' };
    return { value: (value / 1e3).toFixed(1), unit: 'Kbit/s' };
  }

  function rateValueHtml(bps) {
    const parts = rateParts(bps);
    return parts.value + '<span class="unit">' + parts.unit + '</span>';
  }

  function rateShort(bps) {
    const value = Math.max(0, Number(bps) || 0);
    if (value >= 1e6) return (value / 1e6).toFixed(1) + ' Mbit/s';
    if (value >= 1000) return (value / 1e3).toFixed(1) + ' Kbit/s';
    return Math.round(value) + ' bit/s';
  }

  function percentText(value) {
    if (value == null || !Number.isFinite(Number(value))) return '—';
    const number = Number(value);
    return trimNum(number, number < 10 ? 1 : 0) + '%';
  }

  function byteParts(value) {
    let number = Number(value);
    if (!Number.isFinite(number) || number < 0) return null;
    const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    let index = 0;
    while (number >= 1024 && index < units.length - 1) {
      number /= 1024;
      index += 1;
    }
    return {
      value: trimNum(number, index === 0 ? 0 : (number >= 100 ? 0 : 1)),
      unit: units[index]
    };
  }

  function byteValueHtml(value) {
    const parts = byteParts(value);
    if (!parts) return '—';
    return esc(parts.value) + '<span class="unit">' + esc(parts.unit) + '</span>';
  }

  function byteShort(value) {
    const parts = byteParts(value);
    return parts ? parts.value + ' ' + parts.unit : '—';
  }

  function hostMetricHtml(kind, label, valueHtml, note, progress, tone, centerText) {
    const icon = ICON[kind] || '';
    return (
      '<div class="metric host-metric metric-' + kind + '">' +
      metricRing(progress, tone, icon, centerText) +
      '<div class="metric-body">' +
      '<span class="metric-label host-metric-label"><span class="metric-label-icon">' + icon + '</span>' + esc(label) + '</span>' +
      '<strong class="metric-value">' + valueHtml + '</strong>' +
      '<span class="metric-note" title="' + esc(note) + '">' + esc(note) + '</span>' +
      '</div>' +
      '</div>'
    );
  }

  function hostTelemetryHtml(node) {
    const hm = node.host_metrics || {};
    const stale = !hm.ok && hm.last_good && hm.last_good.ok;
    if (!hm.ok && !stale) {
      const state = hm.state || 'pending';
      let message = '等待首次主机采样';
      if (state === 'offline') message = '节点离线 · 暂无主机指标';
      else if (state === 'not_configured') message = '未配置只读 SSH 主机指标采集';
      else if (state === 'error') message = 'SSH 采集暂不可用' + (hm.error ? ' · ' + hm.error : '');
      return (
        '<div class="host-metrics-block is-unavailable">' +
        '<div class="host-metrics-head"><span class="host-metrics-title">HOST TELEMETRY</span>' +
        '<span class="host-metrics-stamp">CPU · MEMORY · DISK · NETWORK</span></div>' +
        '<div class="host-metrics-unavailable">' + esc(message) + '</div>' +
        '</div>'
      );
    }

    const current = stale ? hm.last_good : hm;
    const cpu = current.cpu || {};
    const memory = current.memory || {};
    const disk = current.disk || {};
    const network = current.network || {};
    const cpuPct = cpu.usage_pct;
    const memPct = memory.usage_pct;
    const diskPct = disk.usage_pct;
    const netTotal = network.total_bps;
    const sampleClock = current.collected_at_ms ? fmtClock(current.collected_at_ms) : '—';
    const duration = current.duration_ms != null ? Math.max(0, Math.round(current.duration_ms)) + ' ms' : '';
    const cpuTone = cpuPct == null ? 'offline' : (Number(cpuPct) >= 90 ? 'warn' : 'accent');
    const memTone = memPct == null ? 'offline' : (Number(memPct) >= 90 ? 'warn' : 'accent');
    const diskTone = diskPct == null ? 'offline' : (Number(diskPct) >= 90 ? 'warn' : 'accent');
    const netTone = netTotal == null ? 'offline' : 'accent';
    const cpuThreads = cpu.threads != null && Number(cpu.threads) > 0
      ? esc(String(cpu.threads)) + '<span class="unit">threads</span>' : '—';
    const cpuNote = cpu.load1 != null ? 'load ' + trimNum(cpu.load1, 2) : 'CPU ' + percentText(cpuPct);
    const memNote = memory.total_bytes != null
      ? 'of ' + byteShort(memory.total_bytes) : '总内存未知';
    const diskNote = disk.total_bytes != null
      ? 'of ' + byteShort(disk.total_bytes) + ' · ' + (disk.mount || '/') : '根分区未知';
    let netNote = '等待下一轮网络采样';
    if (netTotal != null) {
      netNote = '↓ ' + rateShort(network.rx_bps) + ' · ↑ ' + rateShort(network.tx_bps);
    }
    const netProgress = netTotal == null
      ? 0 : clamp(Math.log10(1 + Math.max(0, Number(netTotal) || 0)) / 6, 0, 1);
    const sampleDetail = stale
      ? '上次成功 ' + sampleClock + ' · 本轮重试中'
      : 'SSH · ' + sampleClock + (duration ? ' · ' + duration : '');
    const sampleTitle = sampleDetail + ' · ' + (current.hostname || '') +
      (stale && hm.error ? ' · 本轮：' + hm.error : '');
    return (
      '<div class="host-metrics-block' + (stale ? ' is-stale' : '') + '">' +
      '<div class="host-metrics-head">' +
      '<span class="host-metrics-title">HOST TELEMETRY</span>' +
      '<span class="host-metrics-stamp" title="' + esc(sampleTitle) + '">' + esc(sampleDetail) + '</span>' +
      '</div>' +
      '<div class="node-metrics host-metrics-grid" aria-label="' + esc(node.display_name) + ' 的主机实时指标">' +
      hostMetricHtml('cpu', 'CPU', cpuThreads, cpuNote, Number(cpuPct) / 100, cpuTone, percentText(cpuPct)) +
      hostMetricHtml('memory', 'Memory', byteValueHtml(memory.used_bytes), memNote,
        Number(memPct) / 100, memTone, percentText(memPct)) +
      hostMetricHtml('disk', 'Disk', byteValueHtml(disk.used_bytes), diskNote,
        Number(diskPct) / 100, diskTone, percentText(diskPct)) +
      hostMetricHtml('network', 'Network', netTotal == null ? '—' : rateValueHtml(netTotal), netNote,
        netProgress, netTone) +
      '</div>' +
      '</div>'
    );
  }

  function pathLabel(path) {
    if (!path) return '未探测';
    if (path === 'direct') return '直连';
    if (path === 'tcp') return 'Tailnet TCP';
    if (path === 'ssh-tcp') return 'SSH TCP';
    if (path.startsWith('derp:')) return 'DERP · ' + path.slice(5);
    return path;
  }

  function statusLabel(status) {
    if (status === 'online') return '可达';
    if (status === 'degraded') return '受限';
    return '离线';
  }

  function statusDescription(node) {
    if (node.source === 'manual') {
      if (node.status === 'online') return '手动节点 · SSH 端口可达';
      return '手动节点 · SSH 端口不可达';
    }
    if (node.status === 'online') return 'Tailnet 在线，主动探测可达';
    if (node.status === 'degraded') return 'Tailnet 控制面在线，但本轮主动探测未达';
    return 'Tailnet 显示离线';
  }

  function ringTones(node) {
    const hasLatency = node.latency_ms != null;
    const success = node.probe_success || {};
    const successRate = success.rate == null ? null : Number(success.rate);
    const traffic = node.traffic || {};
    return {
      latency: {
        progress: hasLatency ? clamp(Number(node.latency_ms) / 1000, 0.06, 1) : 0,
        tone: !hasLatency ? 'offline' : (Number(node.latency_ms) > 500 ? 'warn' : 'accent')
      },
      reach: {
        progress: successRate == null ? 0 : successRate,
        tone: successRate == null ? 'offline' : (successRate >= 0.8 ? 'online' : 'warn')
      },
      traffic: {
        progress: clamp(Math.log10(1 + Math.max(0, Number(traffic.total_bps) || 0)) / 6, 0, 1),
        tone: 'accent'
      },
      ssh: {
        progress: node.ssh && node.ssh.open === true ? 1 : (node.ssh && node.ssh.open === false ? 0.04 : 0),
        tone: node.ssh && node.ssh.open === true ? 'online' : (node.ssh && node.ssh.open === false ? 'offline' : 'offline')
      }
    };
  }

  function nodeMetricsHtml(node) {
    const tones = ringTones(node);
    const ping = (node.probe && node.probe.ping) || {};
    const peerapi = (node.probe && node.probe.peerapi) || {};
    const ssh = node.ssh || {};
    const success = node.probe_success || { ok: 0, total: 0, rate: null };
    const traffic = node.traffic || {};
    const rx = traffic.rx_bps || 0;
    const tx = traffic.tx_bps || 0;
    const isManual = node.source === 'manual';
    const sshPort = Number(node.ssh_port || 22);

    let latencyNote = '节点离线';
    if (node.online) {
      latencyNote = node.latency_ms != null
        ? pathLabel(node.path)
        : (node.source === 'manual' ? 'SSH 可达 · 暂无延迟样本' : '探测未达 · 无响应');
    }
    let reachValue = '—';
    let reachNote = '尚无样本';
    if (success.rate != null) {
      reachValue = Math.round(Number(success.rate) * 100) + '<span class="unit">%</span>';
      reachNote = success.ok + '/' + success.total + ' 次探测成功';
    }
    let sshValue = '—';
    let sshNote = '等待检测';
    if (node.status === 'offline') {
      sshNote = '节点离线';
    } else if (ssh.open === true) {
      sshValue = 'Open';
      sshNote = 'TCP ' + sshPort + (ssh.latency_ms != null ? ' · ' + latencyPlain(ssh.latency_ms) : '');
    } else if (ssh.open === false) {
      sshValue = '未通';
      sshNote = 'TCP ' + sshPort + (ssh.error ? ' · ' + ssh.error : '');
    }

    const trafficMetric = isManual
      ? metricHtml('traffic', 'Tailnet I/O', '—', '手动节点没有 Tailnet 字节计数',
        0, 'offline', ICON.traffic, true)
      : metricHtml('traffic', 'Tailnet I/O', rateValueHtml(traffic.total_bps),
        '↓ ' + rateShort(rx) + ' · ↑ ' + rateShort(tx),
        tones.traffic.progress, tones.traffic.tone, ICON.traffic, false);

    return (
      '<div class="node-metrics">' +
      metricHtml('latency', 'Latency', latencyValueHtml(node.latency_ms), latencyNote,
        tones.latency.progress, tones.latency.tone, ICON.latency, node.latency_ms == null) +
      metricHtml('reach', 'Reachability', reachValue, reachNote,
        tones.reach.progress, tones.reach.tone, ICON.reach, success.rate == null) +
      trafficMetric +
      metricHtml('ssh', 'SSH ' + sshPort, sshValue, sshNote,
        tones.ssh.progress, tones.ssh.tone, ICON.ssh, ssh.open == null) +
      '</div>'
    );
  }

  function copyChip(kind, value) {
    if (!value) return '';
    return (
      '<button class="copy-chip" type="button" data-copy="' + esc(value) + '" data-copy-label="' + esc(kind) + '" ' +
      'aria-label="复制 ' + esc(kind) + '：' + esc(value) + '" title="点击复制 ' + esc(kind) + '">' +
      '<span class="copy-kind">' + esc(kind) + '</span>' +
      '<code>' + esc(value) + '</code>' +
      ICON.copy +
      '</button>'
    );
  }

  function snapshotCell(label, value, tone, detail) {
    return (
      '<div class="snapshot-cell">' +
      '<span>' + esc(label) + '</span>' +
      '<strong class="' + tone + '">' + esc(value) + '</strong>' +
      '<small>' + esc(detail) + '</small>' +
      '</div>'
    );
  }

  function historySummary(history) {
    const counts = { online: 0, degraded: 0, offline: 0 };
    (history || []).forEach((entry) => {
      if (entry && counts[entry.state] != null) counts[entry.state] += 1;
    });
    const total = counts.online + counts.degraded + counts.offline;
    if (!total) return '尚无历史样本，部署后开始积累';
    return '最近 24 小时：可达 ' + counts.online + ' 个时段，受限 ' + counts.degraded +
      ' 个时段，离线 ' + counts.offline + ' 个时段';
  }

  function nodeDetailHtml(node) {
    const ping = (node.probe && node.probe.ping) || {};
    const peerapi = (node.probe && node.probe.peerapi) || {};
    const ssh = node.ssh || {};
    const isManual = node.source === 'manual';
    const sshPort = Number(node.ssh_port || 22);
    const pingValue = isManual ? '—' : (ping.ok ? latencyPlain(ping.latency_ms) : (node.online ? '无响应' : '未探测'));
    const pingTone = isManual ? 'is-off' : (ping.ok ? 'is-ok' : (node.online ? 'is-warn' : 'is-off'));
    const pingDetail = isManual ? '仅 Tailnet 节点' : (ping.ok ? pathLabel(ping.path) : (ping.error || 'tailscale ping'));
    const peerValue = isManual ? '—' : (peerapi.ok ? '成功' : (node.online ? '未通' : '未探测'));
    const peerTone = isManual ? 'is-off' : (peerapi.ok ? 'is-ok' : (node.online ? 'is-warn' : 'is-off'));
    const peerDetail = isManual ? '仅 Tailnet 节点' : (peerapi.port ? 'TCP ' + peerapi.port : '未公布端口');
    let sshValue = '未知';
    let sshTone = 'is-off';
    if (ssh.open === true) {
      sshValue = '开放';
      sshTone = 'is-ok';
    } else if (ssh.open === false) {
      sshValue = '未通';
      sshTone = 'is-warn';
    }
    const sshDetail = 'TCP ' + sshPort + (ssh.latency_ms != null ? ' · ' + latencyPlain(ssh.latency_ms) : '');
    const history = Array.isArray(node.history) ? node.history : [];
    let recorded = 0;
    const bars = [];
    for (let i = 0; i < 48; i += 1) {
      const entry = history[i];
      if (entry) {
        recorded += 1;
        bars.push('<span class="hist-seg ' + esc(entry.state) + '" title="' +
          esc(fmtDateTime(entry.bucket_ms) + ' · ' + statusLabel(entry.state)) + '" aria-hidden="true"></span>');
      } else {
        bars.push('<span class="hist-seg" aria-hidden="true"></span>');
      }
    }
    const lastSeen = node.online ? '当前在线' : (node.last_seen_ms ? fmtDateTime(node.last_seen_ms) : '未知');
    const checkTime = node.probe && node.probe.checked_at_ms ? fmtClock(node.probe.checked_at_ms) : '尚未探测';
    return (
      '<div class="detail-top">' +
      '<div>' +
      '<span class="detail-kicker">连接信息 · 点击复制</span>' +
      '<div class="copy-list">' +
      (isManual
        ? copyChip('ADDRESS', node.address || node.ipv4) + copyChip('SSH PORT', String(sshPort))
        : copyChip('TAILNET IP', node.ipv4) +
          copyChip('PUBLIC IP', node.public_ip) +
          copyChip('IPV6', node.ipv6) +
          copyChip('DNS', node.dns_name)) +
      '</div>' +
      '</div>' +
      '<div>' +
      '<span class="detail-kicker">本轮探测</span>' +
      '<div class="probe-snapshot">' +
      snapshotCell('PING', pingValue, pingTone, pingDetail) +
      snapshotCell('PEERAPI', peerValue, peerTone, peerDetail) +
      snapshotCell('SSH ' + sshPort, sshValue, sshTone, sshDetail) +
      '</div>' +
      '</div>' +
      '</div>' +
      '<dl class="detail-facts">' +
      '<div><dt>HOST</dt><dd title="' + esc(node.host_name || node.id) + '">' + esc(node.host_name || '—') + '</dd></div>' +
      '<div><dt>OS</dt><dd>' + esc(node.os || '—') + '</dd></div>' +
      '<div><dt>RELAY</dt><dd>' + esc(node.relay || '—') + '</dd></div>' +
      '<div><dt>LAST SEEN</dt><dd>' + esc(lastSeen) + '</dd></div>' +
      '</dl>' +
      '<div class="history-box">' +
      '<div class="history-head"><span>24H PROBE HISTORY</span><span>' + recorded + ' / 48 时段' +
      (recorded < 2 ? ' · 部署后开始积累' : '') + '</span></div>' +
      '<div class="history-bars" role="img" aria-label="' + esc(historySummary(history)) + '">' + bars.join('') + '</div>' +
      '<div class="history-axis"><span>−24h</span><span>−12h</span><span>现在</span></div>' +
      '</div>' +
      '<div class="detail-footer">' +
      '<span>最后探测 ' + esc(checkTime) + (node.latency_source ? ' · ' + esc(node.latency_source) : '') + '</span>' +
      '<span class="readonly-note">只读观测 · 不执行远程启停</span>' +
      '</div>'
    );
  }

  function nodeCardHtml(node) {
    const expanded = state.expanded.has(node.id);
    const panelId = 'detail-' + node.id.replace(/[^a-zA-Z0-9_-]/g, '-');
    const status = statusLabel(node.status);
    const isOffline = node.status === 'offline';
    const publicIp = node.public_ip || node.ipv4 || '—';
    const note = statusDescription(node);
    return (
      '<article class="node-card" data-node-id="' + esc(node.id) + '" data-status="' + esc(node.status) + '">' +
      '<div class="node-main">' +
      '<div class="node-header">' +
      '<div class="node-avatar" aria-hidden="true">' + ICON.orbit + '<span class="avatar-dot"></span></div>' +
      '<div class="node-identity">' +
      '<div class="node-title-row">' +
      '<h3 class="node-name">' + esc(node.display_name) + '</h3>' +
      (node.source === 'manual' ? '<span class="source-badge" title="通过管理面板手动添加">MANUAL</span>' : '') +
      '<span class="status-badge ' + esc(node.status) + '" title="' + esc(note) + '">' + esc(status) + '</span>' +
      '</div>' +
      '<p class="node-meta">' +
      '<span class="country-code">' + esc(node.country_code || '—') + '</span>' +
      '<span>' + esc(node.city || '未知位置') + '</span>' +
      '<span class="separator" aria-hidden="true">·</span>' +
      '<span>' + esc(node.provider || '未知提供商') + '</span>' +
      '<span class="separator" aria-hidden="true">·</span>' +
      '<span class="mono">' + esc(publicIp) + '</span>' +
      '</p>' +
      '</div>' +
      '<div class="node-actions">' +
      '<button class="node-toggle" type="button" aria-expanded="' + (expanded ? 'true' : 'false') + '" ' +
      'aria-controls="' + panelId + '" aria-label="' + (expanded ? '收起 ' : '展开 ') + esc(node.display_name) + ' 的节点详情">' +
      '<span>' + (expanded ? '收起' : '详情') + '</span>' + ICON.chevron +
      '</button>' +
      '</div>' +
      '</div>' +
      hostTelemetryHtml(node) +
      nodeMetricsHtml(node) +
      '</div>' +
      '<div class="node-detail" id="' + panelId + '"' + (expanded ? '' : ' hidden') + '>' +
      nodeDetailHtml(node) +
      '</div>' +
      '</article>'
    );
  }

  function fmtParts(ms) {
    const formatter = fmtParts.formatter || (fmtParts.formatter = new Intl.DateTimeFormat('en-CA', {
      timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'
    }));
    const out = {};
    formatter.formatToParts(new Date(ms)).forEach((part) => {
      if (part.type !== 'literal') out[part.type] = part.value;
    });
    return out;
  }

  function fmtClock(ms) {
    const p = fmtParts(ms);
    return pad2(p.hour) + ':' + pad2(p.minute) + ':' + pad2(p.second);
  }

  function fmtDateTime(ms) {
    const p = fmtParts(ms);
    return p.year + '-' + p.month + '-' + p.day + ' ' + pad2(p.hour) + ':' + pad2(p.minute);
  }

  function markerAria(node) {
    const latency = node.latency_ms != null ? '，延迟 ' + latencyPlain(node.latency_ms) : '';
    return node.display_name + '，' + (node.city || '未知位置') + '，' + statusLabel(node.status) + latency + '。点击查看节点详情';
  }

  function buildMapModel(data) {
    const nodeById = new Map((data.nodes || []).map((node) => [node.id, node]));
    const groupsMap = new Map();
    (data.nodes || []).forEach((node) => {
      if (node.lat == null || node.lon == null || node.lat === '' || node.lon === '') return;
      const lat = Number(node.lat);
      const lon = Number(node.lon);
      if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
      const known = node.city && node.city !== 'Unknown';
      const key = known ? node.city + '|' + (node.country_code || '') : 'unknown|' + lat.toFixed(2) + ',' + lon.toFixed(2);
      if (!groupsMap.has(key)) {
        groupsMap.set(key, { key, city: node.city || 'Unknown', country: node.country_code || '', nodes: [] });
      }
      groupsMap.get(key).nodes.push(node);
    });
    const groups = Array.from(groupsMap.values()).map((group) => {
      const count = group.nodes.length;
      group.lat = group.nodes.reduce((sum, node) => sum + Number(node.lat), 0) / count;
      group.lon = group.nodes.reduce((sum, node) => sum + Number(node.lon), 0) / count;
      group.allOffline = group.nodes.every((node) => node.status === 'offline');
      group.labelEl = null;
      group.x = 0;
      group.y = 0;
      return group;
    });
    const collector = data.collector || {};
    const baseLat = collector.lat == null ? NaN : Number(collector.lat);
    const baseLon = collector.lon == null ? NaN : Number(collector.lon);
    const hasCollector = Number.isFinite(baseLat) && Number.isFinite(baseLon);
    const links = [];
    if (hasCollector) {
      (data.nodes || []).forEach((node) => {
        if (!node.online) return;
        if (node.lat == null || node.lon == null || node.lat === '' || node.lon === '') return;
        const lat = Number(node.lat);
        const lon = Number(node.lon);
        if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
        links.push({
          nodeId: node.id,
          reachable: Boolean(node.reachable),
          rate_bps: Number((node.traffic && node.traffic.total_bps) || 0),
          lls: greatCircleLatLon(baseLat, baseLon, lat, lon, 44)
        });
      });
    }
    return { nodeById, groups, links, collector, hasCollector };
  }

  function prepareMapScene() {
    if (!state.data || !state.worldReady) return;
    state.mapModel = buildMapModel(state.data);
    renderMapLabels();
    syncMapCanvasSize(false);
    layoutMap();
    centerMapIfNeeded();
    els.mapLoading.hidden = true;
    drawMapOverlay(performance.now());
    startMapAnimation();
  }

  function renderMapLabels() {
    const model = state.mapModel;
    const layer = els.mapLabels;
    layer.innerHTML = '';
    state.nodeButtons = new Map();
    state.collectorButton = null;
    state.collectorLabelEl = null;
    hideTooltip();
    if (!model) return;
    const fragment = document.createDocumentFragment();

    model.groups.forEach((group) => {
      const label = document.createElement('div');
      label.className = 'map-city' + (group.allOffline ? ' is-offline' : '');
      label.textContent = group.city;
      if (group.nodes.length > 1) {
        const count = document.createElement('span');
        count.className = 'city-count';
        count.textContent = '×' + group.nodes.length;
        label.appendChild(count);
      }
      group.labelEl = label;
      fragment.appendChild(label);

      group.nodes.forEach((node) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'map-marker' + (state.expanded.has(node.id) ? ' is-selected' : '');
        button.dataset.nodeId = node.id;
        button.dataset.status = node.status;
        button.setAttribute('aria-label', markerAria(node));
        button.setAttribute('aria-pressed', state.expanded.has(node.id) ? 'true' : 'false');
        const core = document.createElement('span');
        core.className = 'marker-core';
        button.appendChild(core);
        button.addEventListener('mouseenter', () => showNodeTooltip(node.id, button));
        button.addEventListener('mouseleave', hideTooltip);
        button.addEventListener('focus', () => showNodeTooltip(node.id, button));
        button.addEventListener('blur', hideTooltip);
        button.addEventListener('click', () => openNode(node.id, true));
        state.nodeButtons.set(node.id, button);
        fragment.appendChild(button);
      });
    });

    if (model.hasCollector) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'map-marker collector-marker';
      button.setAttribute('aria-label', '观测点 ' + (model.collector.display_name || 'Collector') + '，' + (model.collector.city || '') + '，从这里主动探测所有在线节点');
      const core = document.createElement('span');
      core.className = 'marker-core';
      button.appendChild(core);
      button.addEventListener('mouseenter', () => showCollectorTooltip(button));
      button.addEventListener('mouseleave', hideTooltip);
      button.addEventListener('focus', () => showCollectorTooltip(button));
      button.addEventListener('blur', hideTooltip);
      button.addEventListener('click', () => {
        showToast('观测点：' + (model.collector.display_name || 'Collector') + ' · ' + (model.collector.city || '') + ' · ' + (model.collector.ip || ''));
      });
      state.collectorButton = button;
      fragment.appendChild(button);

      const label = document.createElement('div');
      label.className = 'map-city is-collector';
      label.textContent = (model.collector.display_name || 'Collector').toUpperCase() + ' · ' + String(model.collector.city || '').toUpperCase();
      state.collectorLabelEl = label;
      fragment.appendChild(label);
    }
    layer.appendChild(fragment);
  }

  function labelOffsets(group) {
    return CITY_LABEL_OFFSETS[group.key] || DEFAULT_LABEL_OFFSET;
  }

  function groupOffsets(count) {
    if (count <= 1) return [[0, 0]];
    if (count === 2) return [[-7, 0], [7, 0]];
    if (count === 3) return [[-8, -4], [8, -4], [0, 8]];
    const radius = 8 + Math.min(4, count - 3);
    return Array.from({ length: count }, (_, index) => {
      const angle = (Math.PI * 2 * index) / count - Math.PI / 2;
      return [Math.cos(angle) * radius, Math.sin(angle) * radius];
    });
  }

  function project(lat, lon, width, height) {
    const wrapped = ((((Number(lon) - MAP_CENTER_LON + 180) % 360) + 360) % 360) - 180;
    return {
      x: width / 2 + (wrapped / 360) * width,
      y: ((MAP_TOP_LAT - Number(lat)) / (MAP_TOP_LAT - MAP_BOTTOM_LAT)) * height
    };
  }

  function projectPoint(lat, lon) {
    return project(lat, lon, state.mapW, state.mapH);
  }

  function layoutMap() {
    if (!state.mapModel || !state.mapW || !state.mapH) return;
    state.positions = new Map();
    state.mapModel.groups.forEach((group) => {
      const anchor = projectPoint(group.lat, group.lon);
      group.x = anchor.x;
      group.y = anchor.y;
      const offsets = groupOffsets(group.nodes.length);
      group.nodes.forEach((node, index) => {
        const offset = offsets[index] || [0, 0];
        const pos = { x: anchor.x + offset[0], y: anchor.y + offset[1] };
        state.positions.set(node.id, pos);
        const button = state.nodeButtons.get(node.id);
        if (button) {
          button.style.left = pos.x.toFixed(1) + 'px';
          button.style.top = pos.y.toFixed(1) + 'px';
        }
      });
      const label = group.labelEl;
      if (label) {
        const offset = labelOffsets(group);
        label.style.left = (anchor.x + offset.dx).toFixed(1) + 'px';
        label.style.top = (anchor.y + offset.dy).toFixed(1) + 'px';
        const align = offset.align === 'right' ? '-100%' : (offset.align === 'center' ? '-50%' : '0%');
        label.style.transform = 'translate(' + align + ', -50%)';
      }
    });

    if (state.mapModel.hasCollector && state.collectorButton) {
      const cp = projectPoint(state.mapModel.collector.lat, state.mapModel.collector.lon);
      state.collectorPos = cp;
      state.collectorButton.style.left = cp.x.toFixed(1) + 'px';
      state.collectorButton.style.top = cp.y.toFixed(1) + 'px';
      if (state.collectorLabelEl) {
        state.collectorLabelEl.style.left = (cp.x + 18).toFixed(1) + 'px';
        state.collectorLabelEl.style.top = (cp.y - 22).toFixed(1) + 'px';
        state.collectorLabelEl.style.transform = 'translate(0%, -50%)';
      }
    } else {
      state.collectorPos = null;
    }
  }

  function centerMapIfNeeded() {
    if (state.mapCentered) return;
    const scroller = els.mapScroller;
    if (!scroller || scroller.scrollWidth <= scroller.clientWidth + 8) return;
    scroller.scrollLeft = (scroller.scrollWidth - scroller.clientWidth) / 2;
    state.mapCentered = true;
  }

  function syncMapCanvasSize(force) {
    if (!els.mapStage) return false;
    const width = Math.round(els.mapStage.clientWidth);
    const height = Math.round(els.mapStage.clientHeight);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (!force && width === state.mapW && height === state.mapH && dpr === state.mapDpr && state.mapBase) {
      return false;
    }
    state.mapW = width;
    state.mapH = height;
    state.mapDpr = dpr;
    els.mapCanvas.width = Math.max(1, Math.round(width * dpr));
    els.mapCanvas.height = Math.max(1, Math.round(height * dpr));
    state.mapCtx = els.mapCanvas.getContext('2d');
    if (state.worldReady && state.world && width && height) {
      buildMapBase();
    } else {
      state.mapBase = null;
    }
    return true;
  }

  function baseY(lat, height) {
    const clamped = clamp(Number(lat), MAP_BOTTOM_LAT, MAP_TOP_LAT);
    return ((MAP_TOP_LAT - clamped) / (MAP_TOP_LAT - MAP_BOTTOM_LAT)) * height;
  }

  function buildMapBase() {
    const width = state.mapW;
    const height = state.mapH;
    const dpr = state.mapDpr;
    if (!width || !height || !state.world) return;
    const base = document.createElement('canvas');
    base.width = Math.max(1, Math.round(width * dpr));
    base.height = Math.max(1, Math.round(height * dpr));
    const context = base.getContext('2d');
    context.setTransform(dpr, 0, 0, dpr, 0, 0);

    const ocean = context.createLinearGradient(0, 0, 0, height);
    ocean.addColorStop(0, '#0c1210');
    ocean.addColorStop(0.55, '#0a0f0d');
    ocean.addColorStop(1, '#080c0b');
    context.fillStyle = ocean;
    context.fillRect(0, 0, width, height);

    const warmGlow = context.createRadialGradient(width * 0.79, height * 0.22, 0, width * 0.79, height * 0.22, width * 0.45);
    warmGlow.addColorStop(0, 'rgba(255, 107, 44, 0.085)');
    warmGlow.addColorStop(0.45, 'rgba(255, 107, 44, 0.022)');
    warmGlow.addColorStop(1, 'rgba(255, 107, 44, 0)');
    context.fillStyle = warmGlow;
    context.fillRect(0, 0, width, height);

    const gridColor = 'rgba(223, 239, 225, 0.045)';
    context.lineWidth = 0.7;
    context.strokeStyle = gridColor;
    for (let lon = -30; lon <= 330; lon += 30) {
      const x = ((lon + 30) / 360) * width;
      context.beginPath();
      context.moveTo(x, 0);
      context.lineTo(x, height);
      context.stroke();
    }
    for (let lat = 60; lat >= -30; lat -= 30) {
      const y = ((MAP_TOP_LAT - lat) / (MAP_TOP_LAT - MAP_BOTTOM_LAT)) * height;
      context.beginPath();
      context.moveTo(0, y);
      context.lineTo(width, y);
      context.stroke();
    }
    // Pull the equator slightly brighter; the map is about connections, not borders.
    context.strokeStyle = 'rgba(226, 240, 226, 0.08)';
    context.beginPath();
    const equatorY = ((MAP_TOP_LAT - 0) / (MAP_TOP_LAT - MAP_BOTTOM_LAT)) * height;
    context.moveTo(0, equatorY);
    context.lineTo(width, equatorY);
    context.stroke();

    const paths = [];
    (state.world.polygons || []).forEach((polygon) => {
      const path = new Path2D();
      polygon.forEach((ring) => {
        let first = true;
        ring.forEach((point) => {
          const lon = Number(point[0]);
          const lat = Number(point[1]);
          if (!Number.isFinite(lon) || !Number.isFinite(lat)) return;
          const x = ((lon + 180) / 360) * width;
          const y = baseY(lat, height);
          if (first) {
            path.moveTo(x, y);
            first = false;
          } else {
            path.lineTo(x, y);
          }
        });
        path.closePath();
      });
      paths.push(path);
    });

    const landColors = ['#152019', '#121b16', '#17221b'];
    const shift = (MAP_CENTER_LON / 360) * width;
    context.save();
    for (let copy = 0; copy < 2; copy += 1) {
      context.save();
      context.translate(-shift + copy * width, 0);
      paths.forEach((path, index) => {
        context.fillStyle = landColors[index % landColors.length];
        context.fill(path, 'evenodd');
        context.strokeStyle = 'rgba(217, 236, 220, 0.115)';
        context.lineWidth = 0.58;
        context.stroke(path);
      });
      context.restore();
    }
    context.restore();

    // A light horizon haze keeps the map wide and quiet at the edges.
    const edge = context.createLinearGradient(0, 0, width, 0);
    edge.addColorStop(0, 'rgba(6, 9, 8, 0.26)');
    edge.addColorStop(0.14, 'rgba(6, 9, 8, 0)');
    edge.addColorStop(0.86, 'rgba(6, 9, 8, 0)');
    edge.addColorStop(1, 'rgba(6, 9, 8, 0.26)');
    context.fillStyle = edge;
    context.fillRect(0, 0, width, height);

    state.mapBase = base;
  }

  function toVector(lat, lon) {
    const phi = (lat * Math.PI) / 180;
    const lambda = (lon * Math.PI) / 180;
    const cosPhi = Math.cos(phi);
    return [cosPhi * Math.cos(lambda), cosPhi * Math.sin(lambda), Math.sin(phi)];
  }

  function greatCircleLatLon(lat1, lon1, lat2, lon2, steps) {
    const a = toVector(lat1, lon1);
    const b = toVector(lat2, lon2);
    const dot = clamp(a[0] * b[0] + a[1] * b[1] + a[2] * b[2], -1, 1);
    const omega = Math.acos(dot);
    const sinOmega = Math.sin(omega);
    const points = [];
    for (let i = 0; i < steps; i += 1) {
      const t = steps === 1 ? 0 : i / (steps - 1);
      let x;
      let y;
      let z;
      if (omega < 0.00001 || sinOmega < 0.0000001) {
        x = a[0] + (b[0] - a[0]) * t;
        y = a[1] + (b[1] - a[1]) * t;
        z = a[2] + (b[2] - a[2]) * t;
      } else {
        const wa = Math.sin((1 - t) * omega) / sinOmega;
        const wb = Math.sin(t * omega) / sinOmega;
        x = wa * a[0] + wb * b[0];
        y = wa * a[1] + wb * b[1];
        z = wa * a[2] + wb * b[2];
      }
      points.push({
        lat: (Math.atan2(z, Math.sqrt(x * x + y * y)) * 180) / Math.PI,
        lon: (Math.atan2(y, x) * 180) / Math.PI
      });
    }
    points[0] = { lat: lat1, lon: lon1 };
    points[points.length - 1] = { lat: lat2, lon: lon2 };
    return points;
  }

  function unwrapLinkPoints(lls, source, destination) {
    const width = state.mapW;
    const points = lls.map((ll) => projectPoint(ll.lat, ll.lon));
    for (let i = 1; i < points.length; i += 1) {
      while (points[i].x - points[i - 1].x > width / 2) points[i].x -= width;
      while (points[i].x - points[i - 1].x < -width / 2) points[i].x += width;
    }
    if (source) points[0] = source;
    if (destination) points[points.length - 1] = destination;
    return points;
  }

  function cumulativeLengths(points) {
    const cumulative = [0];
    for (let i = 1; i < points.length; i += 1) {
      const dx = points[i].x - points[i - 1].x;
      const dy = points[i].y - points[i - 1].y;
      cumulative.push(cumulative[i - 1] + Math.sqrt(dx * dx + dy * dy));
    }
    return cumulative;
  }

  function pointAt(points, cumulative, t) {
    const total = cumulative[cumulative.length - 1];
    if (!total) return points[0];
    const target = clamp(t, 0, 1) * total;
    let low = 1;
    let high = cumulative.length - 1;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (cumulative[middle] < target) low = middle + 1;
      else high = middle;
    }
    const before = points[low - 1];
    const after = points[low];
    const span = cumulative[low] - cumulative[low - 1] || 1;
    const fraction = (target - cumulative[low - 1]) / span;
    return {
      x: before.x + (after.x - before.x) * fraction,
      y: before.y + (after.y - before.y) * fraction
    };
  }

  function drawMapOverlay(time) {
    const ctx = state.mapCtx;
    const width = state.mapW;
    const height = state.mapH;
    const dpr = state.mapDpr;
    if (!ctx || !state.mapBase || !width || !height) return;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, els.mapCanvas.width, els.mapCanvas.height);
    ctx.drawImage(state.mapBase, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    const model = state.mapModel;
    if (!model) return;

    // Tiny spokes link the two nodes sharing a city to their geographic anchor.
    model.groups.forEach((group) => {
      if (group.nodes.length < 2) return;
      ctx.beginPath();
      group.nodes.forEach((node) => {
        const point = state.positions.get(node.id);
        if (point) {
          ctx.moveTo(group.x, group.y);
          ctx.lineTo(point.x, point.y);
        }
      });
      ctx.strokeStyle = 'rgba(225, 238, 225, 0.13)';
      ctx.lineWidth = 0.8;
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(group.x, group.y, 1.5, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(225, 238, 225, 0.34)';
      ctx.fill();
    });

    if (state.collectorPos) {
      const source = state.collectorPos;
      model.links.forEach((link) => {
        const destination = state.positions.get(link.nodeId);
        if (!destination) return;
        const points = unwrapLinkPoints(link.lls, source, destination);
        ctx.beginPath();
        ctx.moveTo(points[0].x, points[0].y);
        for (let i = 1; i < points.length; i += 1) ctx.lineTo(points[i].x, points[i].y);
        if (!link.reachable) {
          ctx.setLineDash([2, 6]);
          ctx.strokeStyle = 'rgba(255, 180, 94, 0.2)';
          ctx.lineWidth = 1;
          ctx.stroke();
          ctx.setLineDash([]);
          return;
        }
        const cumulative = cumulativeLengths(points);
        const flow = link.rate_bps >= FLOW_THRESHOLD_BPS;
        if (flow) {
          ctx.strokeStyle = 'rgba(255, 125, 67, 0.12)';
          ctx.lineWidth = 7;
          ctx.stroke();
        }
        ctx.strokeStyle = flow ? 'rgba(255, 143, 84, 0.58)' : 'rgba(255, 123, 67, 0.23)';
        ctx.lineWidth = flow ? 1.65 : 1.1;
        ctx.stroke();
        const count = flow ? 4 : 2;
        const speed = flow ? 0.18 : 0.095;
        const seed = Array.from(link.nodeId).reduce((sum, ch) => sum + ch.charCodeAt(0), 0) % 1000;
        for (let index = 0; index < count; index += 1) {
          const phase = seed * 0.013 + index / count;
          const raw = (time / 1000) * speed + phase;
          const fraction = raw - Math.floor(raw);
          for (let tail = 2; tail >= 0; tail -= 1) {
            const tt = fraction - tail * 0.011;
            if (tt < 0) continue;
            const point = pointAt(points, cumulative, tt);
            const radius = flow ? 2.25 - tail * 0.45 : 1.55 - tail * 0.35;
            const alpha = (flow ? 0.92 : 0.78) - tail * (flow ? 0.22 : 0.2);
            ctx.beginPath();
            ctx.arc(point.x, point.y, radius, 0, Math.PI * 2);
            ctx.fillStyle = flow
              ? 'rgba(255, 170, 108,' + alpha.toFixed(2) + ')'
              : 'rgba(255, 150, 98,' + alpha.toFixed(2) + ')';
            ctx.fill();
          }
        }
      });

      for (let ring = 0; ring < 2; ring += 1) {
        const phase = ((time / 1000 + ring * 1.3) % 3.2) / 3.2;
        ctx.beginPath();
        ctx.arc(source.x, source.y, 9 + phase * 19, 0, Math.PI * 2);
        ctx.strokeStyle = 'rgba(255, 126, 70,' + ((1 - phase) * 0.24).toFixed(3) + ')';
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }
  }

  function mapTick(time) {
    state.raf = 0;
    if (state.reduceMotion || !state.mapInView || document.hidden) return;
    drawMapOverlay(time);
    state.raf = window.requestAnimationFrame(mapTick);
  }

  function startMapAnimation() {
    if (!state.worldReady) return;
    if (state.reduceMotion) {
      drawMapOverlay(performance.now());
      return;
    }
    if (state.raf || !state.mapInView || document.hidden) return;
    state.raf = window.requestAnimationFrame(mapTick);
  }

  function stopMapAnimation() {
    if (state.raf) {
      window.cancelAnimationFrame(state.raf);
      state.raf = 0;
    }
  }

  function showNodeTooltip(nodeId, target) {
    const node = state.data ? (state.data.nodes || []).find((item) => item.id === nodeId) : null;
    if (!node) return;
    const tip = els.mapTooltip;
    state.tooltipNodeId = nodeId;
    tip.dataset.status = node.status;
    tip.innerHTML =
      '<div class="tip-top"><span class="tip-name">' + esc(node.display_name) + '</span>' +
      '<span class="tip-state">' + esc(statusLabel(node.status)) + '</span></div>' +
      '<div class="tip-row"><span>位置</span><b>' + esc((node.city || '—') + ' · ' + (node.country_code || '--')) + '</b></div>' +
      '<div class="tip-row"><span>延迟</span><b>' + esc(latencyPlain(node.latency_ms)) + '</b></div>' +
      '<div class="tip-row"><span>路径</span><b>' + esc(pathLabel(node.path)) + '</b></div>' +
      '<div class="tip-row"><span>' + (node.source === 'manual' ? 'ADDRESS' : 'Tailnet') + '</span><b>' + esc(node.source === 'manual' ? (node.address || node.ipv4) : node.ipv4) + '</b></div>' +
      '<div class="tip-hint">点击查看节点详情</div>';
    tip.hidden = false;
    positionTooltip(target);
  }

  function showCollectorTooltip(target) {
    if (!state.data) return;
    const collector = state.data.collector || {};
    const tip = els.mapTooltip;
    state.tooltipNodeId = null;
    tip.dataset.status = 'collector';
    tip.innerHTML =
      '<div class="tip-top"><span class="tip-name">' + esc(collector.display_name || 'Collector') + ' · 观测站</span>' +
      '<span class="tip-state">OBSERVING</span></div>' +
      '<div class="tip-row"><span>位置</span><b>' + esc((collector.city || '—') + ' · ' + (collector.country_code || '--')) + '</b></div>' +
      '<div class="tip-row"><span>Tailnet</span><b>' + esc(collector.ip || '—') + '</b></div>' +
      '<div class="tip-row"><span>采样间隔</span><b>' + Math.round(state.data.interval_seconds) + ' s</b></div>' +
      '<div class="tip-hint">所有在线节点都从这里探测</div>';
    tip.hidden = false;
    positionTooltip(target);
  }

  function positionTooltip(target) {
    const tip = els.mapTooltip;
    const stage = els.mapStage.getBoundingClientRect();
    const rect = target.getBoundingClientRect();
    const tipWidth = tip.offsetWidth;
    const tipHeight = tip.offsetHeight;
    let x = rect.left + rect.width / 2 - stage.left;
    let y = rect.top + rect.height / 2 - stage.top;
    x = clamp(x, tipWidth / 2 + 8, stage.width - tipWidth / 2 - 8);
    tip.classList.toggle('is-below', y < tipHeight + 28);
    tip.style.left = x.toFixed(1) + 'px';
    tip.style.top = y.toFixed(1) + 'px';
  }

  function hideTooltip() {
    if (!els.mapTooltip) return;
    els.mapTooltip.hidden = true;
    state.tooltipNodeId = null;
  }

  async function refreshNow() {
    if (state.refreshBusy) return;
    state.refreshBusy = true;
    els.refreshBtn.disabled = true;
    els.refreshBtn.classList.add('is-spinning');
    try {
      const payload = await fetchJson('/api/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      if (!payload || !payload.ok || !payload.state) throw new Error((payload && payload.error) || '刷新失败');
      setConnectionStatus('live', '手动采样完成');
      applyState(payload.state);
      showToast('已重新采样');
    } catch (error) {
      setConnectionStatus('error', error.message);
      showToast('刷新失败：' + error.message, true);
    } finally {
      state.refreshBusy = false;
      els.refreshBtn.disabled = false;
      els.refreshBtn.classList.remove('is-spinning');
    }
  }

  async function copyText(text, kind) {
    let ok = false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        ok = true;
      }
    } catch (_) {
      ok = false;
    }
    if (!ok) {
      try {
        const area = document.createElement('textarea');
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.top = '-1000px';
        area.style.left = '-1000px';
        document.body.appendChild(area);
        area.select();
        ok = document.execCommand('copy');
        area.remove();
      } catch (_) {
        ok = false;
      }
    }
    showToast(ok ? '已复制 ' + kind : '复制失败，请手动选择文本', !ok);
  }

  function showToast(message, isError) {
    els.toast.textContent = message;
    els.toast.classList.toggle('is-error', Boolean(isError));
    els.toast.classList.add('is-visible');
    if (state.toastTimer) window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
      els.toast.classList.remove('is-visible');
    }, 2600);
  }

  function setActiveTab(name) {
    if (!name) return;
    state.activeTab = name;
    els.tabs.forEach((tab) => {
      const active = tab.dataset.tab === name;
      tab.classList.toggle('is-active', active);
      if (active) tab.setAttribute('aria-current', 'location');
      else tab.removeAttribute('aria-current');
    });
  }

  function scheduleScrollSpy() {
    if (state.scrollSpyScheduled) return;
    state.scrollSpyScheduled = true;
    window.requestAnimationFrame(() => {
      state.scrollSpyScheduled = false;
      updateScrollSpy();
    });
  }

  function updateScrollSpy() {
    if (!els.sections || !els.sections.length) return;
    const probeY = window.innerHeight * 0.34;
    let current = els.sections[0].dataset.section;
    els.sections.forEach((section) => {
      if (section.getBoundingClientRect().top <= probeY) current = section.dataset.section;
    });
    if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4) {
      current = els.sections[els.sections.length - 1].dataset.section;
    }
    setActiveTab(current);
  }

  // The administrator console (manage.js) uses this tiny bridge to refresh
  // the dashboard after a node or setting changes.
  window.meridian = {
    refresh: refreshNow,
    fetchState: fetchState,
    toast: showToast
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
