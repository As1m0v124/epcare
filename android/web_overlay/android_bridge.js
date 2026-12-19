/* EPCare Android Bridge & Mobile Enhancement Overlay */
(function () {
  'use strict';

  const isAndroidEmbedded =
    window.location.hostname === '127.0.0.1' &&
    (window.location.port === '18000' || typeof window.EPCareNative !== 'undefined');

  // 1) Override startFrames so MJPEG uses same-origin /stream.mjpg on Android instead of hardcoded :8001
  if (typeof window.startFrames === 'function') {
    window.startFrames = function (forceReconnect = false) {
      if (state.depthOn || document.hidden || state.view !== 'cockpit') return;
      const img = $('#frame');
      if (!img) return;
      if (!forceReconnect && img.src && img.src.includes('stream.mjpg')) return;
      if (state.frameRetryTimer) {
        clearTimeout(state.frameRetryTimer);
        state.frameRetryTimer = null;
      }
      const streamUrl = isAndroidEmbedded
        ? '/stream.mjpg'
        : `${window.location.protocol}//${window.location.hostname}:8001/stream.mjpg`;
      const play = () => {
        if (state.depthOn || document.hidden || state.view !== 'cockpit') return;
        setText($('#frameBadge'), isAndroidEmbedded ? 'EP直连 · H.264硬件解码流' : 'MJPEG · 实时流');
        img.src = streamUrl + '?t=' + Date.now();
      };
      img.onerror = () => {
        setText($('#frameBadge'), '图传重连中…');
        state.frameRetryTimer = setTimeout(play, 2000);
      };
      play();
    };
  }

  // 2) Inject Mobile Drawer Toggle + Bottom Quick Nav Bar
  function installMobileNavigation() {
    const headerLeft = document.querySelector('header .header-left');
    if (headerLeft && !$('#mobMenuBtn')) {
      const btn = document.createElement('button');
      btn.id = 'mobMenuBtn';
      btn.className = 'mob-menu-btn';
      btn.textContent = '☰';
      btn.onclick = () => document.body.classList.toggle('nav-open');
      headerLeft.prepend(btn);
    }

    if (!$('.mob-nav-backdrop')) {
      const bd = document.createElement('div');
      bd.className = 'mob-nav-backdrop';
      bd.onclick = () => document.body.classList.remove('nav-open');
      document.body.appendChild(bd);
    }

    if (!$('#mobBottomNav')) {
      const bar = document.createElement('div');
      bar.id = 'mobBottomNav';
      bar.className = 'mob-bottom-nav';
      const tabs = [
        ['dashboard', '📊', '总览'],
        ['cockpit', '🎮', '驾驶舱'],
        ['patrol', '🧭', '巡检'],
        ['find', '🔎', '找东西'],
        ['device', '📡', '直连/更新'],
      ];
      bar.innerHTML = tabs
        .map(([v, ico, txt]) => `<button data-v="${v}"><span class="ico">${ico}</span><span>${txt}</span></button>`)
        .join('');
      bar.querySelectorAll('button').forEach(b => {
        b.onclick = () => {
          document.body.classList.remove('nav-open');
          nav(b.dataset.v);
        };
      });
      document.body.appendChild(bar);
    }

    // Wrap nav() so mobile drawer closes and bottom bar highlights
    const origNav = window.nav;
    if (typeof origNav === 'function') {
      window.nav = function (v) {
        document.body.classList.remove('nav-open');
        origNav(v);
        $$('#mobBottomNav button').forEach(b => b.classList.toggle('on', b.dataset.v === state.view));
        if (state.view === 'device') {
          loadAndroidPanels();
        }
      };
    }

    // Prevent long-press context menu on D-pad and add haptic vibration
    $$('#dpad button, #armpad button, #grabpad button').forEach(b => {
      b.addEventListener('contextmenu', ev => ev.preventDefault());
      b.addEventListener('pointerdown', () => {
        if (window.EPCareNative && window.EPCareNative.haptic) {
          window.EPCareNative.haptic(18);
        }
      });
    });
  }

  // 3) Inject Android Hotspot Pairing, Mode/5070 Config & Dual-Layer Update Center into #v-device
  let _pairTimer = null;

  function installAndroidDeviceCards() {
    const devView = $('#v-device');
    if (!devView || $('#androidPairCard')) return;

    const anchor = devView.querySelector('h2');
    const wrapper = document.createElement('div');
    wrapper.innerHTML = `
      <div class="panel android-highlight" id="androidPairCard" style="margin-bottom:12px">
        <div class="row between row-tight">
          <h3>📡 手机热点独立直连 RoboMaster EP</h3>
          <span class="chip acc" id="epNetBadge">检测手机热点网卡…</span>
        </div>
        <div class="small" style="margin-bottom:8px">
          <b>步骤：</b>① 打开手机「个人热点」（建议 2.4GHz）→ ② 输入热点名称与密码点「生成配网二维码」→ ③ EP 拨至组网模式扫描二维码 → ④ 握手成功后一键直连。
        </div>
        <div class="row">
          <input id="apSsid" placeholder="手机热点名称 (SSID)" style="flex:1;min-width:140px">
          <input id="apPwd" placeholder="热点密码" type="password" style="flex:1;min-width:120px">
          <button class="btn-acc" onclick="startEpHotspotPair()">生成配网二维码</button>
        </div>
        <div class="row">
          <button class="btn-ok" onclick="scanEpRobots()">🔍 扫描热点内小车 (UDP 40926 / TCP 40923)</button>
          <input id="epManualIp" placeholder="小车 IP（如 192.168.43.x 或 192.168.2.1）" style="flex:1;min-width:150px">
          <button class="btn-acc" onclick="connectEpDirectIp()">直连该 IP</button>
        </div>
        <div id="epPairStatus" class="small" style="margin-top:6px">尚未开始热点配网。</div>
        <div id="epQrContainer" class="ep-qr-box" style="display:none">
          <img id="epQrImg" alt="DJI EP STA Pairing QR">
          <div class="small" id="epQrHint">请将手机屏幕对准 EP 摄像头（距离 15-30cm），等待滴声后自动完成握手。</div>
          <button class="btn-sm btn-ghost" onclick="stopEpHotspotPair()">关闭二维码</button>
        </div>
        <div id="epDiscoveredList" class="small" style="margin-top:6px"></div>
      </div>

      <div class="panel" id="androidConfigCard" style="margin-bottom:12px">
        <h3>⚙️ 运行模式 & 可选 5070 视觉推理配置</h3>
        <div class="row">
          <label class="small">运行模式：</label>
          <select id="cfgAppMode">
            <option value="standalone">📱 手机独立热点直连（无需 Mac）</option>
            <option value="remote_hub">🖥️ 远程连接 Mac Hub (:8000)</option>
          </select>
          <label class="small"><input type="checkbox" id="cfgLedgerOn" checked> 开启本地 LEDGER 3D 账本</label>
        </div>
        <div class="row">
          <input id="cfgInferUrl" placeholder="可选：Windows RTX 5070 推理地址（如 http://192.168.43.88:8010）" style="flex:1;min-width:200px">
          <input id="cfgInferKey" placeholder="推理 Key" style="width:140px">
        </div>
        <div class="row">
          <input id="cfgRemoteHub" placeholder="远程 Mac Hub 地址（如 http://192.168.1.100:8000）" style="flex:1;min-width:200px">
          <button class="btn-ok" onclick="saveAndroidConfig()">保存配置</button>
        </div>
        <div id="cfgSaveMsg" class="small"></div>
      </div>

      <div class="panel" id="androidUpdateCard" style="margin-bottom:12px">
        <div class="row between row-tight">
          <h3>🔄 在线更新中心（界面热更新 + APK 自更新）</h3>
          <span class="chip ok" id="updVerBadge">检查版本中…</span>
        </div>
        <div class="small" style="margin-bottom:6px">
          支持两层更新：<b>① 前端界面/阈值热更新</b>（3 秒生效免重装 APK，支持一键回滚）；<b>② 原生 APK 整包更新</b>（新增硬件/驱动能力时使用）。默认对接 GitHub，也可改填局域网 HTTP 清单地址。
        </div>
        <div class="row">
          <input id="updManifestUrl" placeholder="更新清单 update_manifest.json URL" style="flex:1;min-width:220px">
          <button class="btn-acc" onclick="checkAppUpdate()">检查更新</button>
        </div>
        <div class="row">
          <button class="btn-ok" id="btnApplyWebUpd" onclick="applyWebHotUpdate()" disabled>⚡ 应用界面热更新</button>
          <button class="btn-ghost" id="btnRollbackWeb" onclick="rollbackWebHotUpdate()">↩️ 回滚上个界面</button>
          <button class="btn-acc" id="btnDownloadApk" onclick="downloadNewApk()" disabled>📦 下载新版 APK</button>
          <button class="btn-ok" id="btnInstallApk" onclick="installDownloadedApk()" style="display:none">📲 立即安装 APK</button>
        </div>
        <div id="updMsg" class="small" style="margin-top:6px">点击「检查更新」获取最新清单。</div>
      </div>
    `;
    if (anchor && anchor.nextSibling) {
      devView.insertBefore(wrapper, anchor.nextSibling);
    } else {
      devView.prepend(wrapper);
    }
  }

  async function loadAndroidPanels() {
    if (!isAndroidEmbedded) return;
    installAndroidDeviceCards();
    try {
      const cfg = await fetch('/api/app/config').then(r => r.json());
      if ($('#apSsid') && !$('#apSsid').value) $('#apSsid').value = cfg.hotspot_ssid || '';
      if ($('#apPwd') && !$('#apPwd').value) $('#apPwd').value = cfg.hotspot_password || '';
      if ($('#epManualIp')) $('#epManualIp').value = cfg.last_ep_ip || '';
      if ($('#cfgAppMode')) $('#cfgAppMode').value = cfg.app_mode || 'standalone';
      if ($('#cfgInferUrl')) $('#cfgInferUrl').value = cfg.infer_url || '';
      if ($('#cfgInferKey')) $('#cfgInferKey').value = cfg.infer_key || 'epcare-demo-key';
      if ($('#cfgRemoteHub')) $('#cfgRemoteHub').value = cfg.remote_hub_url || '';
      if ($('#cfgLedgerOn')) $('#cfgLedgerOn').checked = cfg.ledger_enabled !== false;
      if ($('#updManifestUrl')) $('#updManifestUrl').value = cfg.update_manifest_url || '';

      const ifaces = cfg.interfaces || [];
      const hotspot = ifaces.find(x => x.hotspot) || ifaces[0];
      if ($('#epNetBadge')) {
        $('#epNetBadge').textContent = hotspot
          ? `本机 ${hotspot.name}: ${hotspot.ip}`
          : '未检测到局域网/热点 IP';
      }

      const u = cfg.updater || {};
      if ($('#updVerBadge')) {
        $('#updVerBadge').textContent = `APK v${u.app_version_name || '1.0.0'} · Web v${u.active_web_version || '1.0.0'}`;
      }
      if ($('#btnRollbackWeb')) {
        $('#btnRollbackWeb').disabled = !u.can_rollback_web;
      }
      if ($('#btnInstallApk') && u.downloaded_apk) {
        $('#btnInstallApk').style.display = 'inline-flex';
      }
    } catch (_) {}
  }

  window.openPairPanel = () => {
    installAndroidDeviceCards();
    loadAndroidPanels();
    $('#androidPairCard')?.scrollIntoView({ behavior: 'smooth' });
  };
  window.openUpdatePanel = () => {
    installAndroidDeviceCards();
    loadAndroidPanels();
    $('#androidUpdateCard')?.scrollIntoView({ behavior: 'smooth' });
  };

  window.startEpHotspotPair = async () => {
    const ssid = ($('#apSsid')?.value || '').trim();
    const password = $('#apPwd')?.value || '';
    if (!ssid) return toast('请先输入手机热点名称 (SSID)');
    try {
      const r = await fetch('/api/app/ep-pair/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ssid, password }),
      }).then(x => x.json());
      if (r.detail) throw new Error(r.detail);
      $('#epPairStatus').innerHTML = `<span class="chip acc">等待扫码</span> ${r.message}`;
      $('#epQrImg').src = '/api/app/ep-pair/qr.png?t=' + Date.now();
      $('#epQrContainer').style.display = 'flex';
      if (_pairTimer) clearInterval(_pairTimer);
      _pairTimer = setInterval(pollPairStatus, 1500);
    } catch (e) {
      toast('生成二维码失败：' + e.message);
    }
  };

  async function pollPairStatus() {
    try {
      const s = await fetch('/api/app/ep-pair/status').then(r => r.json());
      if (s.state === 'paired') {
        clearInterval(_pairTimer);
        _pairTimer = null;
        $('#epPairStatus').innerHTML = `<span class="chip ok">配网成功</span> ${s.message}`;
        $('#epQrContainer').style.display = 'none';
        if (s.robot_ip) {
          $('#epManualIp').value = s.robot_ip;
          toast(`EP 已入热点 ${s.robot_ip}，正在自动建立直连…`);
          connectEpDirectIp();
        }
      } else if (s.state === 'timeout' || s.state === 'error') {
        clearInterval(_pairTimer);
        _pairTimer = null;
        $('#epPairStatus').innerHTML = `<span class="chip warn">${s.state}</span> ${s.message}`;
      }
    } catch (_) {}
  }

  window.stopEpHotspotPair = async () => {
    if (_pairTimer) { clearInterval(_pairTimer); _pairTimer = null; }
    $('#epQrContainer').style.display = 'none';
    await fetch('/api/app/ep-pair/stop', { method: 'POST' }).catch(() => {});
  };

  window.scanEpRobots = async () => {
    $('#epDiscoveredList').textContent = '正在监听 UDP 40926 并并行扫描手机热点网段 TCP 40923…';
    try {
      const r = await fetch('/api/app/ep-discover', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ip: $('#epManualIp')?.value || '' }),
      }).then(x => x.json());
      const list = r.robots || [];
      if (!list.length) {
        $('#epDiscoveredList').innerHTML = '<span class="chip warn">未发现小车</span> 请确认手机热点已开且 EP 已连入热点（或直连 EP AP 热点 192.168.2.1）。';
        return;
      }
      $('#epManualIp').value = list[0].ip;
      $('#epDiscoveredList').innerHTML = list
        .map(it => `<span class="chip ok">${it.ip}</span> (${it.source}) <button class="btn-sm btn-ok" onclick="$('#epManualIp').value='${it.ip}';connectEpDirectIp()">一键直连</button>`)
        .join(' ');
      toast(`发现 ${list.length} 台 RoboMaster EP`);
    } catch (e) {
      $('#epDiscoveredList').textContent = '扫描失败：' + e.message;
    }
  };

  window.connectEpDirectIp = async () => {
    const ip = ($('#epManualIp')?.value || '').trim();
    try {
      toast(ip ? `正在直连 ${ip}:40923…` : '正在自动发现并直连 EP…');
      await api('/api/control/connect', { method: 'POST', body: JSON.stringify({ mode: 'real', ip }) });
      toast('✅ 手机直连 RoboMaster EP 成功！');
      pollState(true);
      loadDevice();
    } catch (e) {
      toast('直连失败：' + e.message);
    }
  };

  window.saveAndroidConfig = async () => {
    const body = {
      app_mode: $('#cfgAppMode').value,
      infer_url: $('#cfgInferUrl').value.trim(),
      infer_key: $('#cfgInferKey').value.trim() || 'epcare-demo-key',
      remote_hub_url: $('#cfgRemoteHub').value.trim(),
      ledger_enabled: $('#cfgLedgerOn').checked,
    };
    try {
      await fetch('/api/app/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      $('#cfgSaveMsg').innerHTML = '<span class="chip ok">已保存配置</span>';
      toast('配置已保存');
    } catch (e) {
      $('#cfgSaveMsg').textContent = '保存失败：' + e.message;
    }
  };

  window.checkAppUpdate = async () => {
    const manifest_url = ($('#updManifestUrl')?.value || '').trim();
    $('#updMsg').textContent = '正在拉取更新清单…';
    try {
      const r = await fetch('/api/app/update/check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ manifest_url }),
      }).then(x => x.json());
      if (r.detail) throw new Error(r.detail);
      const wb = (r.manifest && r.manifest.web_bundle) || {};
      const apk = (r.manifest && r.manifest.apk) || {};
      $('#btnApplyWebUpd').disabled = !wb.url;
      $('#btnDownloadApk').disabled = !apk.url;
      $('#updMsg').innerHTML =
        `<div>界面热更新：当前 v${r.current_web_version} → 远端 <b>v${wb.version || '—'}</b> ` +
        `<span class="chip ${r.web_update_available ? 'warn' : 'ok'}">${r.web_update_available ? '有新版本' : '已是最新'}</span> ${wb.notes || ''}</div>` +
        `<div style="margin-top:4px">原生 APK：当前 v${r.current_app_version_name}(${r.current_app_version_code}) → 远端 <b>v${apk.version_name || '—'}(${apk.version_code || '—'})</b> ` +
        `<span class="chip ${r.apk_update_available ? 'warn' : 'ok'}">${r.apk_update_available ? '可更新 APK' : '已是最新'}</span> ${apk.notes || ''}</div>`;
    } catch (e) {
      $('#updMsg').innerHTML = `<span class="chip bad">检查失败</span> ${e.message}`;
    }
  };

  window.applyWebHotUpdate = async () => {
    $('#updMsg').textContent = '正在下载 web_bundle.zip 并校验 SHA-256…';
    try {
      const r = await fetch('/api/app/update/apply-web', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      }).then(x => x.json());
      if (r.detail) throw new Error(r.detail);
      $('#updMsg').innerHTML = `<span class="chip ok">热更新成功</span> ${r.message}`;
      toast(r.message);
    } catch (e) {
      $('#updMsg').innerHTML = `<span class="chip bad">热更新失败</span> ${e.message}`;
    }
  };

  window.rollbackWebHotUpdate = async () => {
    try {
      const r = await fetch('/api/app/update/rollback-web', { method: 'POST' }).then(x => x.json());
      if (r.detail) throw new Error(r.detail);
      toast(r.message);
    } catch (e) {
      toast('回滚失败：' + e.message);
    }
  };

  window.downloadNewApk = async () => {
    $('#updMsg').textContent = '正在下载新版 APK 并校验 SHA-256…';
    try {
      const r = await fetch('/api/app/update/download-apk', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      }).then(x => x.json());
      if (r.detail) throw new Error(r.detail);
      $('#btnInstallApk').style.display = 'inline-flex';
      $('#updMsg').innerHTML = `<span class="chip ok">下载校验通过</span> ${r.file} (${(r.size_bytes / 1048576).toFixed(2)} MB) · 请点「立即安装 APK」`;
      toast('APK 下载完成');
    } catch (e) {
      $('#updMsg').innerHTML = `<span class="chip bad">下载失败</span> ${e.message}`;
    }
  };

  window.installDownloadedApk = async () => {
    if (window.EPCareNative && window.EPCareNative.installDownloadedApk) {
      window.EPCareNative.installDownloadedApk();
      return;
    }
    await fetch('/api/app/update/install-apk', { method: 'POST' }).catch(() => {});
  };

  // Auto-init after DOM ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      installMobileNavigation();
      if (isAndroidEmbedded) installAndroidDeviceCards();
    });
  } else {
    installMobileNavigation();
    if (isAndroidEmbedded) installAndroidDeviceCards();
  }
})();
