/* EPCare Web GUI — Modular, High-Performance Frontend */
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];

const state = {
  me: null,
  view: 'dashboard',
  depthOn: false,
  gear: 'mid',
  lastRobotState: null,
  anchor: null,
  stateTimer: null,
  stateInFlight: false,
  frameRetryTimer: null,
};

// ---------- DOM Diff Helpers (Zero Layout Thrash) ----------
function setText(el, val) {
  if (!el) return;
  const s = String(val ?? '');
  if (el.textContent !== s) el.textContent = s;
}
function setClass(el, cls) {
  if (!el) return;
  if (el.className !== cls) el.className = cls;
}
function setDisplay(el, d) {
  if (!el) return;
  if (el.style.display !== d) el.style.display = d;
}

// ---------- Ultra-Light Frontend Event Logger ----------
const CLIENT_LOG = '/api/client-log';
const CLIENT_ID = (window.crypto && crypto.randomUUID)
  ? crypto.randomUUID()
  : ('c' + Date.now() + Math.random().toString(16).slice(2));
const QUIET_LOG_PATHS = new Set([
  '/api/control/state', '/api/control/drive_hold', '/api/control/stop_drive',
  '/api/control/arm_hold', '/api/control/stop_arm', '/api/patrol/anchor',
]);
let LOG_QUEUE = [];

function logEvent(kind, data = {}) {
  try {
    LOG_QUEUE.push({ ts: new Date().toISOString(), client: CLIENT_ID, kind, view: state.view, data });
    if (LOG_QUEUE.length >= 25) flushLogs();
  } catch (_) {}
}
function flushLogs(beacon = false) {
  if (!LOG_QUEUE.length) return;
  const events = LOG_QUEUE.splice(0, 50);
  const body = JSON.stringify({ events });
  try {
    if (beacon && navigator.sendBeacon) {
      navigator.sendBeacon(CLIENT_LOG, new Blob([body], { type: 'application/json' }));
      return;
    }
    fetch(CLIENT_LOG, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body, keepalive: true }).catch(() => {});
  } catch (_) {}
}
setInterval(() => { if (!document.hidden) flushLogs(); }, 10000);
window.addEventListener('beforeunload', () => flushLogs(true));
window.addEventListener('error', e => logEvent('js_error', {
  message: String(e.message || '').slice(0, 300),
  source: String(e.filename || '').slice(0, 200),
  line: e.lineno, col: e.colno,
}));
window.addEventListener('unhandledrejection', e => logEvent('promise_rejection', {
  reason: String(e.reason || '').slice(0, 300),
}));

// ---------- Toast & API ----------
function toast(t) {
  const el = $('#toast');
  el.textContent = t;
  el.style.display = 'block';
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.style.display = 'none'; }, 2600);
}

async function api(path, opt = {}) {
  const t0 = performance.now();
  const method = (opt.method || 'GET').toUpperCase();
  let status = 0, rid = '';
  try {
    const r = await fetch(path, {
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      ...opt,
    });
    status = r.status;
    rid = r.headers.get('X-Request-ID') || '';
    if (r.status === 401) { showLogin(); throw new Error('未登录'); }
    if (!r.ok) { const t = await r.text(); throw new Error(t.slice(0, 300)); }
    return (r.headers.get('content-type') || '').includes('json') ? r.json() : r.blob();
  } catch (e) {
    if (status === 0) logEvent('api_network_error', { method, path, error: String(e.message || e).slice(0, 300) });
    throw e;
  } finally {
    if (status >= 400 || !QUIET_LOG_PATHS.has(path.split('?')[0])) {
      logEvent('api', { method, path, status, ms: Math.round(performance.now() - t0), rid });
    }
  }
}

// ---------- Auth & Navigation ----------
function showLogin() {
  stopFrames();
  stopStatePolling();
  setDisplay($('#app'), 'none');
  setDisplay($('#login'), 'flex');
}

async function login() {
  try {
    await api('/api/login', {
      method: 'POST',
      body: JSON.stringify({ username: $('#lu').value.trim(), password: $('#lp').value }),
    });
    setDisplay($('#login'), 'none');
    setDisplay($('#app'), 'block');
    state.me = await api('/api/me');
    setText($('#who'), `${state.me.username} · ${state.me.role}`);
    logEvent('login', { ok: true, role: state.me.role });
    nav('dashboard');
    startStatePolling();
  } catch (e) {
    logEvent('login', { ok: false, error: String(e.message || e).slice(0, 200) });
    toast('登录失败：' + e.message);
  }
}

async function logout() {
  try { await api('/api/logout', { method: 'POST' }); } catch (_) {}
  logEvent('logout');
  showLogin();
}

function toggleAside() {
  const lay = $('#appLayout');
  if (window.innerWidth <= 1220) {
    lay.classList.toggle('aside-open');
  } else {
    lay.classList.toggle('aside-hidden');
  }
}

const VIEW_LOADERS = {
  dashboard: loadDashboard,
  cockpit: loadCockpit,
  patrol: loadPatrol,
  find: () => {},
  rules: loadRules,
  rooms: loadRooms,
  alerts: loadAlerts,
  eval: loadEval,
  datahub: loadDataHub,
  evalhub: loadEvalHub,
  device: loadDevice,
  audit: loadAudit,
};

function nav(v) {
  if (!VIEW_LOADERS[v]) v = 'dashboard';
  state.view = v;
  logEvent('nav', { view: v });
  if (v !== 'cockpit') {
    stopAll();
    stopFrames();
  }
  $$('#nav a').forEach(a => a.classList.toggle('on', a.dataset.v === v));
  $$('.view').forEach(s => s.classList.toggle('on', s.id === 'v-' + v));
  VIEW_LOADERS[v]();
}
$$('#nav a').forEach(a => { a.onclick = () => nav(a.dataset.v); });

// ---------- Visibility-Aware Polling & MJPEG Lifecycle ----------
function stopStatePolling() {
  if (state.stateTimer) { clearInterval(state.stateTimer); state.stateTimer = null; }
}
function startStatePolling() {
  stopStatePolling();
  pollState(true);
  state.stateTimer = setInterval(() => {
    if (document.hidden) return;
    // 只在需要实时状态的视图按 2s 轮询，其他静态页放慢到低频（不抢占资源）
    pollState(false);
  }, 2000);
}

function stopFrames() {
  if (state.frameRetryTimer) { clearTimeout(state.frameRetryTimer); state.frameRetryTimer = null; }
  const img = $('#frame');
  if (img && img.src && img.src.includes('stream.mjpg')) {
    img.onerror = null;
    img.removeAttribute('src');
  }
  setText($('#frameBadge'), 'MJPEG · 已暂停');
}

function startFrames(forceReconnect = false) {
  if (state.depthOn || document.hidden || state.view !== 'cockpit') return;
  const img = $('#frame');
  if (!img) return;
  if (!forceReconnect && img.src && img.src.includes('stream.mjpg')) return;
  if (state.frameRetryTimer) { clearTimeout(state.frameRetryTimer); state.frameRetryTimer = null; }
  const play = () => {
    if (state.depthOn || document.hidden || state.view !== 'cockpit') return;
    setText($('#frameBadge'), 'MJPEG · 实时流');
    img.src = 'http://127.0.0.1:8001/stream.mjpg?t=' + Date.now();
  };
  img.onerror = () => {
    setText($('#frameBadge'), 'MJPEG · 重连中…');
    state.frameRetryTimer = setTimeout(play, 2000);
  };
  play();
}

function refreshFrame(force = false) {
  if (state.depthOn) return;
  startFrames(force);
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    stopAll();
    stopFrames();
  } else if (state.me) {
    pollState(true);
    if (state.view === 'cockpit') startFrames(true);
  }
});

// ---------- Robot State HUD & Diff Rendering ----------
const GRIP_LABEL = { opened: '已张开', closed: '已闭合', normal: '中间态' };

async function pollState(force = false) {
  if (state.stateInFlight) return;
  if (!force && (pressed.size > 0 || armPressed.size > 0)) return; // 遥控按住时零抢占
  state.stateInFlight = true;
  try {
    const st = await api('/api/control/state');
    state.lastRobotState = st;
    const chip = $('#robotChip');
    setText(chip, '机器人：' + (st.connected ? `已连接 (${st.mode})` : '未连接'));
    setClass(chip, 'chip ' + (st.connected ? 'ok' : ''));

    const batChip = $('#batChip');
    if (st.connected && st.battery != null) {
      setDisplay(batChip, 'inline-flex');
      setText(batChip, `🔋 ${st.battery}%`);
      setClass(batChip, 'chip ' + (st.battery < 25 ? 'bad' : (st.battery < 45 ? 'warn' : 'ok')));
    } else {
      setDisplay(batChip, 'none');
    }

    const on = !!st.estop;
    setDisplay($('#estopChip'), on ? 'inline-flex' : 'none');
    setDisplay($('#clearEstopBtn'), on ? 'inline-flex' : 'none');
    setDisplay($('#estopBanner'), on ? 'flex' : 'none');

    // Cockpit HUD
    if (state.view === 'cockpit') {
      const modeEl = $('#cockpitMode');
      setDisplay(modeEl, st.connected ? 'inline-flex' : 'none');
      setText(modeEl, st.mode || '');
      setText($('#hudBat'), st.battery != null ? `${st.battery}%` : '—');
      setText($('#hudYaw'), st.chassis_yaw != null ? `${Number(st.chassis_yaw).toFixed(1)}°` : '—');
      setText($('#hudArm'), st.arm_pos ? `[${st.arm_pos[0]}, ${st.arm_pos[1]}]` : '—');
      setText($('#hudGrip'), GRIP_LABEL[st.gripper_status] || st.gripper_status || '—');
      setText($('#hudAge'), st.telemetry_age_s != null ? `${st.telemetry_age_s}s` : '—');
      if (state.anchor && state.anchor.has_anchor && st.chassis_pos && state.anchor.anchor && state.anchor.anchor.chassis_pos) {
        const a = state.anchor.anchor.chassis_pos;
        const d = Math.hypot(st.chassis_pos[0] - a[0], st.chassis_pos[1] - a[1]);
        setText($('#hudHome'), `${d.toFixed(2)}m`);
      } else {
        setText($('#hudHome'), '未设基准');
      }
      const box = $('#stateBox');
      const txt = st.connected
        ? `模式：${st.mode} · 限速 ${st.speed_limit} m/s · 单步 ${st.max_move} m · 臂限幅 ±${st.arm_limit_mm}mm` +
          (st.last_error ? ` · ⚠️ ${st.last_error}` : ' · 状态正常')
        : '未连接。到「设备与安全」页连接真机或回放模式。';
      setText(box, txt);
    }

    if (state.view === 'device') {
      setText($('#deviceState'), JSON.stringify(st, null, 2));
    }
    if (state.view === 'patrol' && state.anchor && state.anchor.has_anchor) {
      renderAnchorRelative(st);
    }
  } catch (_) {
    setText($('#robotChip'), '控制服务不可用');
    setClass($('#robotChip'), 'chip bad');
  } finally {
    state.stateInFlight = false;
  }
}

async function toggleDepth() {
  state.depthOn = !state.depthOn;
  if (state.depthOn) {
    stopFrames();
    setText($('#depthBtn'), '📷 返回实拍');
    setText($('#frameBadge'), 'DA-V2 · 深度图');
    try {
      const b = await api('/api/depth.jpg');
      $('#frame').src = URL.createObjectURL(b);
    } catch (e) {
      toast('深度图失败：' + e.message);
    }
  } else {
    setText($('#depthBtn'), '🌈 深度图');
    startFrames(true);
  }
}

const ZONE_META = {
  grasp_ready: { label: '可夹取', cls: 'ok', color: '#10b981' },
  ground_target: { label: '地面目标', cls: 'acc', color: '#3b82f6' },
  alert_large: { label: '大件告警', cls: 'warn', color: '#f59e0b' },
  background: { label: '背景', cls: '', color: '#94a3b8' },
};

async function runDetect() {
  const q = $('#cq').value.trim() || '水瓶 纸箱 收纳包';
  const filter_bg = $('#cqFilterBg') ? $('#cqFilterBg').checked : true;
  try {
    const r = await api('/api/detect', { method: 'POST', body: JSON.stringify({ query: q, filter_bg, max_dist_m: 2.2 }) });
    const bgInfo = r.filtered_count ? ` · <span class="chip">已过滤背景 ${r.filtered_count} 个</span>` : '';
    $('#detBox').innerHTML = `<div class="small">提示词：${r.prompt}${bgInfo}</div>` +
      (r.items.length
        ? r.items.map(i => {
          const zm = ZONE_META[i.zone] || ZONE_META.ground_target;
          return `<div style="margin-top:3px"><span class="chip ${zm.cls}">${zm.label}</span> <b>${i.label}</b> · 分数 ${i.score}${i.dist_m ? ` · <b>≈${i.dist_m}m</b>` : ''}${i.est_width_cm ? ` · 宽≈${i.est_width_cm}cm` : ''}</div>`;
        }).join('')
        : '<div class="small" style="margin-top:4px">前景地面无匹配目标（远墙背景已自动滤除）。</div>');
    requestAnimationFrame(() => drawBoxes(r.items));
    toast(`前景 ${r.count} 个${r.filtered_count ? `（已滤背景 ${r.filtered_count} 个）` : ''}`);
    document.activeElement && document.activeElement.blur();
  } catch (e) { toast('检测失败：' + e.message); }
}

function drawBoxes(items) {
  const img = $('#frame'), cv = $('#overlay');
  if (!img || !cv) return;
  cv.width = img.clientWidth;
  cv.height = img.clientHeight;
  const ctx = cv.getContext('2d');
  ctx.clearRect(0, 0, cv.width, cv.height);
  const nw = img.naturalWidth || 640, nh = img.naturalHeight || 360;
  // object-fit: contain 偏移换算
  const scale = Math.min(cv.width / nw, cv.height / nh);
  const ox = (cv.width - nw * scale) / 2, oy = (cv.height - nh * scale) / 2;
  ctx.lineWidth = 2;
  ctx.font = '12px sans-serif';
  items.forEach(i => {
    const [x1, y1, x2, y2] = i.box.map(Number);
    const rx = ox + x1 * scale, ry = oy + y1 * scale;
    const rw = (x2 - x1) * scale, rh = (y2 - y1) * scale;
    const zm = ZONE_META[i.zone] || ZONE_META.ground_target;
    ctx.setLineDash(i.zone === 'background' ? [5, 4] : []);
    ctx.strokeStyle = zm.color;
    ctx.strokeRect(rx, ry, rw, rh);
    ctx.setLineDash([]);
    const label = `[${zm.label}] ${i.label} ${i.score}${i.dist_m ? ' ' + i.dist_m + 'm' : ''}`;
    const tw = ctx.measureText(label).width + 8;
    ctx.fillStyle = zm.color;
    ctx.fillRect(rx, Math.max(0, ry - 18), tw, 18);
    ctx.fillStyle = '#03120c';
    ctx.fillText(label, rx + 4, Math.max(13, ry - 5));
  });
}

async function captureRangingShot(refreshHub = false) {
  try {
    const r = await api('/api/data-hub/capture', { method: 'POST', body: JSON.stringify({ tag: 'ep' }) });
    toast(`📸 已抓拍入库：${r.file}`);
    if (refreshHub || state.view === 'datahub') {
      await loadDataHub();
      if ($('#dhImg')) { $('#dhImg').value = r.file; dhPickImage(); }
    }
  } catch (e) { toast('抓拍失败：' + e.message); }
}

async function estop() {
  stopAll();
  try {
    await api('/api/control/estop', { method: 'POST' });
    toast('⛔ 已急停（全部动作已中止）');
  } catch (e) { toast('急停失败：' + e.message); }
  pollState(true);
}
async function clearEstop() {
  try {
    await api('/api/control/clear-estop', { method: 'POST' });
    toast('✅ 急停已解除，可以继续操控');
  } catch (e) { toast('解除失败（需管理员）：' + e.message); }
  pollState(true);
}

// ---------- Low-Latency Chassis, Arm & Gripper Control ----------
const pressed = new Set();
let lastDrive = '';
let driveHb = null;
let driveSeq = 0;

function nextDriveSeq() {
  driveSeq = Math.max(driveSeq + 1, Date.now() * 100);
  return driveSeq;
}

function setGear(g) {
  state.gear = g;
  $$('#gearSeg button').forEach(b => b.classList.toggle('on', b.dataset.gear === g));
  document.activeElement && document.activeElement.blur();
  if (pressed.size > 0) sendDrive();
}

function driveBody() {
  const g = state.gear || 'mid';
  const sp = g === 'slow' ? 0.2 : (g === 'fast' ? 0.5 : 0.35);
  const zs = g === 'slow' ? 25 : (g === 'fast' ? 55 : 40);
  return {
    x: (pressed.has('w') ? sp : 0) - (pressed.has('s') ? sp : 0),
    y: (pressed.has('d') ? sp : 0) - (pressed.has('a') ? sp : 0),
    // RoboMaster SDK drive_speed: +z 为顺时针右转(E)，-z 为逆时针左转(Q)
    z: (pressed.has('e') ? zs : 0) - (pressed.has('q') ? zs : 0),
  };
}

function syncDriveKeyHighlight() {
  $$('#dpad button[data-dir]').forEach(b => b.classList.toggle('active', pressed.has(b.dataset.dir)));
}

async function sendDrive() {
  syncDriveKeyHighlight();
  const b = driveBody();
  const key = JSON.stringify(b);
  const moving = !!(b.x || b.y || b.z);
  if (key === lastDrive) return;
  lastDrive = key;
  const seq = nextDriveSeq();
  setText($('#keyState'), `底盘：x=${b.x.toFixed(2)} y=${b.y.toFixed(2)} z=${b.z.toFixed(0)} ${moving ? '（按住中）' : '（已停）'}`);
  try {
    if (moving) {
      await api('/api/control/drive_hold', { method: 'POST', body: JSON.stringify({ ...b, seq }) });
      if (!driveHb) {
        driveHb = setInterval(() => {
          const nb = driveBody();
          if (nb.x || nb.y || nb.z) {
            api('/api/control/drive_hold', { method: 'POST', body: JSON.stringify({ ...nb, seq: nextDriveSeq() }) }).catch(() => {});
          }
        }, 350);
      }
    } else {
      if (driveHb) { clearInterval(driveHb); driveHb = null; }
      await api('/api/control/stop_drive', { method: 'POST', body: JSON.stringify({ seq }) });
    }
  } catch (err) {
    lastDrive = '';
    const m = '' + err.message;
    if (m.includes('423') || m.includes('急停')) toast('急停中：先点右上角「解除急停」');
    else toast('遥控失败：' + m);
    setText($('#keyState'), '遥控失败：' + m);
  }
}

function stopAll() {
  const wasMoving = pressed.size > 0 || !!driveHb;
  pressed.clear();
  lastDrive = '';
  syncDriveKeyHighlight();
  if (driveHb) { clearInterval(driveHb); driveHb = null; }
  if (wasMoving) {
    api('/api/control/stop_drive', { method: 'POST', body: JSON.stringify({ seq: nextDriveSeq() }) }).catch(() => {});
  }
  armStopAll();
}

const armPressed = new Set();
let lastArm = '', armHb = null;

function syncArmKeyHighlight() {
  $$('#armpad button[data-arm]').forEach(b => b.classList.toggle('active', armPressed.has(b.dataset.arm)));
}

function armBody() {
  return {
    dx_mm: (armPressed.has('xp') ? 14 : 0) - (armPressed.has('xm') ? 14 : 0),
    dy_mm: (armPressed.has('yp') ? 14 : 0) - (armPressed.has('ym') ? 14 : 0),
  };
}

async function sendArm() {
  syncArmKeyHighlight();
  const b = armBody();
  const key = JSON.stringify(b);
  const moving = !!(b.dx_mm || b.dy_mm);
  if (key === lastArm) return;
  lastArm = key;
  setText($('#keyState'), `机械臂：dx=${b.dx_mm} dy=${b.dy_mm} ${moving ? '（连动中）' : '（已停）'}`);
  try {
    if (moving) {
      await api('/api/control/arm_hold', { method: 'POST', body: JSON.stringify(b) });
      if (!armHb) {
        armHb = setInterval(() => {
          const nb = armBody();
          if (nb.dx_mm || nb.dy_mm) {
            api('/api/control/arm_hold', { method: 'POST', body: JSON.stringify(nb) }).catch(() => {});
          }
        }, 350);
      }
    } else {
      if (armHb) { clearInterval(armHb); armHb = null; }
      await api('/api/control/stop_arm', { method: 'POST' });
    }
  } catch (e) {
    lastArm = '';
    const m = '' + e.message;
    if (m.includes('423') || m.includes('急停')) toast('急停中：先点右上角「解除急停」');
    else if (!m.includes('忙')) toast('机械臂失败：' + m);
  }
}

function armStart(a) { if (!armPressed.has(a)) { armPressed.add(a); sendArm(); } }
function armStop(a) { if (armPressed.delete(a)) sendArm(); }
function armStopAll() {
  if (!armPressed.size && !armHb) return;
  armPressed.clear();
  lastArm = '';
  syncArmKeyHighlight();
  if (armHb) { clearInterval(armHb); armHb = null; }
  api('/api/control/stop_arm', { method: 'POST' }).catch(() => {});
}

async function grabAct(action) {
  try {
    const r = await api('/api/control/grab', { method: 'POST', body: JSON.stringify({ action, power: 80 }) });
    const label = action === 'open' ? '张开' : (action === 'pause' ? '暂停' : '闭合');
    toast(`爪子：${label}${r.ok === false ? '（固件未响应）' : ''}`);
  } catch (e) { toast('爪子失败：' + e.message); }
}

function armKeyAction(e) {
  if (e.key === 'PageUp') return 'xp';
  if (e.key === 'PageDown') return 'xm';
  if (e.code === 'Numpad8' || e.key === 'ArrowUp') return 'yp';
  if (e.code === 'Numpad2' || e.key === 'ArrowDown') return 'ym';
  return null;
}

document.addEventListener('keydown', e => {
  if (state.view !== 'cockpit') return;
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) {
    setText($('#keyState'), '输入框聚焦中：请先点一下视频画面');
    return;
  }
  const k = (e.key || '').toLowerCase();
  if (['w', 'a', 's', 'd', 'q', 'e'].includes(k)) {
    e.preventDefault();
    if (!pressed.has(k)) { pressed.add(k); sendDrive(); }
    return;
  }
  const a = armKeyAction(e);
  if (a) { e.preventDefault(); if (!e.repeat) armStart(a); return; }
  if (e.key === 'Enter') { e.preventDefault(); if (!e.repeat) grabAct('close'); }
  else if (e.key === 'Backspace') { e.preventDefault(); if (!e.repeat) grabAct('open'); }
});

document.addEventListener('keyup', e => {
  const k = (e.key || '').toLowerCase();
  if (pressed.delete(k)) sendDrive();
  const a = armKeyAction(e);
  if (a) { e.preventDefault(); armStop(a); }
});
window.addEventListener('blur', stopAll);

// Bind pointer pads
$$('#dpad button[data-dir]').forEach(b => {
  const k = b.dataset.dir;
  const on = ev => { ev.preventDefault(); pressed.add(k); sendDrive(); };
  const off = () => { if (pressed.delete(k)) sendDrive(); };
  b.addEventListener('pointerdown', on);
  b.addEventListener('pointerup', off);
  b.addEventListener('pointerleave', off);
  b.addEventListener('pointercancel', off);
});
$$('#armpad button[data-arm]').forEach(b => {
  b.addEventListener('pointerdown', ev => { ev.preventDefault(); armStart(b.dataset.arm); });
  b.addEventListener('pointerup', () => armStop(b.dataset.arm));
  b.addEventListener('pointerleave', () => armStop(b.dataset.arm));
  b.addEventListener('pointercancel', () => armStop(b.dataset.arm));
});
$$('#grabpad button[data-grab]').forEach(b => {
  b.addEventListener('click', () => grabAct(b.dataset.grab));
});

// ---------- Dashboard & Cockpit Loaders ----------
async function loadDashboard() {
  try {
    const [d, ev] = await Promise.all([api('/api/dashboard'), api('/api/eval')]);
    const t = d.tasks || {};
    $('#dashCards').innerHTML = [
      ['机器人状态', d.robot?.connected ? `已连接 · ${d.robot.mode}` : '未连接'],
      ['未处理告警', d.alerts_open ?? 0],
      ['累计告警', d.alerts_total ?? 0],
      ['找东西成功', t.found || 0],
      ['巡检/路线任务', (t.finished || 0) + (t.planned || 0)],
      ['当前电量', d.robot?.battery != null ? `${d.robot.battery}%` : '—'],
    ].map(([k, v]) => `<div class="panel"><div class="small">${k}</div><div class="big">${v}</div></div>`).join('');
    const rows = [];
    const f1 = ev['F1 NYU-D']; if (f1) rows.push(['F1 单目深度', 'AbsRel / δ1', `${f1.abs_rel} / ${f1.delta1}`, '0.053 / 0.973']);
    const f2 = ev['F2 COCO(500)']; if (f2) rows.push(['F2 开放词汇', 'AP (500 张)', f2.AP, '48.4']);
    const f3 = ev['F3 TidyBot(20)']; if (f3) rows.push(['F3 收纳归纳', '两类准确率', `${f3.examples_only_acc}% / ${f3.summarization_acc}%`, '78.5% / 91.2%']);
    $('#dashMetrics').innerHTML = '<table><thead><tr><th>功能</th><th>指标</th><th>实测结果</th><th>论文基线</th></tr></thead><tbody>' +
      rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('') + '</tbody></table>';
  } catch (e) {
    $('#dashCards').innerHTML = `<div class="panel small">加载失败：${e.message}</div>`;
  }
}

async function loadCockpit() {
  startFrames(true);
  await loadAnchorQuiet();
  pollState(true);
}

// ---------- Patrol Basepoint (Home Anchor) & Auto-Return ----------
async function loadAnchorQuiet() {
  try { state.anchor = await api('/api/patrol/anchor'); } catch (_) {}
}

function renderAnchorRelative(st) {
  const info = $('#anchorInfo');
  if (!info || !state.anchor || !state.anchor.has_anchor) return;
  const anc = state.anchor.anchor;
  let relTxt = '';
  if (st && st.connected && st.chassis_pos && anc.chassis_pos) {
    const dx = st.chassis_pos[0] - anc.chassis_pos[0];
    const dy = st.chassis_pos[1] - anc.chassis_pos[1];
    const dist = Math.hypot(dx, dy);
    const dyaw = ((st.chassis_yaw - anc.chassis_yaw + 180) % 360 + 360) % 360 - 180;
    relTxt = ` · 实时偏离基准点：<b style="color:${dist < 0.08 ? '#6ee7b7' : '#fcd34d'}">${dist.toFixed(2)}m</b>（Δx=${dx.toFixed(2)}m, Δy=${dy.toFixed(2)}m, Δyaw=${dyaw.toFixed(1)}°）`;
  }
  info.innerHTML = `<span class="chip ok">已设定基准点</span> ${anc.note || ''}（${anc.set_at} · 初始 yaw=${Number(anc.chassis_yaw || 0).toFixed(1)}°）${relTxt}`;
}

async function loadAnchor() {
  try {
    const a = await api('/api/patrol/anchor');
    state.anchor = a;
    if (!a.has_anchor) {
      $('#anchorInfo').innerHTML = '<span class="chip warn">未设定基准点</span> 请先点「📍 设当前位置为基准点」，或在运行单程路线时自动锁定出发点。';
      $('#anchorPending').textContent = '';
      $('#btnReturnRev').disabled = true;
      $('#btnReturnTurn').disabled = true;
      return;
    }
    const anc = a.anchor;
    const rel = a.relative;
    const relTxt = rel
      ? ` · 实时偏离：<b style="color:${rel.dist_m < 0.08 ? '#6ee7b7' : '#fcd34d'}">${rel.dist_m.toFixed(2)}m</b>（Δx=${rel.rel_x_m}m, Δy=${rel.rel_y_m}m, Δyaw=${rel.yaw_diff_deg ?? '—'}°）`
      : '';
    $('#anchorInfo').innerHTML = `<span class="chip ok">已设定基准点</span> ${anc.note || ''}（${anc.set_at} · 初始 yaw=${Number(anc.chassis_yaw || 0).toFixed(1)}°）${relTxt}`;

    const n = a.pending_count || 0;
    $('#btnReturnRev').disabled = n === 0;
    $('#btnReturnTurn').disabled = n === 0;
    if (n > 0) {
      const preview = (a.return_preview_reverse || []).map(s => `${rtActLabel(s.action)} ${s.value}${rtUnit(s.action)}`).join(' → ');
      $('#anchorPending').innerHTML = `<span class="chip acc">待返航：已记录 ${n} 段单程动作</span> 倒推返航序列：${preview}`;
    } else {
      $('#anchorPending').innerHTML = '<span class="chip ok">已在基准点（无待返航动作）</span>';
    }
  } catch (e) {
    $('#anchorInfo').textContent = '基准点加载失败：' + e.message;
  }
}

async function setAnchorHere(note) {
  try {
    await api('/api/patrol/anchor', { method: 'POST', body: JSON.stringify({ note }) });
    toast('📍 已将当前位置设为基准点');
    if (state.view === 'patrol') await loadAnchor();
    else await loadAnchorQuiet();
    pollState(true);
  } catch (e) { toast('设置基准点失败：' + e.message); }
}

async function clearAnchor() {
  try {
    await api('/api/patrol/anchor', { method: 'DELETE' });
    toast('已清除基准点');
    await loadAnchor();
  } catch (e) { toast('清除失败：' + e.message); }
}

function getPatrolCaptureOpts() {
  const on = $('#rtAutoSnap') ? $('#rtAutoSnap').checked : false;
  const interval = on ? Math.max(0.5, Math.min(30, parseFloat($('#rtSnapInterval')?.value || '2.0') || 2.0)) : 0;
  const toRanging = on && !!($('#rtSnapToRanging')?.checked);
  return { auto_capture_interval_s: interval, auto_capture_to_ranging: toRanging };
}

async function loadPatrolShots() {
  const box = $('#patrolShotGallery'), meta = $('#patrolShotMeta'), sel = $('#patrolShotFolder');
  if (!box) return;
  const curFolder = sel ? sel.value : '';
  try {
    const q = curFolder ? `?folder=${encodeURIComponent(curFolder)}&limit=60` : '?limit=48';
    const r = await api('/api/patrol/shots' + q);
    const folders = r.folders || [];
    if (sel) {
      sel.innerHTML = '<option value="">全部巡检文件夹（' + folders.length + ' 次）</option>' +
        folders.map(f => `<option value="${f.name}">${f.name}（${f.count} 张）</option>`).join('');
      if (curFolder && folders.some(f => f.name === curFolder)) sel.value = curFolder;
    }
    const list = r.shots || [];
    setText(meta, curFolder
      ? `文件夹 ${curFolder}：共 ${r.total || 0} 张（目录：results/patrol/${curFolder}/）`
      : `共 ${folders.length} 个巡检任务文件夹、${r.total || 0} 张图片（按时间分类于 results/patrol/）`);
    box.innerHTML = list.length
      ? list.map(s => `<a class="shot-card" href="${s.url}" target="_blank" title="${s.rel}">
          <img loading="lazy" src="${s.url}" alt="${s.file}">
          <div class="shot-cap"><b>${s.group}</b><br>${s.file} · ${s.time.slice(11)}</div>
        </a>`).join('')
      : '<div class="small">暂无巡检图片。勾选「巡检中自动定时抓拍」并运行路线即可自动按任务时间建文件夹保存。</div>';
  } catch (e) { setText(meta, '相册加载失败：' + e.message); }
}

async function runReturnHome(mode) {
  const fwd = parseFloat($('#rtFwd')?.value || '0.35');
  const turn = parseFloat($('#rtTurn')?.value || '60');
  const cap = getPatrolCaptureOpts();
  const label = mode === 'turn_back' ? '掉头 180° 正开返航' : '原路倒退返航';
  if (!confirm(`确认执行「${label}」回到原基准点？\n前进 ${fwd} m/s、转向 ${turn}°/s${cap.auto_capture_interval_s ? `\n自动抓拍：每 ${cap.auto_capture_interval_s}s 一张` : ''}\n请确认原路无障碍、急停可用。`)) return;
  const box = $('#returnHomeResult');
  box.innerHTML = `<span class="chip acc">返航执行中（${label}）…</span> 急停随时可按。`;
  try {
    const r = await api('/api/tasks/return_home', {
      method: 'POST',
      body: JSON.stringify({ confirm_real: true, return_mode: mode, forward_speed: fwd, turn_speed: turn, ...cap }),
    });
    const diff = r.anchor_diff
      ? ` · 回原点实测偏差 <b>${r.anchor_diff.dist_m}m</b>（Δyaw ${r.anchor_diff.yaw_diff_deg ?? '—'}°）`
      : '';
    const snapTxt = r.auto_capture_count ? ` · <span class="chip acc">📸 自动抓拍 ${r.auto_capture_count} 张</span>` : '';
    box.innerHTML = `<span class="chip ${r.status === 'finished' ? 'ok' : 'warn'}">返航任务 #${r.task_id}：${r.status}</span>${diff}${snapTxt}`;
    toast('返航结束：' + r.status);
    loadPatrol();
  } catch (e) {
    box.innerHTML = `<span class="chip bad">返航失败</span> ${e.message}`;
    toast('返航失败：' + e.message);
  }
}

// ---------- Custom Route Editor + 2D Trajectory Canvas ----------
let RT = [
  { action: 'forward', value: 1.0, note: '向前巡检' },
  { action: 'photo', note: '终点拍照' },
];
const RT_ACTS = [
  ['forward', '前进'], ['backward', '后退'], ['left', '左移'], ['right', '右移'],
  ['turn_left', '左转'], ['turn_right', '右转'], ['wait', '等待'], ['photo', '拍照'], ['stop', '停止'],
];
function rtActLabel(a) {
  if (a === 'homing_trim') return '基准点精微对准';
  const f = RT_ACTS.find(x => x[0] === a);
  return f ? f[1] : a;
}
function rtUnit(a) { return a === 'wait' ? '秒' : (a.startsWith('turn') ? '°' : 'm'); }

function buildReturnStepsLocal(steps, mode) {
  const motion = steps.filter(s => ['forward', 'backward', 'left', 'right', 'turn_left', 'turn_right'].includes(s.action));
  if (!motion.length) return [];
  const rev = { forward: 'backward', backward: 'forward', left: 'right', right: 'left', turn_left: 'turn_right', turn_right: 'turn_left' };
  if (mode === 'turn_back') {
    const out = [{ action: 'turn_right', value: 180 }];
    for (let i = motion.length - 1; i >= 0; i--) {
      const s = motion[i];
      out.push({ ...s, action: s.action.startsWith('turn') ? rev[s.action] : s.action });
    }
    out.push({ action: 'turn_left', value: 180 });
    return out;
  }
  return motion.slice().reverse().map(s => ({ ...s, action: rev[s.action] }));
}

function simulateStepsLocal(steps, startPose, fwd, turn) {
  let x = startPose.x, y = startPose.y, yaw = startPose.yaw;
  let dist = 0, sec = 0;
  const pts = [{ x, y, yaw }];
  for (const s of steps) {
    const v = Number(s.value || 0);
    const rad = yaw * Math.PI / 180;
    if (['forward', 'backward', 'left', 'right'].includes(s.action)) {
      const sp = Math.max(0.1, Number(s.speed || fwd));
      const dxl = s.action === 'forward' ? v : (s.action === 'backward' ? -v : 0);
      const dyl = s.action === 'left' ? v : (s.action === 'right' ? -v : 0);
      x += dxl * Math.cos(rad) - dyl * Math.sin(rad);
      y += dxl * Math.sin(rad) + dyl * Math.cos(rad);
      dist += Math.abs(v);
      sec += Math.abs(v) / sp + 0.15;
      pts.push({ x, y, yaw });
    } else if (s.action === 'turn_left' || s.action === 'turn_right') {
      const ts = Math.max(10, Number(s.turn_speed || turn));
      yaw += (s.action === 'turn_left' ? v : -v);
      sec += Math.abs(v) / ts + 0.15;
    } else if (s.action === 'wait') {
      sec += v;
    } else if (s.action === 'photo') {
      sec += 0.3;
    }
  }
  return { pts, end: { x, y, yaw }, dist, sec };
}

let LEDGER_OBJECTS = [];

function rtDrawPreview() {
  const cv = $('#routeCanvas');
  if (!cv) return;
  const ctx = cv.getContext('2d');
  const W = cv.width, H = cv.height;
  ctx.clearRect(0, 0, W, H);

  const fwd = parseFloat($('#rtFwd')?.value || '0.35');
  const turn = parseFloat($('#rtTurn')?.value || '60');
  const autoRet = $('#rtAutoReturn')?.checked;
  const retMode = $('#rtReturnMode')?.value || 'reverse';

  const outSim = simulateStepsLocal(RT, { x: 0, y: 0, yaw: 0 }, fwd, turn);
  const retSteps = autoRet ? buildReturnStepsLocal(RT, retMode) : [];
  const retSim = autoRet ? simulateStepsLocal(retSteps, outSim.end, fwd, turn) : { pts: [], end: outSim.end, dist: 0, sec: 0 };

  const ledgerPts = (LEDGER_OBJECTS || []).map(o => ({ x: Number(o.x_m || 0), y: Number(o.y_m || 0) }));
  const allPts = [...outSim.pts, ...retSim.pts, ...ledgerPts];
  // 坐标系映射：机器人 +x 向上（画面上方），+y 向左（画面左方）
  const xs = allPts.map(p => -p.y);
  const ys = allPts.map(p => p.x);
  const minX = Math.min(-0.4, ...xs), maxX = Math.max(0.4, ...xs);
  const minY = Math.min(-0.4, ...ys), maxY = Math.max(0.4, ...ys);
  const spanX = Math.max(0.6, maxX - minX), spanY = Math.max(0.6, maxY - minY);
  const pad = 38;
  const scale = Math.min((W - pad * 2) / spanX, (H - pad * 2) / spanY);
  const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
  const toPx = p => [W / 2 + (-p.y - cx) * scale, H / 2 - (p.x - cy) * scale];

  // Grid
  ctx.strokeStyle = 'rgba(54,82,130,0.22)';
  ctx.lineWidth = 1;
  const stepM = spanX > 3 || spanY > 3 ? 1.0 : 0.5;
  for (let gx = Math.floor(minX / stepM) * stepM; gx <= maxX + stepM; gx += stepM) {
    const [px] = toPx({ x: 0, y: -gx });
    ctx.beginPath(); ctx.moveTo(px, 0); ctx.lineTo(px, H); ctx.stroke();
  }
  for (let gy = Math.floor(minY / stepM) * stepM; gy <= maxY + stepM; gy += stepM) {
    const [, py] = toPx({ x: gy, y: 0 });
    ctx.beginPath(); ctx.moveTo(0, py); ctx.lineTo(W, py); ctx.stroke();
  }

  // Outbound path (solid blue)
  if (outSim.pts.length > 1) {
    ctx.strokeStyle = '#60a5fa';
    ctx.lineWidth = 3;
    ctx.setLineDash([]);
    ctx.beginPath();
    outSim.pts.forEach((p, idx) => {
      const [px, py] = toPx(p);
      if (idx === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    });
    ctx.stroke();
  }

  // Return path (dashed green, slightly offset 3px for visibility)
  if (retSim.pts.length > 1) {
    ctx.strokeStyle = '#34d399';
    ctx.lineWidth = 2.5;
    ctx.setLineDash([6, 5]);
    ctx.beginPath();
    retSim.pts.forEach((p, idx) => {
      const [px, py] = toPx(p);
      if (idx === 0) ctx.moveTo(px + 3, py + 3); else ctx.lineTo(px + 3, py + 3);
    });
    ctx.stroke();
    ctx.setLineDash([]);
  }

  // Waypoint dots & Outbound endpoint
  const [ex, ey] = toPx(outSim.end);
  ctx.fillStyle = '#60a5fa';
  ctx.beginPath(); ctx.arc(ex, ey, 5, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = '#bfdbfe';
  ctx.font = '11px sans-serif';
  ctx.fillText('单程终点', ex + 8, ey + 4);

  // LEDGER 3D persistent objects overlay (present / moved_or_cleared / stale)
  for (const obj of (LEDGER_OBJECTS || [])) {
    const [lx, ly] = toPx({ x: Number(obj.x_m || 0), y: Number(obj.y_m || 0) });
    const st = obj.status || 'present';
    ctx.save();
    if (st === 'present') {
      ctx.fillStyle = '#22c55e';
      ctx.strokeStyle = '#dcfce7';
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.moveTo(lx, ly - 6); ctx.lineTo(lx + 6, ly); ctx.lineTo(lx, ly + 6); ctx.lineTo(lx - 6, ly);
      ctx.closePath(); ctx.fill(); ctx.stroke();
      ctx.fillStyle = '#86efac';
    } else if (st === 'moved_or_cleared') {
      ctx.strokeStyle = '#94a3b8';
      ctx.lineWidth = 1.8;
      ctx.setLineDash([3, 2]);
      ctx.beginPath(); ctx.arc(lx, ly, 6, 0, Math.PI * 2); ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.moveTo(lx - 3, ly - 3); ctx.lineTo(lx + 3, ly + 3);
      ctx.moveTo(lx + 3, ly - 3); ctx.lineTo(lx - 3, ly + 3); ctx.stroke();
      ctx.fillStyle = '#cbd5e1';
    } else {
      ctx.fillStyle = '#f59e0b';
      ctx.strokeStyle = '#fef3c7';
      ctx.lineWidth = 1.5;
      ctx.setLineDash([2, 2]);
      ctx.beginPath(); ctx.arc(lx, ly, 5.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = '#fde68a';
    }
    ctx.font = '11px sans-serif';
    ctx.fillText(`${obj.label_zh || '物体'}#${obj.id}`, lx + 8, ly + 4);
    ctx.restore();
  }

  // Origin / Home Anchor dot
  const [ox, oy] = toPx({ x: 0, y: 0 });
  ctx.fillStyle = '#ef4444';
  ctx.beginPath(); ctx.arc(ox, oy, 6, 0, Math.PI * 2); ctx.fill();
  ctx.strokeStyle = '#fecaca';
  ctx.lineWidth = 2;
  ctx.beginPath(); ctx.arc(ox, oy, 10, 0, Math.PI * 2); ctx.stroke();
  ctx.fillStyle = '#fecaca';
  ctx.fillText('基准点 (0,0)', ox + 13, oy - 6);

  const meta = $('#rtCanvasMeta');
  if (meta) {
    const endDist = Math.hypot(outSim.end.x, outSim.end.y);
    meta.innerHTML = `去程 <b>${outSim.dist.toFixed(2)}m</b>（距基准点 ${endDist.toFixed(2)}m）` +
      (autoRet
        ? ` + 自动返航 <b>${retSim.dist.toFixed(2)}m</b>（${retSteps.length} 步，闭环回原点）· 预计共 <b>${(outSim.sec + retSim.sec).toFixed(1)}s</b>`
        : ` · 未开启自动返航 · 预计 <b>${outSim.sec.toFixed(1)}s</b>`);
  }
}

function rtRender() {
  const box = $('#rtSteps');
  if (!box) return;
  if (!RT.length) {
    box.innerHTML = '<div class="small">（空）点上方模板或「＋ 添加步骤」</div>';
    rtDrawPreview();
    return;
  }
  box.innerHTML = RT.map((st, i) => {
    const opts = RT_ACTS.map(([v, t]) => `<option value="${v}" ${st.action === v ? 'selected' : ''}>${t}</option>`).join('');
    const needVal = !['photo', 'stop'].includes(st.action);
    const needSpeed = ['forward', 'backward', 'left', 'right', 'turn_left', 'turn_right'].includes(st.action);
    const vmax = st.action.startsWith('turn') ? 360 : (st.action === 'wait' ? 30 : 10);
    const val = needVal ? `<input data-i="${i}" data-k="value" type="number" step="0.05" min="0" max="${vmax}" value="${st.value ?? ''}" style="width:72px"><span class="small">${rtUnit(st.action)}</span>` : '';
    const spd = needSpeed ? `<input data-i="${i}" data-k="speed" type="number" step="0.05" placeholder="速度" value="${st.speed ?? ''}" style="width:68px">` : '';
    return `<div class="step-row">
      <span class="step-idx">${i + 1}</span>
      <select data-i="${i}" data-k="action" style="padding:5px 7px">${opts}</select>
      ${val}${spd}
      <input data-i="${i}" data-k="note" placeholder="备注" value="${st.note ?? ''}" style="flex:1;min-width:60px;padding:5px 7px">
      <button class="btn-sm" onclick="rtUp(${i})">↑</button>
      <button class="btn-sm" onclick="rtDown(${i})">↓</button>
      <button class="btn-sm" onclick="rtDel(${i})">✕</button>
    </div>`;
  }).join('');
  box.querySelectorAll('select,input').forEach(el => {
    el.onchange = () => {
      const i = +el.dataset.i, k = el.dataset.k;
      if (k === 'action') {
        RT[i].action = el.value;
        if (['forward', 'backward', 'left', 'right'].includes(el.value) && !RT[i].value) RT[i].value = 0.5;
        if (el.value.startsWith('turn') && (!RT[i].value || RT[i].value < 5)) RT[i].value = 90;
        if (el.value === 'wait' && !RT[i].value) RT[i].value = 1;
      } else if (k === 'note') {
        RT[i].note = el.value;
      } else {
        RT[i][k] = el.value === '' ? undefined : parseFloat(el.value);
      }
      rtRender();
    };
  });
  rtDrawPreview();
}

function rtAddStep() { RT.push({ action: 'forward', value: 0.5 }); rtRender(); }
function rtDel(i) { RT.splice(i, 1); rtRender(); }
function rtUp(i) { if (i > 0) { [RT[i - 1], RT[i]] = [RT[i], RT[i - 1]]; rtRender(); } }
function rtDown(i) { if (i < RT.length - 1) { [RT[i + 1], RT[i]] = [RT[i], RT[i + 1]]; rtRender(); } }
function rtClear() { RT = []; rtRender(); }

function rtLoadPreset(kind) {
  if (kind === 'oneway1m') {
    RT = [
      { action: 'forward', value: 1.0, note: '单程前进 1m' },
      { action: 'photo', note: '终点拍照' },
    ];
    $('#rtName').value = '单程1米往返';
    $('#rtAutoReturn').checked = true;
  } else if (kind === 'lshape') {
    RT = [
      { action: 'forward', value: 1.0, note: '走廊直行' },
      { action: 'turn_right', value: 90, note: '右转进客厅' },
      { action: 'forward', value: 0.6, note: '到目标点' },
      { action: 'photo', note: '巡检拍照' },
    ];
    $('#rtName').value = 'L形单程巡检';
    $('#rtAutoReturn').checked = true;
  } else {
    RT = [];
    for (let k = 0; k < 4; k++) {
      RT.push({ action: 'forward', value: 0.4 });
      RT.push({ action: 'turn_right', value: 90 });
      RT.push({ action: 'photo' });
    }
    $('#rtName').value = '方形巡检一圈';
    $('#rtAutoReturn').checked = false;
  }
  rtRender();
}

async function rtSave() {
  const name = $('#rtName').value.trim();
  if (!name) return toast('请先填写路线名');
  try {
    await api('/api/routes', { method: 'POST', body: JSON.stringify({ name, steps: RT }) });
    toast('已保存路线：' + name);
    loadPatrol();
  } catch (e) { toast('保存失败：' + e.message); }
}

async function rtPickSaved() {
  const name = $('#rtSaved').value;
  if (!name) return;
  try {
    const r = await api('/api/routes/' + encodeURIComponent(name));
    RT = r.steps || [];
    $('#rtName').value = r.name || name;
    rtRender();
    toast('已载入：' + name);
  } catch (e) { toast('载入失败：' + e.message); }
}

async function rtPreview() {
  const fwd = parseFloat($('#rtFwd').value || '0.35');
  const turn = parseFloat($('#rtTurn').value || '60');
  const auto_return = $('#rtAutoReturn').checked;
  const return_mode = $('#rtReturnMode').value;
  try {
    const r = await api('/api/tasks/run_route', {
      method: 'POST',
      body: JSON.stringify({ steps: RT, dry_run: true, forward_speed: fwd, turn_speed: turn, auto_return, return_mode }),
    });
    const outHtml = r.steps.map((st, i) => `<span class="chip acc">去${i + 1}</span> ${rtActLabel(st.action)}${st.value !== undefined ? ' ' + st.value + rtUnit(st.action) : ''}`).join(' → ');
    const retHtml = (r.return_steps || []).length
      ? '<div style="margin-top:6px">' + r.return_steps.map((st, i) => `<span class="chip ok">返${i + 1}</span> ${rtActLabel(st.action)}${st.value !== undefined ? ' ' + st.value + rtUnit(st.action) : ''}`).join(' → ') + '</div>'
      : '';
    const sum = r.total_summary || {};
    $('#rtResult').innerHTML = `<div><span class="chip ok">校验通过</span> 总里程 <b>${sum.total_m ?? '—'}m</b> · 预计 <b>${sum.est_s ?? '—'}s</b> · 终点距基准点 <b>${sum.end_dist_m ?? '—'}m</b></div>` +
      `<div style="margin-top:6px">${outHtml}</div>${retHtml}`;
  } catch (e) { $('#rtResult').textContent = '校验失败：' + e.message; }
}

async function rtRun() {
  if (!RT.length) return toast('请先添加步骤');
  const fwd = parseFloat($('#rtFwd').value || '0.35');
  const turn = parseFloat($('#rtTurn').value || '60');
  const auto_return = $('#rtAutoReturn').checked;
  const return_mode = $('#rtReturnMode').value;
  const save_as_anchor = $('#rtSetAnchor').checked;
  const avoid_obstacles = $('#rtAvoidObs') ? $('#rtAvoidObs').checked : false;
  const obstacle_stop_dist_m = parseFloat($('#rtAvoidDist')?.value || '0.95');
  const obstacle_max_lateral_m = parseFloat($('#rtAvoidLat')?.value || '0.75');
  const obstacle_surface = $('#rtAvoidSurface')?.value || 'tile';
  const cap = getPatrolCaptureOpts();
  const retTxt = auto_return
    ? `开启自动返航（${return_mode === 'turn_back' ? '掉头正开' : '原路倒退'}）`
    : '单程模式（完成后可随时点「一键返航」）';
  const snapTip = cap.auto_capture_interval_s > 0
    ? `\n自动定时抓拍：每 ${cap.auto_capture_interval_s} 秒一张${cap.auto_capture_to_ranging ? '（同步入测距图库）' : ''}`
    : '';
  const avoidTip = avoid_obstacles
    ? `\n自主避障：开启（触发 ${obstacle_stop_dist_m}m · 最大侧移 ${obstacle_max_lateral_m}m · ${obstacle_surface}）`
    : '';
  if (!confirm(`开始执行自定义路线：${RT.length} 步\n${retTxt}${snapTip}${avoidTip}\n前进 ${fwd} m/s · 转向 ${turn}°/s\n请确认路线无障碍、急停可用。`)) return;
  const box = $('#rtResult');
  box.innerHTML = `<span class="chip acc">执行中…</span> 机器人正在按线性速度闭环行驶${avoid_obstacles ? '（实时监测大型障碍并自动绕行）' : ''}${cap.auto_capture_interval_s > 0 ? `（后台每 ${cap.auto_capture_interval_s}s 自动抓拍）` : ''}，急停随时可按。`;
  try {
    const r = await api('/api/tasks/run_route', {
      method: 'POST',
      body: JSON.stringify({
        steps: RT, confirm_real: true, forward_speed: fwd, turn_speed: turn,
        auto_return, return_mode, save_as_anchor,
        avoid_obstacles, obstacle_stop_dist_m, obstacle_max_lateral_m, obstacle_surface,
        ...cap,
      }),
    });
    const diff = r.anchor_diff
      ? ` · 结束距基准点 <b>${r.anchor_diff.dist_m}m</b>（Δyaw ${r.anchor_diff.yaw_diff_deg ?? '—'}°）`
      : '';
    const snapBadge = r.auto_capture_count ? ` · <span class="chip acc">📸 自动抓拍 ${r.auto_capture_count} 张</span>` : '';
    const bypassBadge = r.total_bypasses ? ` · <span class="chip warn">🛡️ 自动绕障 ${r.total_bypasses} 次</span>` : '';
    const autoStrip = (r.auto_shots || []).length
      ? '<div class="row" style="margin-top:8px">' + r.auto_shots.slice(0, 12).map(s =>
        `<a href="/files/${s.path}" target="_blank"><img src="/files/${s.path}" style="width:110px;border-radius:6px;border:1px solid #233658"></a>`).join('') + '</div>'
      : '';
    box.innerHTML = `<div>任务 <b>#${r.task_id}</b> <span class="chip ${r.status === 'finished' ? 'ok' : 'warn'}">${r.status}</span>${diff}${snapBadge}${bypassBadge}</div>` +
      r.steps.map(x => `<div class="small" style="margin-top:3px"><span class="chip ${x.phase === 'return' ? 'ok' : 'acc'}">${x.phase === 'return' ? '返航' : '去程'} #${x.step}</span> ${rtActLabel(x.action)}${x.value !== undefined ? ' ' + x.value + rtUnit(x.action) : ''}：${x.result}${x.photo ? ` · <img src="/files/${x.photo}" style="width:110px;border-radius:4px;vertical-align:middle">` : ''}</div>`).join('') +
      autoStrip;
    toast(`路线结束：${r.status}${r.total_bypasses ? `（绕障 ${r.total_bypasses} 次）` : ''}`);
    loadPatrol();
  } catch (e) {
    box.innerHTML = `<span class="chip bad">执行失败</span> ${e.message}`;
    toast('执行失败：' + e.message);
  }
}

async function scanObstacleNow() {
  const stop_dist_m = parseFloat($('#oaStopDist')?.value || '0.95');
  const max_lateral_m = parseFloat($('#oaMaxLat')?.value || '0.75');
  const rem_forward_m = parseFloat($('#oaDist')?.value || '1.5');
  const surface = $('#oaSurface')?.value || 'tile';
  $('#oaMsg').textContent = '正在扫描前方大型障碍与三扇区深度净空…';
  try {
    const r = await api('/api/obstacle/scan', {
      method: 'POST',
      body: JSON.stringify({ stop_dist_m, max_lateral_m, rem_forward_m, surface }),
    });
    const an = r.analysis || {};
    const sec = an.sectors || {};
    const pl = r.plan || {};
    const badge = $('#oaBadge');
    if (badge) {
      badge.textContent = pl.action === 'clear' ? '通道畅通' : (pl.action === 'bypass' ? `建议向${pl.side === 'left' ? '左' : '右'}绕障` : '双侧阻塞停车');
      badge.className = 'chip ' + (pl.action === 'clear' ? 'ok' : (pl.action === 'bypass' ? 'warn' : 'bad'));
    }
    const z3Html = r.z3_move
      ? `<span class="chip ${r.z3_move.ok ? 'ok' : 'bad'}">Z3(move): ${r.z3_move.status}</span>`
      : '';
    const blkHtml = (an.blocking || []).length
      ? '<div style="margin-top:6px"><b>阻塞走廊的大件障碍：</b>' + an.blocking.map(b =>
          `<div style="margin-top:2px"><span class="chip bad">${b.label}</span> 距 <b>${b.dist_m}m</b> · 宽约 ${b.est_width_cm}cm · 横向 [${b.x_left_m}, ${b.x_right_m}]m</div>`
        ).join('') + '</div>'
      : '<div style="margin-top:6px">正前方走廊未检出阻塞大型障碍物</div>';
    $('#oaResult').innerHTML =
      `<div>三扇区深度净空：左 <b>${sec.left_m ?? '—'}m</b> · 中 <b>${sec.center_m ?? '—'}m</b> · 右 <b>${sec.right_m ?? '—'}m</b> ${z3Html}</div>` +
      `<div style="margin-top:6px"><b>决策：</b>${pl.reason || pl.action}</div>` + blkHtml;
    $('#oaMsg').textContent = pl.reason || '扫描完成';
    if (r.shot && $('#oaShot')) {
      $('#oaShot').src = '/files/' + r.shot + '?t=' + Date.now();
      $('#oaShot').style.display = 'block';
    }
    toast(r.blocked ? `前方阻塞：${pl.action}` : '前方通道畅通');
  } catch (e) {
    $('#oaMsg').textContent = '扫描失败：' + e.message;
    toast('扫描失败：' + e.message);
  }
}

async function runAvoidForward() {
  const body = {
    distance_m: parseFloat($('#oaDist')?.value || '1.5'),
    speed: parseFloat($('#oaSpeed')?.value || '0.30'),
    stop_dist_m: parseFloat($('#oaStopDist')?.value || '0.95'),
    max_lateral_m: parseFloat($('#oaMaxLat')?.value || '0.75'),
    surface: $('#oaSurface')?.value || 'tile',
    rejoin_centerline: $('#oaRejoin') ? $('#oaRejoin').checked : true,
    dry_run: $('#oaDryRun') ? $('#oaDryRun').checked : false,
    confirm_real: $('#oaConfirmReal') ? $('#oaConfirmReal').checked : false,
  };
  $('#oaMsg').textContent = '自主避障前行中，急停随时可按…';
  try {
    const r = await api('/api/tasks/avoid_forward', { method: 'POST', body: JSON.stringify(body) });
    const badge = $('#oaBadge');
    if (badge) {
      badge.textContent = `${r.status} · 绕障 ${r.bypasses || 0} 次`;
      badge.className = 'chip ' + (r.ok ? 'ok' : 'bad');
    }
    $('#oaMsg').textContent = `任务 #${r.task_id}（${r.mode}${r.dry_run ? ' · dry-run' : ''}）：${r.status}（${r.reason || 'ok'}）`;
    const evHtml = (r.events || []).map(ev =>
      `<div style="margin-top:3px"><span class="chip">${ev.type}</span> ${ev.reason || (ev.dist_m ? `畅通前行 ${ev.dist_m}m（剩 ${ev.remaining_m}m）` : '')}</div>`
    ).join('');
    const mvHtml = (r.executed_motion || []).length
      ? '<div style="margin-top:6px"><b>执行底盘序列：</b>' + r.executed_motion.map(m => `${rtActLabel(m.action)} ${m.value}m`).join(' → ') + '</div>'
      : '';
    $('#oaResult').innerHTML = `<div>任务 <b>#${r.task_id}</b> · 绕障 <b>${r.bypasses || 0}</b> 次 · 剩余 <b>${r.remaining_m ?? 0}m</b></div>${evHtml}${mvHtml}`;
    const lastShot = (r.shots || []).length ? r.shots[r.shots.length - 1] : null;
    if (lastShot && $('#oaShot')) {
      $('#oaShot').src = '/files/' + lastShot + '?t=' + Date.now();
      $('#oaShot').style.display = 'block';
    }
    toast(r.ok ? `避障前行完成（绕障 ${r.bypasses || 0} 次）` : `避障中止：${r.status}`);
    loadPatrol();
  } catch (e) {
    $('#oaMsg').textContent = '执行失败：' + e.message;
    toast('执行失败：' + e.message);
  }
}

async function saveYawScaleFromPatrol() {
  const val = parseFloat($('#rtYawScale')?.value || '1.0');
  if (!Number.isFinite(val) || val < 0.8 || val > 1.35) return toast('转向补偿需在 0.80–1.35 之间');
  try {
    const r = await api('/api/control/limits', { method: 'POST', body: JSON.stringify({ yaw_scale: val }) });
    toast(`✅ 转向补偿已保存并生效：${r.yaw_scale}`);
    pollState(true);
  } catch (e) { toast('保存失败：' + e.message); }
}

async function testTurn90(dir) {
  const act = dir === 'left' ? 'turn_left' : 'turn_right';
  const turn = parseFloat($('#rtTurn')?.value || '60');
  try {
    toast(`正在测试${dir === 'left' ? '左转' : '右转'} 90°…`);
    const r = await api('/api/tasks/run_route', {
      method: 'POST',
      body: JSON.stringify({
        steps: [{ action: act, value: 90 }],
        confirm_real: true,
        auto_return: false,
        save_as_anchor: false,
        turn_speed: turn,
      }),
    });
    toast(`90° 测试完成：${r.status}`);
    pollState(true);
  } catch (e) { toast('测试失败：' + e.message); }
}

async function loadPatrol() {
  const [rooms, rt, tasks, st] = await Promise.all([
    api('/api/rooms'),
    api('/api/routes').catch(() => ({ routes: [] })),
    api('/api/tasks'),
    api('/api/control/state').catch(() => null),
  ]);
  if (st && st.yaw_scale != null && $('#rtYawScale')) $('#rtYawScale').value = Number(st.yaw_scale).toFixed(2);
  $('#patrolRoom').innerHTML = rooms.map(r => `<option value="${r.id}">${r.name}</option>`).join('');
  $('#rtSaved').innerHTML = '<option value="">载入已存路线…</option>' +
    (rt.routes || []).map(x => `<option value="${x.name}">${x.name}（${x.steps} 步）</option>`).join('');
  rtRender();
  $('#taskTable tbody').innerHTML = tasks.slice(0, 30).map(t =>
    `<tr><td>#${t.id}</td><td>${t.kind}</td><td><span class="chip ${t.status === 'finished' ? 'ok' : (t.status === 'aborted' ? 'warn' : '')}">${t.status}</span></td><td>${t.created_by}</td><td>${t.created}</td><td>${t.kind === 'patrol' && t.status !== 'running' ? `<button class="btn-sm" onclick="runTask(${t.id})">演练</button>` : ''}</td></tr>`).join('');
  await Promise.all([loadAnchor(), loadPatrolShots(), loadLedgerObjects()]);
}

async function loadLedgerObjects() {
  try {
    const stFilter = $('#ledgerStatusFilter')?.value || '';
    const qs = stFilter ? `?status=${encodeURIComponent(stFilter)}` : '';
    const r = await api('/api/ledger/objects' + qs);
    LEDGER_OBJECTS = r.objects || [];
    const badge = $('#ledgerBadge');
    if (badge) {
      const c = r.counts || {};
      badge.textContent = `共 ${r.count || 0}（在位 ${c.present || 0} · 移走 ${c.moved_or_cleared || 0} · 超时 ${c.stale || 0}）`;
    }
    const list = $('#ledgerList');
    if (list) {
      if (!LEDGER_OBJECTS.length) {
        list.innerHTML = '暂无 3D 物体观测记录（开启 ENABLE_LEDGER_3D=1 巡检/找物或通过 /api/ledger/observe 写入后自动展示）。';
      } else {
        list.innerHTML = LEDGER_OBJECTS.slice(0, 12).map(o => {
          const cls = o.status === 'present' ? 'ok' : (o.status === 'stale' ? 'warn' : '');
          const hint = o.room_hint ? ` · ${o.room_hint}` : '';
          return `<div class="row between row-tight" style="border-bottom:1px solid rgba(148,163,184,0.15);padding:3px 0">` +
            `<span><b>${o.label_zh}</b> #${o.id} <span class="chip ${cls}">${o.status_zh || o.status}</span> ` +
            `(${Number(o.x_m).toFixed(2)}m, ${Number(o.y_m).toFixed(2)}m)${hint} · 观测 ${o.obs_count}次</span>` +
            `<button class="btn-sm" onclick="recheckLedgerObject(${o.id})">🎯 定向复巡</button></div>`;
        }).join('');
      }
    }
    rtDrawPreview();
  } catch (e) {
    LEDGER_OBJECTS = [];
  }
}

async function recheckLedgerObject(objId) {
  try {
    const r = await api(`/api/ledger/recheck/${objId}`, { method: 'POST', body: JSON.stringify({}) });
    if (r.steps && r.steps.length) {
      RT = r.steps.map(s => ({ ...s }));
      nav('patrol');
      rtRender();
      toast(`已生成「${r.label_zh}」定向复巡路线（${r.travel_dist_m}m，较全屋省 ${Math.round((r.saved_vs_full_patrol_ratio || 0) * 100)}%）`);
    }
  } catch (e) {
    toast('生成定向复巡路线失败：' + e.message);
  }
}

async function runPatrolLoop() {
  const side = parseFloat($('#loopSide').value || '0.3');
  const fwd = parseFloat($('#loopFwd').value || '0.35');
  const turn = parseFloat($('#loopTurn').value || '60');
  const cap = getPatrolCaptureOpts();
  if (!confirm(`开始真机巡检：每边 ${side}m、右转 90°×4\n前进 ${fwd} m/s、转向 ${turn}°/s${cap.auto_capture_interval_s ? `\n自动定时抓拍：每 ${cap.auto_capture_interval_s}s 一张` : ''}\n请确认周围 1.5m 无障碍、电量>25%。`)) return;
  const box = $('#loopResult');
  box.textContent = '运行中：机器人正在走方形巡检…急停随时可用。';
  try {
    const r = await api('/api/tasks/patrol_loop', { method: 'POST', body: JSON.stringify({ side_m: side, confirm_real: true, forward_speed: fwd, turn_speed: turn, ...cap }) });
    const snapBadge = r.auto_capture_count ? ` · <span class="chip acc">📸 自动抓拍 ${r.auto_capture_count} 张</span>` : '';
    box.innerHTML = `<div>任务 #${r.task_id} <span class="chip ${r.status === 'finished' ? 'ok' : 'warn'}">${r.status}</span>${snapBadge}</div>` +
      r.steps.map(s => `<div class="small">第 ${s.corner || '-'} 角：${s.action || s.error || ''} ${s.result || ''}</div>`).join('') +
      (r.shots || []).slice(0, 12).map(p => `<a href="/files/${p}" target="_blank"><img src="/files/${p}" style="width:130px;border-radius:6px;margin:4px"></a>`).join('');
    toast('巡检结束：' + r.status);
    loadPatrol();
  } catch (e) { box.textContent = '失败：' + e.message; toast('巡检失败：' + e.message); }
}

async function makePatrol() {
  try {
    const room_id = +$('#patrolRoom').value, rehearse = +($('#patrolRehearse').checked);
    const r = await api('/api/tasks/patrol', { method: 'POST', body: JSON.stringify({ room_id, rehearse }) });
    $('#patrolResult').innerHTML = `<div>房间：${r.room} · ${r.plan.join(' → ')}</div><span class="chip ${r.status === 'finished' ? 'ok' : 'warn'}">${r.status}</span> ${r.note || ''}`;
    loadPatrol();
  } catch (e) { toast('生成失败：' + e.message); }
}

async function runTask(id) {
  try {
    const r = await api(`/api/tasks/${id}/run`, { method: 'POST' });
    toast('执行完成：' + r.steps.length + ' 步');
    $('#patrolResult').innerHTML = `<div>任务 #${r.task_id} 执行：</div>` + r.steps.map(s => `<div class="small">${s.landmark}：${s.result}</div>`).join('');
    loadPatrol();
  } catch (e) { toast('执行失败：' + e.message); }
}

// ---------- Find / Auto Grasp / Remote Find ----------
let _agPollTimer = null;
let _agTaskId = null;

function renderAutoGraspState(s) {
  if (!s) return;
  const badge = $('#agPhaseBadge');
  if (badge) {
    badge.textContent = `${s.phase || 'IDLE'} · ${s.status || 'idle'}`;
    badge.className = 'chip ' + (
      s.status === 'finished' ? 'ok' :
      s.status === 'running' ? 'warn' :
      (s.status === 'idle' ? '' : 'bad')
    );
  }
  if ($('#agMsg') && s.message) $('#agMsg').textContent = s.message;
  const sum = $('#agSummary');
  if (sum) {
    const t = s.target;
    const z3Last = (s.z3_checks && s.z3_checks.length) ? s.z3_checks[s.z3_checks.length - 1] : null;
    const z3Html = z3Last
      ? `<span class="chip ${z3Last.ok ? 'ok' : 'bad'}">Z3(${z3Last.action}): ${z3Last.status}</span>`
      : '';
    const tHtml = t
      ? `目标 <b>${t.label}</b> · 距离 ${t.dist_m != null ? t.dist_m + 'm' : '—'} · 偏移 ${t.center_offset != null ? t.center_offset : '—'}`
      : '暂无锁定目标';
    sum.innerHTML = `任务 #${s.task_id || '—'}（${s.mode || '—'}${s.dry_run ? ' · dry-run' : ''}） · ${tHtml} ${z3Html}`;
  }
  const logEl = $('#agLog');
  if (logEl && Array.isArray(s.steps)) {
    logEl.innerHTML = s.steps.map(st =>
      `<div><span class="chip">${st.phase}</span> <span style="opacity:.7">${(st.ts || '').slice(11)}</span> ${st.msg}</div>`
    ).join('') || '<div>暂无步骤</div>';
    logEl.scrollTop = logEl.scrollHeight;
  }
  if (s.latest_shot && $('#agShot')) {
    $('#agShot').src = '/files/' + s.latest_shot + '?t=' + Date.now();
    $('#agShot').style.display = 'block';
  }
}

async function pollAutoGrasp() {
  try {
    const q = _agTaskId ? ('?task_id=' + encodeURIComponent(_agTaskId)) : '';
    const s = await api('/api/tasks/auto_grasp/status' + q);
    renderAutoGraspState(s);
    if (s.status !== 'running' && _agPollTimer) {
      clearInterval(_agPollTimer);
      _agPollTimer = null;
      toast(s.status === 'finished' ? '自主夹取完成' : `自主夹取结束：${s.status}`);
    }
  } catch (e) {
    if (_agPollTimer) { clearInterval(_agPollTimer); _agPollTimer = null; }
  }
}

async function startAutoGrasp() {
  const q = $('#findQ').value.trim();
  if (!q) return toast('请先在上方输入要识别夹取的物体（例如：水瓶）');
  const body = {
    query: q,
    surface: ($('#agSurface') && $('#agSurface').value) || 'tile',
    max_dist_m: parseFloat(($('#agMaxDist') && $('#agMaxDist').value) || '2.2'),
    max_iters: parseInt(($('#agMaxIters') && $('#agMaxIters').value) || '8', 10),
    scan_if_missing: $('#agScan') ? $('#agScan').checked : true,
    dry_run: $('#agDryRun') ? $('#agDryRun').checked : false,
    drop_after: $('#agDropAfter') ? $('#agDropAfter').checked : false,
    confirm_real: $('#agConfirmReal') ? $('#agConfirmReal').checked : false,
    sync: false,
  };
  try {
    const r = await api('/api/tasks/auto_grasp', { method: 'POST', body: JSON.stringify(body) });
    _agTaskId = r.task_id;
    renderAutoGraspState(r);
    toast(`已启动自主夹取任务 #${r.task_id}`);
    if (_agPollTimer) clearInterval(_agPollTimer);
    _agPollTimer = setInterval(pollAutoGrasp, 700);
  } catch (e) {
    toast('启动失败：' + e.message);
  }
}

async function cancelAutoGrasp() {
  try {
    const r = await api('/api/tasks/auto_grasp/cancel', { method: 'POST' });
    toast(r.cancelled ? `已安全中止任务 #${r.task_id} 并停车` : (r.message || '无运行中任务'));
    pollAutoGrasp();
  } catch (e) {
    toast('中止失败：' + e.message);
  }
}

async function releaseAutoGrasp() {
  const body = {
    dry_run: $('#agDryRun') ? $('#agDryRun').checked : false,
    confirm_real: $('#agConfirmReal') ? $('#agConfirmReal').checked : false,
  };
  try {
    const r = await api('/api/tasks/auto_grasp/release', { method: 'POST', body: JSON.stringify(body) });
    renderAutoGraspState(r);
    toast(r.ok ? '已安全放下并回巡检姿态' : `放下未完成：${r.status}`);
  } catch (e) {
    toast('放下失败：' + e.message);
  }
}

async function fetchItem() {
  const q = $('#findQ').value.trim(); if (!q) return toast('请输入要找的东西');
  try {
    const r = await api('/api/tasks/fetch', { method: 'POST', body: JSON.stringify({ query: q }) });
    toast('取回序列已执行（replay）');
    $('#findResult').innerHTML += `<div class="chip ok">取回任务 #${r.task_id}（replay 演示）</div>`;
  } catch (e) { toast('取回失败：' + e.message); }
}

async function taskFind() {
  const q = $('#findQ').value.trim(); if (!q) return toast('请输入要找的东西');
  const filter_bg = $('#findFilterBg') ? $('#findFilterBg').checked : true;
  try {
    const r = await api('/api/tasks/find', { method: 'POST', body: JSON.stringify({ query: q, filter_bg, max_dist_m: 2.2 }) });
    const bgInfo = r.filtered_count ? ` · <span class="chip">已过滤背景 ${r.filtered_count} 个</span>` : '';
    $('#findResult').innerHTML = `<div>查询：${r.query}（任务 #${r.task_id}）${bgInfo}</div>` +
      (r.items.length ? r.items.map(i => {
        const zm = ZONE_META[i.zone] || ZONE_META.ground_target;
        return `<div style="margin-top:3px"><span class="chip ${zm.cls}">${zm.label}</span> <b>${i.label}</b> · ${i.score} · ${i.dist_m ? i.dist_m + 'm' : '距离—'}</div>`;
      }).join('') : '<div>前景地面没有找到目标</div>');
    const task = await api('/api/tasks/' + r.task_id);
    const shot = JSON.parse(task.result).shot;
    if (shot) { $('#findShot').src = '/files/' + shot; $('#findShot').style.display = 'block'; }
    if (r.count) {
      $('#findResult').innerHTML += '<div class="row" style="margin-top:6px"><button class="btn-ok btn-sm" onclick="startAutoGrasp()">🦾 一键自主对准并夹取</button><button class="btn-sm" onclick="fetchItem()">旧版取回（replay）</button></div>';
    }
    toast(r.count ? `前景找到 ${r.count} 个` : '前景没有找到');
  } catch (e) { toast('找东西失败：' + e.message); }
}

async function remoteFindStatus() {
  try {
    const r = await api('/api/remote_find/status');
    $('#rfMsg').textContent = r.ok ? `远程推理可用：${r.server}（${r.device || '?'} · ${r.model || ''}）` : `远程推理不可用：${r.server} · ${r.error || ''}`;
  } catch (e) { $('#rfMsg').textContent = '检查失败：' + e.message; }
}

async function remoteFind() {
  const f = $('#rfFile').files[0], q = $('#rfQuery').value.trim();
  if (!f) { $('#rfMsg').textContent = '先选一张图片'; return; }
  if (!q) { $('#rfMsg').textContent = '输入要找什么'; return; }
  const fd = new FormData(); fd.append('image', f); fd.append('query', q);
  if ($('#rfDepth').checked) fd.append('with_depth', 'true');
  $('#rfMsg').textContent = '上传并推理中…'; $('#rfShot').style.display = 'none'; $('#rfDepthImg').style.display = 'none';
  try {
    const r = await (await fetch('/api/remote_find', { method: 'POST', body: fd, credentials: 'include' })).json();
    if (r.detail) throw new Error(typeof r.detail === 'string' ? r.detail : JSON.stringify(r.detail));
    $('#rfMsg').textContent = `完成：${r.count} 个框 · ${r.latency_ms}ms · ${r.device} · ${r.model}`;
    if (r.annotated_jpg_base64) { $('#rfShot').src = 'data:image/jpeg;base64,' + r.annotated_jpg_base64; $('#rfShot').style.display = 'block'; }
    if (r.depth_png_base64) { $('#rfDepthImg').src = 'data:image/png;base64,' + r.depth_png_base64; $('#rfDepthImg').style.display = 'block'; }
    $('#rfResult').innerHTML = r.items.length
      ? r.items.map((it, i) => `<div>${i + 1}. <b>${it.label}</b> 分数 ${it.score} · 框 [${it.box.join(', ')}]${it.dist_m ? ` · 粗估 ${it.dist_m}m` : ''}</div>`).join('')
      : '<div>没有找到</div>';
  } catch (e) { $('#rfMsg').textContent = '失败：' + e.message; }
}

// ---------- Rules (TidyBot Evolution) ----------
async function loadRules() {
  const hh = ($('#ruleHouse') && $('#ruleHouse').value.trim()) || '默认家庭';
  try {
    const [rules, evo] = await Promise.all([
      api('/api/rules'),
      api('/api/rules/evolution?household=' + encodeURIComponent(hh)),
    ]);
    $('#ruleList').innerHTML = rules.length
      ? rules.map(r => `<div class="subpanel" style="margin-bottom:8px"><div class="small">${r.created} · ${r.household}</div><div>${r.rules_text.replace(/\n/g, '<br>')}</div></div>`).join('')
      : '还没有规则';
    const corrs = evo.corrections || [];
    $('#corrList').innerHTML = corrs.length ? corrs.map(c => {
      const badge = c.seen_count >= 3 ? `<span class="chip ok">硬规则 Seen ${c.seen_count}x</span>` : `<span class="chip">Seen ${c.seen_count}x</span>`;
      return `<div style="margin:4px 0">${badge} <b>${c.item}</b> ${c.predicted_place ? '(' + c.predicted_place + ' → ' : ''}<b>${c.correct_place}</b>${c.predicted_place ? ')' : ''}</div>`;
    }).join('') : '暂无纠偏样本';
    const vers = evo.versions || [];
    $('#ruleVersions').innerHTML = vers.length ? vers.map(v => {
      const tag = v.active ? `<span class="chip ok">ACTIVE v${v.version}</span>` : `<span class="chip">v${v.version}</span> <button class="btn-sm" onclick="rollbackRule(${v.id})">一键回滚</button>`;
      const acc = v.canary_acc != null ? ` · 准确率 ${(v.canary_acc * 100).toFixed(1)}%` : '';
      return `<div class="subpanel" style="margin-bottom:8px"><div>${tag}${acc} <span class="small">${v.created}</span></div><div class="small">${v.note || ''}</div><div>${(v.rules_text || '').replace(/\n/g, '<br>')}</div></div>`;
    }).join('') : '还没有版本化规则';
  } catch (_) {}
}
async function induceRules() {
  const lines = $('#ruleEx').value.split('\n').map(s => s.trim()).filter(Boolean);
  try {
    const r = await api('/api/rules', { method: 'POST', body: JSON.stringify({ examples: lines, household: $('#ruleHouse').value || '默认家庭' }) });
    $('#ruleResult').innerHTML = `<div class="chip">${r.model} · v${r.version || 1}</div><div>${r.rules.replace(/\n/g, '<br>')}</div>`;
    loadRules();
  } catch (e) { toast('归纳失败：' + e.message); }
}
async function submitCorrection() {
  const hh = $('#ruleHouse').value.trim() || '默认家庭';
  const item = $('#corrItem').value.trim(), correct_place = $('#corrPlace').value.trim(), predicted_place = $('#corrPred').value.trim();
  if (!item || !correct_place) { $('#corrMsg').textContent = '请填写物品名和纠正目标位置'; return; }
  try {
    const r = await api('/api/rules/correct', { method: 'POST', body: JSON.stringify({ household: hh, item, predicted_place, correct_place }) });
    $('#corrMsg').innerHTML = `<span class="chip ok">已记录</span> ${r.item} → ${r.correct_place}（Seen ${r.seen_count}x${r.hard_rule_ready ? ' · 已升硬规则' : ''}）`;
    loadRules();
  } catch (e) { $('#corrMsg').innerHTML = `<span class="chip bad">失败</span> ${e.message}`; }
}
async function evolveRules() {
  const hh = $('#ruleHouse').value.trim() || '默认家庭';
  try {
    const r = await api('/api/rules/evolve', { method: 'POST', body: JSON.stringify({ household: hh }) });
    $('#corrMsg').innerHTML = `<span class="chip ok">进化成功 v${r.version}</span> 影子金丝雀 ${(r.old_acc * 100).toFixed(1)}% → <b>${(r.new_acc * 100).toFixed(1)}%</b>（应用 ${r.applied_count} 条）`;
    loadRules();
  } catch (e) { $('#corrMsg').innerHTML = `<span class="chip bad">金丝雀拦截</span> ${e.message}`; }
}
async function rollbackRule(vid) {
  const hh = $('#ruleHouse').value.trim() || '默认家庭';
  try {
    const r = await api('/api/rules/rollback', { method: 'POST', body: JSON.stringify({ household: hh, version_id: vid }) });
    toast('已回滚至 v' + r.active_version); loadRules();
  } catch (e) { toast('回滚失败：' + e.message); }
}

// ---------- Rooms, Alerts, Eval ----------
async function loadRooms() {
  const rooms = await api('/api/rooms');
  $('#roomList').innerHTML = rooms.map(r => `<div class="subpanel" style="margin-bottom:8px"><b>${r.name}</b> <span class="small">${r.note || ''}</span><div class="small">${r.landmarks.map(l => `${l.name}（${l.tag_id}）`).join(' · ') || '无地标'}</div></div>`).join('');
  const opts = rooms.map(r => `<option value="${r.id}">${r.name}</option>`).join('');
  $('#lmRoom').innerHTML = opts; $('#alertRoom').innerHTML = opts;
}
async function addRoom() { try { await api('/api/rooms', { method: 'POST', body: JSON.stringify({ name: $('#roomName').value, note: $('#roomNote').value }) }); loadRooms(); toast('已添加'); } catch (e) { toast('失败：' + e.message); } }
async function addLandmark() { try { await api(`/api/rooms/${$('#lmRoom').value}/landmarks`, { method: 'POST', body: JSON.stringify({ name: $('#lmName').value, tag_id: $('#lmTag').value }) }); loadRooms(); toast('已添加'); } catch (e) { toast('失败：' + e.message); } }

async function loadAlerts() {
  const rows = await api('/api/alerts');
  $('#alertTable tbody').innerHTML = rows.map(a => `<tr><td>${a.id}</td><td>${a.kind}</td><td>${a.description}</td><td>${a.status}</td><td>${a.created}</td><td>${a.status === 'open' ? `<button class="btn-sm" onclick="resolveAlert(${a.id})">标记已处理</button>` : ''}</td></tr>`).join('');
}
async function addAlert() { try { const r = await api('/api/alerts', { method: 'POST', body: JSON.stringify({ room_id: +$('#alertRoom').value, kind: $('#alertKind').value, description: $('#alertDesc').value }) }); toast('已生成告警 #' + r.id); loadAlerts(); } catch (e) { toast('失败：' + e.message); } }
async function resolveAlert(id) { try { await api(`/api/alerts/${id}/resolve`, { method: 'POST' }); loadAlerts(); } catch (e) { toast('失败：' + e.message); } }

async function loadEval() {
  const ev = await api('/api/eval'), rows = [];
  const f1 = ev['F1 NYU-D']; if (f1) rows.push(['F1 单目深度', 'AbsRel / δ1', `${f1.abs_rel} / ${f1.delta1}`, '0.053 / 0.973']);
  const f2 = ev['F2 COCO(500)']; if (f2) rows.push(['F2 开放词汇', 'AP(前 500 张)', f2.AP, '48.4']);
  const f2f = ev['F2 COCO(全量)']; if (f2f) rows.push(['F2 开放词汇', 'AP(全量 ' + f2f.n_images + ' 张)', f2f.AP, '48.4']);
  const f3 = ev['F3 TidyBot(20)']; if (f3) rows.push(['F3 收纳归纳', '两类准确率(20 场景)', `${f3.examples_only_acc}% / ${f3.summarization_acc}%`, '78.5% / 91.2%']);
  const f396 = ev['F3 TidyBot(96)']; if (f396) rows.push(['F3 收纳归纳', '两类准确率(96 场景)', `${f396.examples_only_acc}% / ${f396.summarization_acc}%`, '78.5% / 91.2%']);
  const f3zh = ev['F3 中文场景(40)']; if (f3zh) rows.push(['F3 收纳归纳', '两类准确率(中文 40 场景)', `${f3zh.examples_only_acc}% / ${f3zh.summarization_acc}%`, '论文 78.5% / 91.2%']);
  const da = ev['F1 DA-2K']; if (da) rows.push(['F1 单目深度', 'DA-2K 点对准确率', da.accuracy, '95.3%']);
  const rc = ev['F2 RefCOCO']; if (rc && rc.results) { Object.entries(rc.results).forEach(([sp, r]) => rows.push(['F2 指代定位', 'RefCOCO ' + sp + ' Top-1', r.accuracy + '%（' + r.n_refs + ' 条）', '论文 ' + r.paper_accuracy + '%'])); }
  $('#evalTable tbody').innerHTML = rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('') || '<tr><td colspan="4">暂无结果</td></tr>';
}

// ---------- DataHub ----------
let DH = null, DHPOINT = { u: null, v: null };
async function loadDataHub() {
  try {
    DH = await api('/api/data-hub/ranging-overview');
    const lock = DH.lock || {}, b = lock.method_b || {}, c = lock.method_c || {};
    $('#dhLock').innerHTML = [
      `<div>版本：${lock.version || '—'}</div>`,
      `<div>B：a=${b.a ?? '—'} · y_h=${b.y_h ?? '—'} · AbsRel=${b.absrel ?? '—'}</div>`,
      `<div>C：a=${c.a ?? '—'} · b=${c.b ?? '—'} · AbsRel=${c.absrel ?? '—'}</div>`,
      `<div>alpha_fuse：${lock.alpha_fuse ?? '—'}</div>`,
      `<div>数据集：${(lock.dataset && lock.dataset.files) || '—'} 张 / ${(lock.dataset && lock.dataset.points) || '—'} 点</div>`,
    ].join('');
    const q = DH.quota || {};
    $('#dhQuota').innerHTML = `<div><b>进度：${DH.n_points || 0} / ${DH.target_points || 30} 点</b></div>` +
      (Object.keys(q).length ? Object.entries(q).map(([k, v]) => `<div>${k}：${v} 点</div>`).join('') : '暂无');
    const ms = DH.methods_summary || {}, ma = ms.method_a || {}, mb = ms.method_b || {}, mc = ms.method_c || {};
    $('#dhABC').innerHTML = [
      `<div>A 固定针孔：<b>${ma.mean_err_pct == null ? '不适用(v≤180)' : ma.mean_err_pct + '%'}</b>（${ma.valid || 0} 点）</div>`,
      `<div>B 地平面标定：<b>${mb.mean_err_pct == null ? '—' : mb.mean_err_pct + '%'}</b>（${mb.valid || 0} 点）</div>`,
      `<div>C 深度标定：<b>${mc.mean_err_pct != null ? mc.mean_err_pct + '%' : (mc.eval_absrel_pct != null ? mc.eval_absrel_pct + '%（评测）' : (mc.lock_absrel_pct != null ? mc.lock_absrel_pct + '%（锁）' : '—'))}</b></div>`,
    ].join('');
    $('#dhA').value = Number(b.a ?? 90.12);
    $('#dhYh').value = Number(b.y_h ?? -12);
    const sel = $('#dhImg'), imgs = DH.images || [], cur = sel.value;
    sel.innerHTML = imgs.map(f => `<option value="${f}">${f}</option>`).join('') || '<option value="">无标定图</option>';
    if (cur && imgs.includes(cur)) sel.value = cur;
    dhPickImage(); dhRecalc();
  } catch (e) { $('#dhMsg').textContent = '加载失败：' + e.message; }
}
function dhRecalc() {
  if (!DH) return;
  const a = Number($('#dhA').value), yh = Number($('#dhYh').value);
  setText($('#dhAV'), a.toFixed(2)); setText($('#dhYhV'), yh.toFixed(0));
  const pts = (DH.points || []).map(p => {
    const den = Number(p.v_px) - yh;
    const z = den > 1 ? a / den : null;
    const err = z ? Math.abs(z - p.gt_m) / p.gt_m * 100 : null;
    return { ...p, z, err };
  });
  const errs = pts.map(p => p.err).filter(x => x != null);
  const mean = errs.length ? errs.reduce((x, y) => x + y, 0) / errs.length : null;
  $('#dhSummary').innerHTML = `预览 AbsRel：<b>${mean == null ? '—' : mean.toFixed(2) + '%'}</b>（${errs.length}/${pts.length} 点有效）`;
  $('#dhTable tbody').innerHTML = pts.map(p => `<tr><td>${p.file || ''}</td><td>${p.object || ''}</td><td>${p.surface || ''}/${p.light || ''}</td><td>${p.v_px}</td><td>${p.gt_m}</td><td>${p.pred_a_m == null ? '—' : p.pred_a_m}</td><td>${p.err_a_pct == null ? '—' : p.err_a_pct + '%'}</td><td>${p.z == null ? '—' : p.z.toFixed(3)}</td><td>${p.err == null ? '—' : p.err.toFixed(1) + '%'}</td></tr>`).join('') || '<tr><td colspan="9">暂无标定点</td></tr>';
}
async function dhUploadImage() {
  const inp = $('#dhUploadFile');
  if (!inp || !inp.files || !inp.files.length) { $('#dhUploadMsg').textContent = '请先选择图片'; return; }
  const fd = new FormData(); fd.append('image', inp.files[0]);
  try {
    const res = await fetch('/api/data-hub/upload', { method: 'POST', body: fd, credentials: 'same-origin' });
    const d = await res.json();
    if (!res.ok) throw new Error(d.detail || res.status);
    $('#dhUploadMsg').innerHTML = `<span class="chip ok">已上传</span> ${d.file}`;
    inp.value = '';
    await loadDataHub();
    $('#dhImg').value = d.file; dhPickImage();
  } catch (e) { $('#dhUploadMsg').innerHTML = `<span class="chip bad">上传失败</span> ${e.message}`; }
}
function dhReset() {
  if (!DH) return;
  const b = (DH.lock || {}).method_b || {};
  $('#dhA').value = Number(b.a ?? 90.12); $('#dhYh').value = Number(b.y_h ?? -12); dhRecalc();
}
function dhPickImage() {
  const f = $('#dhImg').value, img = $('#dhPic'), dot = $('#dhDot');
  DHPOINT = { u: null, v: null }; dot.style.display = 'none';
  $('#dhPoint').textContent = '未选点'; $('#dhSaveMsg').textContent = '';
  if (!f) { img.removeAttribute('src'); return; }
  img.src = '/api/data-hub/image/' + encodeURIComponent(f);
}
function dhClick(e) {
  const img = $('#dhPic');
  if (!img.naturalWidth) return;
  const u = e.offsetX * img.naturalWidth / img.clientWidth;
  const v = e.offsetY * img.naturalHeight / img.clientHeight;
  DHPOINT = { u: Math.round(u * 10) / 10, v: Math.round(v * 10) / 10 };
  const dot = $('#dhDot');
  dot.style.left = e.offsetX + 'px'; dot.style.top = e.offsetY + 'px'; dot.style.display = 'block';
  $('#dhPoint').textContent = `u=${DHPOINT.u.toFixed(1)} · v=${DHPOINT.v.toFixed(1)}（原图 ${img.naturalWidth}×${img.naturalHeight}）`;
}
async function dhSavePoint() {
  if (DHPOINT.u == null) { $('#dhSaveMsg').textContent = '先在图片上点物体底部接触点'; return; }
  const file = $('#dhImg').value;
  if (!file) { $('#dhSaveMsg').textContent = '没有可标注的图片'; return; }
  try {
    const r = await api('/api/data-hub/measurement', {
      method: 'POST',
      body: JSON.stringify({
        file, object: $('#dhObj').value, distance_m: Number($('#dhDist').value),
        u_px: DHPOINT.u, v_px: DHPOINT.v, surface: $('#dhSurface').value, light: $('#dhLight').value,
      }),
    });
    const msg = `<span class="chip ok">已保存</span> ${r.row.object} · ${r.row.distance_m}m · u=${r.row.u_px}, v=${r.row.v_px}`;
    await loadDataHub();
    $('#dhSaveMsg').innerHTML = msg;
  } catch (e) { $('#dhSaveMsg').innerHTML = `<span class="chip bad">保存失败</span> ${e.message}`; }
}
async function dhCommit(force) {
  try {
    const r = await api('/api/data-hub/recalibrate-commit', { method: 'POST', body: JSON.stringify({ force: !!force }) });
    $('#dhMsg').innerHTML = `<span class="chip ok">已写入</span> a=${r.fit.a} · y_h=${r.fit.y_h} · AbsRel=${(r.fit.absrel * 100).toFixed(2)}% · 金丝雀=${r.canary_passed ? '通过' : '强制跳过'}`;
    await loadDataHub();
  } catch (e) { $('#dhMsg').innerHTML = `<span class="chip bad">提交失败</span> ${e.message}`; }
}

// ---------- EvalHub Arena & Z3 Sandbox ----------
let EH = null, EH_IMG = new Image(), EH_IMG_NAME = '';
const EH_COLORS = { '水瓶': '#ef4444', '收纳包': '#22c55e', '纸箱': '#f59e0b', '其他': '#94a3b8' };

async function loadEvalHub() {
  try {
    EH = await api('/api/eval-hub/arena');
    const clsTxt = Object.entries(EH.class_counts || {}).map(([k, v]) => `${k}:${v}`).join(' · ');
    $('#ehMeta').innerHTML = `GT：<b>${EH.n_frames}</b> 张 / <b>${EH.n_gt}</b> 计分框（${clsTxt}），忽略 ${EH.n_ignore} 框（IoU≥${EH.iou_thr}）`;
    const ms = EH.models || [];
    $('#ehSummaryTable tbody').innerHTML = ms.map(m => {
      const cc = m.cross_class || {};
      const ccTxt = (cc.detail || []).map(d => `${d.pred}→${d.gt}:${d.count}`).join(', ') || '无';
      return `<tr><td><b>${m.title}</b></td><td>${m.loc.ap}（F1 ${m.loc.best_f1}）</td><td><b>${m.by_class.mAP}</b></td><td>${m.by_class.macro_f1}</td><td>${cc.wrong || 0}（${ccTxt}）</td><td>${m.latency_ms ?? '—'} ms</td></tr>`;
    }).join('') || '<tr><td colspan="6">暂无模型数据</td></tr>';
    const opts = ms.map(m => `<option value="${m.id}">${m.title}</option>`).join('');
    $('#ehDetailModel').innerHTML = opts; $('#ehModelA').innerHTML = opts; $('#ehModelB').innerHTML = opts;
    if (ms.some(m => m.id === 'gdino_joint')) { $('#ehDetailModel').value = 'gdino_joint'; $('#ehModelB').value = 'gdino_joint'; }
    if (ms.some(m => m.id === 'gdino')) $('#ehModelA').value = 'gdino';
    $('#ehFrame').innerHTML = (EH.frames || []).map(f => `<option value="${f}">${f}</option>`).join('');
    ehRenderDetail(); ehDrawArena();
  } catch (e) { $('#ehMeta').textContent = '加载失败：' + e.message; }
}
function ehRenderDetail() {
  if (!EH) return;
  const m = (EH.models || []).find(x => x.id === $('#ehDetailModel').value);
  if (!m) return;
  const pc = m.by_class.per_class || {};
  $('#ehClassTable tbody').innerHTML = (EH.classes || []).map(c => {
    const s = pc[c]; if (!s) return '';
    return `<tr><td>${c}</td><td>${s.n_gt}</td><td>${s.n_det}</td><td><b>${s.ap}</b></td><td>${s.best.f1}（@${s.best.score_thr}，TP ${s.best.tp}/${s.n_gt}）</td><td>${s.fixed.tp}/${s.fixed.fp}</td><td>${s.fixed.recall} / ${s.fixed.f1}</td></tr>`;
  }).join('');
}
function ehStepFrame(delta) {
  const sel = $('#ehFrame'); if (!sel || !sel.options.length) return;
  sel.selectedIndex = (sel.selectedIndex + delta + sel.options.length) % sel.options.length;
  ehDrawArena();
}
function ehDrawBoxes(canvas, img, boxes, isGT) {
  const ctx = canvas.getContext('2d');
  canvas.width = img.naturalWidth || 640; canvas.height = img.naturalHeight || 360;
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
  ctx.lineWidth = 2; ctx.font = '13px sans-serif';
  boxes.forEach(b => {
    const xy = isGT ? b.xyxy : b.box, lab = b.label || '', col = EH_COLORS[lab] || '#38bdf8';
    ctx.strokeStyle = col; ctx.strokeRect(xy[0], xy[1], xy[2] - xy[0], xy[3] - xy[1]);
    const txt = isGT ? lab : `${lab} ${Number(b.score).toFixed(2)}`;
    const tw = ctx.measureText(txt).width + 8, ty = Math.max(16, xy[1]);
    ctx.fillStyle = col; ctx.fillRect(xy[0], ty - 16, tw, 16);
    ctx.fillStyle = '#000'; ctx.fillText(txt, xy[0] + 4, ty - 3);
  });
}
function ehDrawArena() {
  if (!EH) return;
  const fn = $('#ehFrame').value, thr = Number($('#ehThr').value);
  setText($('#ehThrV'), thr.toFixed(2));
  if (!fn) return;
  const render = () => {
    const gtBoxes = (EH.gt_by_frame || {})[fn] || [];
    const mA = (EH.models || []).find(x => x.id === $('#ehModelA').value);
    const mB = (EH.models || []).find(x => x.id === $('#ehModelB').value);
    const bA = mA ? ((mA.boxes_by_frame || {})[fn] || []).filter(x => x.score >= thr) : [];
    const bB = mB ? ((mB.boxes_by_frame || {})[fn] || []).filter(x => x.score >= thr) : [];
    setText($('#ehCapGT'), `人工 GT（${gtBoxes.length} 框）`);
    setText($('#ehCapA'), `${mA ? mA.title : '模型 A'}（${bA.length} 框）`);
    setText($('#ehCapB'), `${mB ? mB.title : '模型 B'}（${bB.length} 框）`);
    ehDrawBoxes($('#ehCanvGT'), EH_IMG, gtBoxes, true);
    ehDrawBoxes($('#ehCanvA'), EH_IMG, bA, false);
    ehDrawBoxes($('#ehCanvB'), EH_IMG, bB, false);
  };
  if (EH_IMG_NAME === fn && EH_IMG.complete && EH_IMG.naturalWidth) { render(); return; }
  EH_IMG_NAME = fn;
  EH_IMG.onload = render;
  EH_IMG.src = '/api/eval-hub/frame/' + encodeURIComponent(fn);
}
function ehZ3Preset(kind) {
  const presets = {
    safe: { act: 'move', surf: 'tile', d: '0.62', v: 0.35, tau: 0.25, bat: 82, q: 0, x: 0.3, arm: 40, du: 0.04, estop: false },
    m01: { act: 'move', surf: 'tile', d: '', v: 0.35, tau: 0.25, bat: 82, q: 0, x: 0.3, arm: 40, du: 0.04, estop: false },
    m02: { act: 'move', surf: 'tile', d: '0.20', v: 0.6, tau: 0.25, bat: 82, q: 0, x: 0.3, arm: 40, du: 0.04, estop: false },
    m03: { act: 'move', surf: 'tile', d: '0.45', v: 0.6, tau: 0.5, bat: 82, q: 0, x: 0.3, arm: 40, du: 0.04, estop: false },
    m04: { act: 'grab', surf: 'tile', d: '0.58', v: 0.0, tau: 0.25, bat: 82, q: 0, x: 0.0, arm: 40, du: 0.04, estop: false },
    m07: { act: 'move', surf: 'tile', d: '0.62', v: 0.35, tau: 0.25, bat: 82, q: 0, x: 0.3, arm: 40, du: 0.04, estop: true },
  }[kind];
  if (!presets) return;
  $('#z3Act').value = presets.act; $('#z3Surf').value = presets.surf; $('#z3D').value = presets.d;
  $('#z3V').value = presets.v; $('#z3Tau').value = presets.tau; $('#z3Bat').value = presets.bat;
  $('#z3Q').value = presets.q; $('#z3X').value = presets.x; $('#z3Arm').value = presets.arm;
  $('#z3Du').value = presets.du; $('#z3Estop').checked = presets.estop;
  ehRunZ3();
}
async function ehRunZ3() {
  const dRaw = $('#z3D').value.trim();
  const body = {
    action: $('#z3Act').value, surface: $('#z3Surf').value,
    d_pred: dRaw === '' ? null : Number(dRaw),
    speed_m_s: Number($('#z3V').value), latency_s: Number($('#z3Tau').value),
    battery_pct: Number($('#z3Bat').value), queue_size: Number($('#z3Q').value),
    x: Number($('#z3X').value), y: 0,
    arm_dx_mm: Number($('#z3Arm').value), du_px: Number($('#z3Du').value),
    estop: $('#z3Estop').checked,
  };
  try {
    const r = await api('/api/eval-hub/verify-z3-motion', { method: 'POST', body: JSON.stringify(body) });
    const core = (r.unsat_core || []).join(', ') || '无冲突';
    $('#ehZ3Out').innerHTML = `<span class="chip ${r.ok ? 'ok' : 'bad'}">${r.status}（${r.backend}）</span> 制动距离 ${r.computed.braking_dist_m}m · 安全下界 ${r.computed.safe_dist_lower_m ?? 'null'}m · 冲突契约：<b>${core}</b>`;
  } catch (e) { $('#ehZ3Out').innerHTML = `<span class="chip bad">校验出错</span> ${e.message}`; }
}

// ---------- Device, Audit, Assistant ----------
async function loadDevice() {
  const [st, a] = await Promise.all([api('/api/control/state'), api('/api/audit')]);
  setText($('#deviceState'), JSON.stringify(st, null, 2));
  $('#limSpeed').value = st.speed_limit; $('#limMove').value = st.max_move; $('#limArm').value = st.arm_limit_mm;
  if ($('#limYawScale') && st.yaw_scale != null) $('#limYawScale').value = Number(st.yaw_scale).toFixed(2);
  $('#ctrlAudit').innerHTML = (a.control || []).slice(-20).map(e =>
    `<div>${e.ts || ''} · ${e.event} ${JSON.stringify(Object.fromEntries(Object.entries(e).filter(([k]) => !['ts', 'event'].includes(k))))}</div>`).join('') || '暂无';
}
async function connectRobot(mode) {
  try {
    await api('/api/control/connect', { method: 'POST', body: JSON.stringify({ mode }) });
    toast('已连接 ' + mode); pollState(true); if (state.view === 'device') loadDevice();
  } catch (e) { toast('连接失败：' + e.message); }
}
async function disconnectRobot() {
  try { await api('/api/control/disconnect', { method: 'POST' }); toast('已断开'); pollState(true); }
  catch (e) { toast('断开失败：' + e.message); }
}
async function setLimits() {
  try {
    await api('/api/control/limits', {
      method: 'POST',
      body: JSON.stringify({
        speed_limit: +$('#limSpeed').value,
        max_move: +$('#limMove').value,
        arm_limit_mm: +$('#limArm').value,
        yaw_scale: $('#limYawScale') ? +$('#limYawScale').value : undefined,
      }),
    });
    toast('已保存限幅'); pollState(true);
  } catch (e) { toast('失败：' + e.message); }
}
async function loadAudit() {
  const a = await api('/api/audit');
  $('#backendAudit').innerHTML = (a.backend || []).map(r => `<div>${r.ts} · ${r.user} · ${r.action} ${r.detail || ''}</div>`).join('') || '暂无';
}
async function askAssist() {
  const q = $('#assistQ').value.trim(); if (!q) return;
  const log = $('#assistLog');
  log.innerHTML += `<div class="msg me">${q}</div>`;
  $('#assistQ').value = '';
  try {
    const r = await api('/api/assistant?q=' + encodeURIComponent(q));
    let extra = '';
    if (r.action === 'find' && r.query) { $('#findQ').value = r.query; extra = ' <a href="#" onclick="nav(\'find\');taskFind();return false">去执行</a>'; }
    if (r.action === 'ledger' && r.recheck_obj_id) { extra = ` <a href="#" onclick="recheckLedgerObject(${r.recheck_obj_id});return false">🎯 定向复巡</a>`; }
    if (r.action === 'patrol') extra = ' <a href="#" onclick="nav(\'patrol\');return false">去巡检页</a>';
    if (r.action === 'rules') extra = ' <a href="#" onclick="nav(\'rules\');return false">去录入示例</a>';
    log.innerHTML += `<div class="msg">${r.reply}${extra}</div>`;
    log.scrollTop = log.scrollHeight;
  } catch (e) { log.innerHTML += `<div class="msg">出错了：${e.message}</div>`; }
}

// ---------- Bootstrap ----------
api('/api/me').then(u => {
  setDisplay($('#login'), 'none');
  setDisplay($('#app'), 'block');
  state.me = u;
  setText($('#who'), `${u.username} · ${u.role}`);
  nav('dashboard');
  startStatePolling();
}).catch(() => {});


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
