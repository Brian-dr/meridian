(() => {
  'use strict';

  const els = {};
  const state = {
    auth: { loaded: false, configured: false, authenticated: false, csrf: null },
    admin: null,
    editingId: null,
    originalEndpoint: null,
    test: null,
    busy: false
  };

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[ch]));

  function cacheEls() {
    [
      'manageBtn', 'manageDialog', 'manageClose', 'manageNotice', 'manageLogin',
      'loginForm', 'adminPassword', 'manageBody', 'logoutBtn', 'settingsForm',
      'settingsInterval', 'settingsRetention', 'addNodeBtn', 'managedNodeList',
      'nodeForm', 'nodeFormTitle', 'nodeDisplayName', 'nodeAddress',
      'nodeUsername', 'nodePort', 'nodeIdentityFile', 'nodeCity', 'nodeCountry',
      'nodeLat', 'nodeLon', 'nodeProvider', 'nodeEnabled', 'nodeIdentityHint',
      'nodeTestBtn', 'nodeTestResult', 'fingerprintBox', 'fingerprintList',
      'trustCheck', 'nodeTestNote', 'nodeCancelBtn', 'nodeCancelTop',
      'nodeSaveBtn'
    ].forEach((id) => { els[id] = $(id); });
  }

  function setNotice(message, kind) {
    els.manageNotice.hidden = !message;
    els.manageNotice.textContent = message || '';
    els.manageNotice.className = 'manage-notice' + (kind ? ' is-' + kind : '');
  }

  function explainError(error) {
    if (error && error.name === 'AbortError') return '请求超时，请稍后重试';
    return (error && error.message) || '请求失败';
  }

  async function apiFetch(url, options = {}) {
    const timeout = options.timeoutMs || 20000;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeout);
    const fetchOptions = Object.assign({}, options, {
      cache: 'no-store',
      signal: controller.signal,
      headers: Object.assign({ Accept: 'application/json' }, options.headers || {})
    });
    delete fetchOptions.timeoutMs;
    if (options.body != null) fetchOptions.headers['Content-Type'] = 'application/json';
    try {
      const response = await fetch(url, fetchOptions);
      let payload = null;
      try { payload = await response.json(); } catch (_) { payload = null; }
      if (!response.ok) {
        const error = new Error((payload && payload.error) || ('HTTP ' + response.status));
        error.status = response.status;
        error.payload = payload;
        throw error;
      }
      return payload || {};
    } finally {
      window.clearTimeout(timer);
    }
  }

  function csrfHeaders() {
    return state.auth.csrf ? { 'X-Meridian-CSRF': state.auth.csrf } : {};
  }

  async function loadAuth() {
    const payload = await apiFetch('/api/auth');
    state.auth = {
      loaded: true,
      configured: Boolean(payload.configured),
      authenticated: Boolean(payload.authenticated),
      csrf: payload.csrf || null
    };
  }

  async function loadAdmin() {
    try {
      state.admin = await apiFetch('/api/admin');
      renderAdmin();
    } catch (error) {
      if (error.status === 401) {
        state.auth.authenticated = false;
        state.auth.csrf = null;
        state.admin = null;
        renderAuth();
        return;
      }
      throw error;
    }
  }

  function renderAuth() {
    const auth = state.auth;
    els.manageLogin.hidden = !auth.loaded || !auth.configured || auth.authenticated;
    els.manageBody.hidden = !auth.authenticated;
    if (!auth.loaded) return;
    if (!auth.configured) {
      setNotice(
        '管理功能未启用：请在服务器上设置 MERIDIAN_ADMIN_PASSWORD 并重启 Meridian。当前仍可查看只读监控。',
        'warn'
      );
    } else if (!auth.authenticated) {
      setNotice('请输入管理员口令以管理手动节点和采样设置。', 'info');
    } else {
      setNotice('', '');
    }
  }

  function renderAdmin() {
    if (!state.admin) return;
    const settings = state.admin.settings || {};
    const limits = state.admin.limits || {};
    els.settingsInterval.value = settings.interval_seconds != null ? settings.interval_seconds : 20;
    els.settingsRetention.value = settings.history_retention_days != null ? settings.history_retention_days : 7;
    if (limits.interval_seconds) {
      els.settingsInterval.min = String(limits.interval_seconds[0]);
      els.settingsInterval.max = String(limits.interval_seconds[1]);
    }
    if (limits.history_retention_days) {
      els.settingsRetention.min = String(limits.history_retention_days[0]);
      els.settingsRetention.max = String(limits.history_retention_days[1]);
    }
    const ssh = state.admin.ssh || {};
    els.nodeIdentityFile.placeholder = ssh.identity_file || '/path/to/id_ed25519';
    els.nodeIdentityHint.textContent = ssh.identity_file
      ? '全局 SSH 身份文件：' + ssh.identity_file + '。私钥路径留空时使用它；每台节点也可以单独指定。'
      : '当前没有设置全局 SSH 身份文件。请在私钥路径填写 Meridian 主机上的绝对路径，或先配置 config/host_metrics.json。';
    renderManagedNodes();
  }

  function renderManagedNodes() {
    const records = (state.admin && state.admin.nodes) || [];
    if (!records.length) {
      els.managedNodeList.innerHTML =
        '<div class="managed-empty">还没有手动节点。Tailscale 自动发现的节点仍会出现在主面板。</div>';
      return;
    }
    els.managedNodeList.innerHTML = records.map((node) => {
      const city = [node.city, node.country_code].filter(Boolean).map(esc).join(' · ');
      const location = node.lat != null && node.lon != null
        ? (city || '已设坐标') + ' · 已上地图'
        : (city || '未知位置') + ' · 未设地图坐标';
      const fingerprint = (node.host_key_fingerprints || []).length
        ? '主机指纹已确认'
        : '未确认主机指纹';
      return (
        '<article class="managed-node' + (node.enabled ? '' : ' is-disabled') + '" data-node-id="' + esc(node.id) + '">' +
        '<div class="managed-node-main">' +
        '<div class="managed-node-title"><strong>' + esc(node.display_name) + '</strong>' +
        (node.enabled ? '' : '<span class="managed-node-off">已停用</span>') +
        '<span class="managed-node-source">MANUAL</span></div>' +
        '<div class="managed-node-meta"><code>' + esc(node.username) + '@' + esc(node.address) + ':' + esc(node.port) + '</code></div>' +
        '<div class="managed-node-location">' + location + ' · ' + fingerprint + '</div>' +
        '</div>' +
        '<div class="managed-node-actions">' +
        '<button class="button button-quiet" type="button" data-action="edit">编辑</button>' +
        '<button class="button button-quiet manage-danger" type="button" data-action="delete">删除</button>' +
        '</div>' +
        '</article>'
      );
    }).join('');
  }

  async function openManage() {
    if (typeof els.manageDialog.showModal === 'function') {
      if (!els.manageDialog.open) els.manageDialog.showModal();
    } else if (!els.manageDialog.open) {
      els.manageDialog.setAttribute('open', '');
    }
    state.auth = { loaded: false, configured: false, authenticated: false, csrf: null };
    state.admin = null;
    els.manageLogin.hidden = true;
    els.manageBody.hidden = true;
    setNotice('正在读取管理状态…', 'info');
    try {
      await loadAuth();
      renderAuth();
      if (state.auth.authenticated) await loadAdmin();
      else if (state.auth.configured) els.adminPassword.focus();
    } catch (error) {
      setNotice('无法读取管理状态：' + explainError(error), 'error');
    }
  }

  function closeManage() {
    if (typeof els.manageDialog.close === 'function') els.manageDialog.close();
    else els.manageDialog.removeAttribute('open');
    resetNodeForm();
  }

  function readForm() {
    const numberOrNull = (value) => value === '' ? null : Number(value);
    return {
      display_name: els.nodeDisplayName.value.trim(),
      address: els.nodeAddress.value.trim(),
      username: els.nodeUsername.value.trim(),
      port: Number(els.nodePort.value),
      identity_file: els.nodeIdentityFile.value.trim(),
      city: els.nodeCity.value.trim(),
      country_code: els.nodeCountry.value.trim().toUpperCase(),
      provider: els.nodeProvider.value.trim(),
      lat: numberOrNull(els.nodeLat.value.trim()),
      lon: numberOrNull(els.nodeLon.value.trim()),
      enabled: els.nodeEnabled.checked
    };
  }

  function connectionSignature(fields) {
    return JSON.stringify([
      fields.address || '',
      String(fields.port || ''),
      fields.username || '',
      fields.identity_file || ''
    ]);
  }

  function resetNodeForm() {
    state.editingId = null;
    state.originalEndpoint = null;
    state.test = null;
    if (els.nodeForm) {
      els.nodeForm.hidden = true;
      els.nodeForm.reset();
      els.nodeSaveBtn.disabled = true;
      els.nodeTestResult.hidden = true;
      els.fingerprintBox.hidden = true;
      els.trustCheck.checked = false;
      els.addNodeBtn.disabled = false;
    }
  }

  function openNodeForm(record) {
    state.editingId = record ? record.id : null;
    state.originalEndpoint = record ? { address: record.address, port: Number(record.port) } : null;
    state.test = null;
    els.nodeForm.reset();
    els.nodeFormTitle.textContent = record ? '编辑节点' : '添加节点';
    els.nodeDisplayName.value = record ? record.display_name : '';
    els.nodeAddress.value = record ? record.address : '';
    els.nodeUsername.value = record ? record.username : '';
    els.nodePort.value = record ? String(record.port) : '22';
    els.nodeIdentityFile.value = record ? (record.identity_file || '') : '';
    els.nodeCity.value = record ? (record.city || '') : '';
    els.nodeCountry.value = record ? (record.country_code || '') : '';
    els.nodeLat.value = record && record.lat != null ? String(record.lat) : '';
    els.nodeLon.value = record && record.lon != null ? String(record.lon) : '';
    els.nodeProvider.value = record ? (record.provider || '') : '';
    els.nodeEnabled.checked = record ? Boolean(record.enabled) : true;
    els.nodeTestResult.hidden = true;
    els.nodeTestResult.textContent = '';
    els.nodeTestResult.className = 'node-test-result';
    els.fingerprintBox.hidden = true;
    els.trustCheck.checked = false;
    els.nodeTestNote.textContent = '测试可确认 SSH 连通性、认证与主机指纹，只读取 /proc 等只读信息。';
    els.nodeForm.hidden = false;
    els.addNodeBtn.disabled = true;
    updateSaveButton();
    window.setTimeout(() => {
      if (!els.nodeForm.hidden) els.nodeDisplayName.focus();
    }, 30);
  }

  function endpointChanged() {
    if (!state.editingId) return true;
    const current = readForm();
    return current.address !== state.originalEndpoint.address
      || Number(current.port) !== Number(state.originalEndpoint.port);
  }

  function updateSaveButton() {
    if (els.nodeForm.hidden) return;
    const needsTest = endpointChanged() || !state.editingId;
    const testOk = Boolean(
      state.test && state.test.authenticated && state.test.trusted
      && state.test.signature === connectionSignature(readForm())
    );
    els.nodeSaveBtn.disabled = needsTest ? !testOk : false;
  }

  function displayTest(result) {
    els.nodeTestResult.hidden = false;
    if (result.authenticated) {
      els.nodeTestResult.className = 'node-test-result is-ok';
      els.nodeTestResult.textContent =
        'SSH 认证成功 · ' + (result.hostname || 'hostname unknown') +
        (result.kernel ? ' · ' + result.kernel : '') +
        (result.duration_ms != null ? ' · ' + result.duration_ms + ' ms' : '');
    } else {
      els.nodeTestResult.className = 'node-test-result is-error';
      els.nodeTestResult.textContent = 'SSH 认证失败：' + (result.error || 'unknown error');
    }
    const keys = result.host_keys || [];
    els.fingerprintList.innerHTML = keys.map((key) => (
      '<li><code>' + esc(key.fingerprint) + '</code><span>' + esc(key.type) + '</span></li>'
    )).join('');
    els.fingerprintBox.hidden = keys.length === 0;
    els.trustCheck.checked = false;
    els.trustCheck.disabled = !result.authenticated;
    const trustLabel = els.trustCheck.closest('label');
    if (trustLabel) trustLabel.hidden = !result.authenticated;
  }

  async function testNode() {
    if (state.busy) return;
    if (!els.nodeForm.reportValidity()) return;
    const fields = readForm();
    state.busy = true;
    els.nodeTestBtn.disabled = true;
    els.nodeTestNote.textContent = '正在读取主机指纹并测试 SSH 连接…';
    try {
      const result = await apiFetch('/api/nodes/test', {
        method: 'POST',
        headers: csrfHeaders(),
        body: JSON.stringify(fields),
        timeoutMs: 45000
      });
      state.test = Object.assign({}, result, {
        signature: connectionSignature(fields),
        trusted: false
      });
      displayTest(state.test);
      els.nodeTestNote.textContent = '已取得主机指纹。核对后再勾选信任。';
    } catch (error) {
      state.test = null;
      els.fingerprintBox.hidden = true;
      els.nodeTestResult.hidden = false;
      els.nodeTestResult.className = 'node-test-result is-error';
      els.nodeTestResult.textContent = '测试失败：' + explainError(error);
      els.nodeTestNote.textContent = '请检查地址、端口、用户名和私钥路径后重试。';
    } finally {
      state.busy = false;
      els.nodeTestBtn.disabled = false;
      updateSaveButton();
    }
  }

  function softRefresh() {
    if (!window.meridian || !window.meridian.fetchState) return;
    [0, 900, 2200, 5000].forEach((delay) => {
      window.setTimeout(() => window.meridian.fetchState(), delay);
    });
  }

  async function saveNode(event) {
    event.preventDefault();
    if (state.busy) return;
    if (!els.nodeForm.reportValidity()) return;
    const fields = readForm();
    const creating = !state.editingId;
    const needsTest = creating || endpointChanged();
    const testMatches = state.test
      && state.test.signature === connectionSignature(fields);
    if (needsTest) {
      if (!testMatches || !state.test.authenticated) {
        setNotice('请先测试 SSH 连接并确认主机指纹。', 'warn');
        return;
      }
      if (!state.test.trusted) {
        setNotice('请核对主机指纹并勾选“确认信任”后再保存。', 'warn');
        return;
      }
    }
    if (testMatches && state.test.trusted && state.test.authenticated) {
      fields.host_key_fingerprints = state.test.fingerprints;
    }
    state.busy = true;
    els.nodeSaveBtn.disabled = true;
    try {
      const url = creating ? '/api/nodes' : '/api/nodes/' + encodeURIComponent(state.editingId);
      await apiFetch(url, {
        method: creating ? 'POST' : 'PATCH',
        headers: csrfHeaders(),
        body: JSON.stringify(fields),
        timeoutMs: 45000
      });
      setNotice(creating ? '节点已添加，正在刷新监控数据。' : '节点已保存。', 'ok');
      resetNodeForm();
      await loadAdmin();
      softRefresh();
    } catch (error) {
      if (error.status === 401) {
        state.auth.authenticated = false;
        state.auth.csrf = null;
        renderAuth();
      } else {
        setNotice('保存失败：' + explainError(error), 'error');
      }
    } finally {
      state.busy = false;
      updateSaveButton();
    }
  }

  async function deleteNode(nodeId) {
    const record = state.admin && (state.admin.nodes || []).find((node) => node.id === nodeId);
    if (!record) return;
    const ok = window.confirm(
      '删除手动节点“' + record.display_name + '”？\n\n' +
      '只会移除 Meridian 里的配置和主机指纹记录，不会改动远程服务器。'
    );
    if (!ok) return;
    try {
      await apiFetch('/api/nodes/' + encodeURIComponent(nodeId), {
        method: 'DELETE',
        headers: csrfHeaders(),
        body: '{}'
      });
      setNotice('节点已删除。', 'ok');
      await loadAdmin();
      softRefresh();
    } catch (error) {
      if (error.status === 401) {
        state.auth.authenticated = false;
        state.auth.csrf = null;
        renderAuth();
      } else {
        setNotice('删除失败：' + explainError(error), 'error');
      }
    }
  }

  async function saveSettings(event) {
    event.preventDefault();
    if (state.busy) return;
    const interval = Number(els.settingsInterval.value);
    const retention = Number(els.settingsRetention.value);
    state.busy = true;
    try {
      const payload = await apiFetch('/api/settings', {
        method: 'POST',
        headers: csrfHeaders(),
        body: JSON.stringify({
          interval_seconds: interval,
          history_retention_days: retention
        })
      });
      if (state.admin) state.admin.settings = payload.settings;
      setNotice('采样设置已保存。', 'ok');
      softRefresh();
    } catch (error) {
      if (error.status === 401) {
        state.auth.authenticated = false;
        state.auth.csrf = null;
        renderAuth();
      } else {
        setNotice('保存设置失败：' + explainError(error), 'error');
      }
    } finally {
      state.busy = false;
    }
  }

  async function logout() {
    try {
      await apiFetch('/api/auth/logout', {
        method: 'POST',
        headers: csrfHeaders(),
        body: '{}'
      });
    } catch (_) {
      // The local session is gone either way.
    }
    state.auth = { loaded: true, configured: state.auth.configured, authenticated: false, csrf: null };
    state.admin = null;
    resetNodeForm();
    renderAuth();
  }

  function bindUi() {
    els.manageBtn.addEventListener('click', openManage);
    els.manageClose.addEventListener('click', closeManage);
    els.manageDialog.addEventListener('click', (event) => {
      if (event.target === els.manageDialog) closeManage();
    });
    els.loginForm.addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        const payload = await apiFetch('/api/auth/login', {
          method: 'POST',
          body: JSON.stringify({ password: els.adminPassword.value })
        });
        state.auth = {
          loaded: true,
          configured: true,
          authenticated: true,
          csrf: payload.csrf
        };
        els.adminPassword.value = '';
        renderAuth();
        await loadAdmin();
      } catch (error) {
        setNotice(explainError(error), 'error');
      }
    });
    els.logoutBtn.addEventListener('click', logout);
    els.settingsForm.addEventListener('submit', saveSettings);
    els.addNodeBtn.addEventListener('click', () => openNodeForm(null));
    els.nodeCancelBtn.addEventListener('click', resetNodeForm);
    els.nodeCancelTop.addEventListener('click', resetNodeForm);
    els.nodeForm.addEventListener('submit', saveNode);
    els.nodeTestBtn.addEventListener('click', testNode);
    els.trustCheck.addEventListener('change', () => {
      if (state.test) state.test.trusted = els.trustCheck.checked;
      updateSaveButton();
    });
    els.nodeForm.addEventListener('input', () => {
      if (state.test && state.test.signature !== connectionSignature(readForm())) {
        state.test = null;
        els.trustCheck.checked = false;
        els.fingerprintBox.hidden = true;
        els.nodeTestResult.hidden = true;
        els.nodeTestNote.textContent = '连接参数已变更，请重新测试。';
      }
      updateSaveButton();
    });
    els.managedNodeList.addEventListener('click', (event) => {
      const button = event.target.closest('[data-action]');
      if (!button) return;
      const row = button.closest('[data-node-id]');
      if (!row) return;
      const nodeId = row.dataset.nodeId;
      if (button.dataset.action === 'edit') {
        const record = state.admin && (state.admin.nodes || []).find((node) => node.id === nodeId);
        if (record) openNodeForm(record);
      } else if (button.dataset.action === 'delete') {
        deleteNode(nodeId);
      }
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && els.manageDialog.open && !els.nodeForm.hidden) {
        // Keep the dialog open; Escape in the node form should only leave the form.
        event.preventDefault();
        resetNodeForm();
      }
    });
  }

  function init() {
    cacheEls();
    bindUi();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
