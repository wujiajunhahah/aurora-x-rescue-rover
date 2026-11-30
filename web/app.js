(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const SERVO_MIN = 35, SERVO_MAX = 145, DEAD = 0.35, HEARTBEAT_MS = 140;

  // ---------- 设置 ----------
  const store = {
    get: (k, d) => { try { const v = localStorage.getItem('car.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set: (k, v) => { try { localStorage.setItem('car.' + k, JSON.stringify(v)); } catch { /* 隐私模式下忽略 */ } },
  };
  const settings = { invert: store.get('invert', false), left: store.get('left', false), haptic: store.get('haptic', true) };

  // ---------- 与后端通信 ----------
  let apiFails = 0;
  function post(path, body) {
    return fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}), keepalive: true })
      .then((r) => r.json())
      .then((j) => { apiFails = 0; return j; })
      .catch(() => { if (++apiFails >= 2) banner('Console unreachable. The car stops by itself.', 'bad'); return null; });
  }
  const beaconRelease = () => { try { navigator.sendBeacon('/api/release', new Blob(['{}'], { type: 'application/json' })); } catch { /* 无 */ } };

  let bannerTimer = 0;
  function banner(text, kind = 'bad', ttl = 3000) {
    const el = $('#banner');
    el.textContent = text;
    el.className = 'show' + (kind === 'info' ? ' info' : '');
    clearTimeout(bannerTimer);
    if (ttl) bannerTimer = setTimeout(() => (el.className = ''), ttl);
  }
  const buzz = (ms = 12) => { if (settings.haptic && navigator.vibrate) navigator.vibrate(ms); };

  // ---------- 虚拟摇杆 ----------
  class Stick {
    constructor(el, onVec) {
      this.el = el; this.knob = $('.knob', el); this.onVec = onVec; this.id = null; this.vec = { x: 0, y: 0 };
      el.addEventListener('pointerdown', (e) => this.down(e));
      el.addEventListener('pointermove', (e) => this.move(e));
      ['pointerup', 'pointercancel'].forEach((t) => el.addEventListener(t, (e) => this.up(e)));
    }
    down(e) {
      if (this.id !== null) return;
      // 浮动摇杆：手指按下的位置就是摇杆中心（按偏了也不会一上来就被当成横移）
      this.id = e.pointerId; this.origin = { x: e.clientX, y: e.clientY };
      this.el.setPointerCapture(e.pointerId); this.el.classList.add('drag'); this.move(e);
    }
    move(e) {
      if (e.pointerId !== this.id) return;
      const r = this.el.getBoundingClientRect(), R = r.width / 2, lim = R * 0.62;
      let dx = e.clientX - this.origin.x, dy = e.clientY - this.origin.y;
      const d = Math.hypot(dx, dy);
      if (d > lim) { dx *= lim / d; dy *= lim / d; }
      this.knob.style.transform = `translate(${dx}px,${dy}px)`;
      this.vec = { x: dx / lim, y: dy / lim };
      this.onVec(this.vec);
    }
    up(e) { if (e && e.pointerId !== this.id) return; this.reset(); }
    reset() {
      this.id = null; this.el.classList.remove('drag'); this.knob.style.transform = '';
      this.vec = { x: 0, y: 0 }; this.onVec(this.vec);
    }
  }

  // ---------- 运动意图：把摇杆 / 键盘合成为唯一的离散动作 ----------
  const intent = { move: null, turn: null, keys: null, last: null };
  // 方向带粘性：手指刚按下、还没推到位时位置常是斜的，不能一闪而过地发出横移
  const AXES = { forward: [0, -1], backward: [0, 1], right: [1, 0], left: [-1, 0] };
  const ENTER = { forward: 40, backward: 40, right: 25, left: 25 }, KEEP = 60;
  let lastMove = null;
  const moveDir = (v) => {
    const r = Math.hypot(v.x, v.y);
    if (r < DEAD) return (lastMove = null);
    const off = (m) => Math.acos(Math.max(-1, Math.min(1, (v.x * AXES[m][0] + v.y * AXES[m][1]) / r))) * 180 / Math.PI;
    if (lastMove && off(lastMove) <= KEEP) return { m: lastMove, s: r };
    const m = Object.keys(AXES).find((k) => off(k) <= ENTER[k]) || null;
    lastMove = m;
    return m ? { m, s: r } : null;
  };
  const turnDir = (v) => (Math.abs(v.x) < DEAD ? null : { m: v.x > 0 ? 'rotate_right' : 'rotate_left', s: Math.abs(v.x) });
  const stickMove = new Stick($('#stickMove'), (v) => { intent.move = moveDir(v); paintArrows(); });
  const stickTurn = new Stick($('#stickTurn'), (v) => { intent.turn = turnDir(v); paintArrows(); });

  function desired() {
    if (intent.keys) return intent.keys;
    const a = intent.move, b = intent.turn;
    if (a && b) return (a.s >= b.s ? a : b).m;
    return a ? a.m : b ? b.m : null;
  }
  function paintArrows() {
    const d = desired();
    const hot = { forward: ['#stickMove .up'], backward: ['#stickMove .down'], left: ['#stickMove .left'], right: ['#stickMove .right'],
      rotate_left: ['#stickTurn .left'], rotate_right: ['#stickTurn .right'] }[d] || [];
    $$('.arrow').forEach((a) => a.classList.remove('hot'));
    hot.forEach((s) => $(s).classList.add('hot'));
  }
  function tick() {
    if (estopped) return;
    const d = desired();
    if (d) { post('/api/hold', { motion: d }); if (d !== intent.last) buzz(); }
    else if (intent.last) post('/api/release');
    intent.last = d;
  }
  setInterval(tick, HEARTBEAT_MS);
  function releaseAll() {
    stickMove.reset(); stickTurn.reset(); intent.keys = null; keys.clear(); intent.last = null; paintArrows(); beaconRelease();
  }
  document.addEventListener('visibilitychange', () => { if (document.hidden) releaseAll(); });
  addEventListener('pagehide', releaseAll);
  addEventListener('blur', releaseAll);
  $('#controls').addEventListener('contextmenu', (e) => e.preventDefault());

  // ---------- 键盘（电脑上调试） ----------
  const keys = new Set();
  const KEYMAP = { w: 'forward', s: 'backward', a: 'left', d: 'right', q: 'rotate_left', e: 'rotate_right' };
  addEventListener('keydown', (e) => {
    if (e.repeat || e.target.matches('input,textarea')) return;
    const k = e.key.toLowerCase();
    if (KEYMAP[k]) { keys.add(k); intent.keys = KEYMAP[[...keys].pop()]; paintArrows(); }
    else if (k === ' ') { e.preventDefault(); toggleEstop(); }
    else if (k === 'arrowup') stepServo(+5); else if (k === 'arrowdown') stepServo(-5);
    else if (k === 'escape') releaseAll();
  });
  addEventListener('keyup', (e) => {
    const k = e.key.toLowerCase();
    if (KEYMAP[k]) { keys.delete(k); intent.keys = keys.size ? KEYMAP[[...keys].pop()] : null; paintArrows(); }
  });

  // ---------- 脉冲（小步） ----------
  const nudge = (motion, ms) => () => { if (!estopped) { post('/api/pulse', { motion, ms }); buzz(8); } };
  $('#nudgeL').onclick = nudge('rotate_left', 150);
  $('#nudgeR').onclick = nudge('rotate_right', 150);
  $('#nudgeF').onclick = nudge('forward', 150);

  // ---------- 急停 ----------
  let estopped = false;
  function paintEstop() {
    $('#estop').classList.toggle('on', estopped);
    $('#estop').setAttribute('aria-pressed', String(estopped));
    $('#estopSub').textContent = estopped ? 'Locked · tap to release' : 'Emergency stop';
    $('.big', $('#estop')).textContent = estopped ? 'LOCKED' : 'STOP';
  }
  async function toggleEstop() {
    releaseAll();
    estopped = !estopped; paintEstop(); buzz(estopped ? 60 : 20);
    if (estopped) { banner('Emergency stop. Tap the button to release.', 'bad', 0); await post('/api/estop'); }
    else { $('#banner').className = ''; await post('/api/reset'); }
  }
  $('#estop').addEventListener('click', toggleEstop);

  // ---------- 摄像头舵机 ----------
  let angle = 90, servoTimer = 0, servoDirty = false, servoCenter = 90;  // 中心以服务端配置为准
  const dirSign = () => (settings.invert ? -1 : 1);
  function paintServo() {
    const pct = ((angle - SERVO_MIN) / (SERVO_MAX - SERVO_MIN)) * 100;
    $('#camTrack .fill').style.width = pct + '%';
    $('#camTrack .thumb').style.left = pct + '%';
    $('#camAngle').textContent = angle + '°';
    $('#servoVal').textContent = angle + '°';
    const phi = Math.max(-1, Math.min(1, (angle - servoCenter) / 55)) * (80 * Math.PI / 180);
    const nx = 60 + 40 * Math.sin(phi), ny = 62 - 40 * Math.cos(phi);
    $('#gNeedle').setAttribute('x2', nx.toFixed(1)); $('#gNeedle').setAttribute('y2', ny.toFixed(1));
    const ax = 60 + 45 * Math.sin(phi), ay = 62 - 45 * Math.cos(phi);
    $('#gArc').setAttribute('d', `M60 17 A45 45 0 0 ${phi >= 0 ? 1 : 0} ${ax.toFixed(1)} ${ay.toFixed(1)}`);
  }
  function setAngle(a) {
    angle = clamp(Math.round(a), SERVO_MIN, SERVO_MAX); paintServo(); servoDirty = true;
    if (!servoTimer) servoTimer = setTimeout(() => { servoTimer = 0; if (servoDirty) { servoDirty = false; post('/api/servo', { angle }); } }, 110);
  }
  const stepServo = (d) => setAngle(angle + d * dirSign());
  $('#camUp').onclick = () => stepServo(+5);
  $('#camDown').onclick = () => stepServo(-5);
  $('#camCenter').onclick = () => { setAngle(servoCenter); buzz(15); };
  $('#camSetCenter').onclick = async () => {
    const r = await post('/api/servo_center', { angle });
    if (r && r.ok) { servoCenter = r.servo_center; banner(`Camera center set to ${servoCenter}°`, 'info', 2500); buzz(20); }
  };
  const track = $('#camTrack');
  const fromTrack = (e) => { const r = track.getBoundingClientRect(); setAngle(SERVO_MIN + clamp((e.clientX - r.left) / r.width, 0, 1) * (SERVO_MAX - SERVO_MIN)); };
  track.addEventListener('pointerdown', (e) => { track.setPointerCapture(e.pointerId); fromTrack(e); });
  track.addEventListener('pointermove', (e) => { if (track.hasPointerCapture(e.pointerId)) fromTrack(e); });
  // 在画面上左右拖动也能转摄像头
  const view = $('#view'); let drag = null;
  view.addEventListener('pointerdown', (e) => { if (mode === 'auto' || e.target.closest('#top,.camctl,#recTag')) return; drag = { id: e.pointerId, x: e.clientX, a: angle }; view.setPointerCapture(e.pointerId); });
  view.addEventListener('pointermove', (e) => { if (drag && e.pointerId === drag.id) setAngle(drag.a + ((e.clientX - drag.x) / view.clientWidth) * 110 * dirSign()); });
  ['pointerup', 'pointercancel'].forEach((t) => view.addEventListener(t, () => (drag = null)));

  // ---------- 侧栏 ----------
  const sheet = $('#sheet'), scrim = $('#scrim');
  const openSheet = (on) => { sheet.classList.toggle('open', on); scrim.classList.toggle('show', on); sheet.setAttribute('aria-hidden', String(!on)); };
  $('#btnSheet').onclick = () => openSheet(true);
  $('#btnClose').onclick = () => openSheet(false);
  scrim.onclick = () => openSheet(false);
  $$('#tabs button').forEach((b) => (b.onclick = () => {
    $$('#tabs button').forEach((x) => x.classList.toggle('on', x === b));
    $$('.tab').forEach((t) => t.classList.toggle('on', t.id === 'tab-' + b.dataset.tab));
  }));

  $('#setInvert').checked = settings.invert; $('#setLeft').checked = settings.left; $('#setHaptic').checked = settings.haptic;
  const applyLayout = () => { $('#padLeft').style.order = settings.left ? 3 : 1; $('#padRight').style.order = settings.left ? 1 : 3; };
  $('#setInvert').onchange = (e) => { settings.invert = e.target.checked; store.set('invert', settings.invert); };
  $('#setLeft').onchange = (e) => { settings.left = e.target.checked; store.set('left', settings.left); applyLayout(); };
  $('#setHaptic').onchange = (e) => { settings.haptic = e.target.checked; store.set('haptic', settings.haptic); };
  $('.mid').style.order = 2; applyLayout();

  // ---------- 抓拍与录制 ----------
  $('#btnSnap').onclick = async () => {
    const r = await post('/api/snapshot');
    $('#snapNote').textContent = r && r.ok ? `Saved ${r.file} on the laptop.` : 'No frame to save yet.';
  };
  let recording = false;
  $('#btnRec').onclick = async () => { await post('/api/record', { on: !recording }); };

  // ---------- 视频 ----------
  const img = $('#video');
  const loadStream = () => { img.src = '/api/stream?t=' + Date.now(); };
  img.addEventListener('error', () => setTimeout(loadStream, 1500));
  loadStream();

  // ---------- 巡检模式 ----------
  let mode = 'manual', patrolActive = false;
  const ACTIVE = ['SCAN', 'CONFIRM', 'PROBE', 'ALIGN', 'TURN', 'APPROACH'];
  function setMode(m) {
    if (m === mode) return;
    if (m === 'manual' && patrolActive) post('/api/patrol', { action: 'stop' });
    mode = m; releaseAll();
    $('#app').classList.toggle('auto', m === 'auto');
    $('#autoPanel').hidden = m !== 'auto';
    $$('.seg button').forEach((b) => { const on = b.dataset.mode === m; b.classList.toggle('on', on); b.setAttribute('aria-selected', String(on)); });
  }
  $$('.seg button').forEach((b) => (b.onclick = () => setMode(b.dataset.mode)));
  // 开车前检查：车轮方向要人眼看（架空后点按钮，各转 0.2 s）
  $$('#preflight [data-pulse]').forEach((b) => (b.onclick = () => { post('/api/pulse', { motion: b.dataset.pulse, ms: 200 }); buzz(15); }));
  $('#btnCal').onclick = async () => {
    const r = await post('/api/calibrate', {});
    if (r && r.ok === false) banner(r.error || 'Calibration is already running.', 'bad', 4000);
    else banner('Calibrating: the camera turns, then the car turns a little left and right.', 'info', 4000);
  };
  function paintPreflight(s) {
    const L = s.link, S = s.stream, D = s.detector, C = s.calibration, cfg = s.patrol_config;
    const rows = [
      ['Network', s.mock ? 'ok' : s.net_warning ? 'bad' : 'ok', s.mock ? 'simulator' : s.net_warning || 'direct, no proxy tunnel'],
      ['Camera', S.connected ? 'ok' : 'bad', S.connected ? `${S.fps.toFixed(1)} fps` : (S.error || 'no video')],
      ['Commands', L.ok ? 'ok' : L.ok === false ? 'bad' : 'wait', L.ok ? `${L.latency_ms} ms` : (L.error || 'not sent yet')],
      ['Firmware', s.config_ok ? 'ok' : s.config_ok === false ? 'bad' : 'wait', s.config_ok ? 'watchdog, e-stop, mute set' : s.config_ok === false ? 'config not delivered' : 'waiting'],
      ['Detector', D.state === 'ready' ? 'ok' : D.state === 'failed' ? 'bad' : 'wait', D.state === 'ready' ? D.name : (D.error || D.state)],
      ['Calibration', C.state === 'done' ? 'ok' : C.state === 'running' ? 'wait' : C.state === 'never' && !C.blocked ? 'ok' : 'bad',
        C.state === 'running' ? `measuring ${C.step}…` : C.blocked ? `car did not move: put the wheels down, check battery` : C.state === 'never' ? 'using saved values (Calibrate now to re-measure)' : C.state === 'done' ? 'measured this session' : (C.error || C.state)],
    ];
    $('#preList').innerHTML = rows.map(([k, st, v]) => `<li class="${st}"><b>${k}</b><i title="${String(v).replace(/"/g, '&quot;')}">${v}</i></li>`).join('');
    const ready = rows.slice(0, 5).every((r) => r[1] === 'ok');
    $('#tagPre').textContent = ready ? 'ready' : 'check';
    $('#tagPre').className = 'tag' + (ready ? ' live' : ' sim');
    $('#calInfo').textContent = `FOV ${cfg.hfov_deg}° · servo ${cfg.pan_sign > 0 ? '+' : '−'} · turn ${Math.round(cfg.rotate_deg_per_s)}°/s ${cfg.rotate_sign > 0 ? '+' : '−'} · center ${cfg.servo_center}°`;
    $('#btnCal').disabled = C.state === 'running';
  }

  $('#btnPatrol').onclick = async () => {
    const r = await post('/api/patrol', patrolActive ? { action: 'stop' } : { action: 'start', calibrate: false });
    if (r && r.ok === false) banner(r.error === 'detector not ready' ? 'Detector is still loading.' : r.error === 'emergency stop is active' ? 'Release the emergency stop first.' : r.error, 'bad', 5000);
    else if (r && r.calibrating) banner('Calibrating first (camera, then small turns). Patrol starts by itself.', 'info', 5000);
    buzz(20);
  };

  // 覆盖环：24 格，越亮表示这个方向看得越充分
  const BINS = 24, ring = $('#covBins');
  const polar = (a, r) => [60 + r * Math.sin(a * Math.PI / 180), 60 - r * Math.cos(a * Math.PI / 180)].map((v) => v.toFixed(2)).join(' ');
  const arc = (a0, a1, r0, r1) => `M${polar(a0, r1)} A${r1} ${r1} 0 0 1 ${polar(a1, r1)} L${polar(a1, r0)} A${r0} ${r0} 0 0 0 ${polar(a0, r0)} Z`;
  for (let i = 0; i < BINS; i++) {
    const el = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    el.setAttribute('d', arc(i * 15 + 0.8, (i + 1) * 15 - 0.8, 31, 55));
    el.setAttribute('fill', 'rgba(255,255,255,.08)');
    ring.appendChild(el);
  }
  function paintPatrol(P, det, C) {
    const calibrating = C && C.state === 'running' && C.then_patrol;
    patrolActive = ACTIVE.includes(P.phase) || calibrating;
    const order = ['SCAN', 'CONFIRM', 'ALIGN', 'APPROACH', 'ARRIVED'];
    const cur = P.phase === 'TURN' ? 'SCAN' : ['LOCKED', 'PROBE'].includes(P.phase) ? 'ALIGN' : P.phase, ci = order.indexOf(cur);
    $$('#phases span').forEach((el) => {
      const i = order.indexOf(el.dataset.p);
      el.classList.toggle('on', el.dataset.p === cur);
      el.classList.toggle('done', ci > i && ci >= 0);
    });
    const idle = P.phase === 'IDLE';
    $('#autoMsg').textContent = calibrating ? `Calibrating ${C.step} before the patrol…` : idle && C && C.blocked ? 'Not started: the car did not move during calibration. Put the wheels on the floor, check the battery, then Start again.' : idle ? 'Ready. The camera scans; once the target is confirmed the camera centers and the car turns ≤15° at a time to face it, then steps closer, re-checking every step.' : P.message;
    $('#aElapsed').textContent = idle ? '–' : P.elapsed + ' s';
    $('#aSector').textContent = idle ? '–' : `${P.sector + 1} · view ${Math.min(P.viewpoint + 1, P.viewpoints)}/${P.viewpoints}`;
    const covered = P.coverage.filter((x) => x < 0.2).length / P.coverage.length;
    $('#aResidual').textContent = idle ? '–' : Math.round(covered * 100) + '% of 360°';
    $('#aDet').textContent = det.state === 'ready' ? `${det.ms} ms` : det.state;
    $('#btnPatrol').textContent = patrolActive ? 'Stop patrol' : ['LOCKED', 'ARRIVED'].includes(P.phase) ? 'Patrol again' : 'Start patrol';
    $('#btnPatrol').classList.toggle('stop', patrolActive);
    [...ring.children].forEach((el, i) => {
      const seen = 1 - P.coverage[i];
      el.setAttribute('fill', idle ? 'rgba(255,255,255,.08)' : `rgba(61,220,151,${(0.1 + 0.75 * seen).toFixed(2)})`);
    });
    const hd = P.heading_est, view = hd + (P.servo - servoCenter);
    $('#carIcon').setAttribute('transform', `rotate(${hd} 60 60)`);
    $('#camWedge').setAttribute('d', `M60 60 L${polar(view - 27, 56)} A56 56 0 0 1 ${polar(view + 27, 56)} Z`);
    const t = $('#tgtDot');
    if (P.target_rel != null && ['ALIGN', 'LOCKED', 'APPROACH', 'ARRIVED'].includes(P.phase)) {
      const [x, y] = polar(hd + P.target_rel, 50).split(' ');
      t.setAttribute('cx', x); t.setAttribute('cy', y); t.removeAttribute('hidden');
    } else t.setAttribute('hidden', '');
  }

  // 板载声光：手动测试各个灯语，以及蜂鸣器开关
  $$('#lightBtns button').forEach((b) => (b.onclick = () => { post('/api/signal', { pattern: b.dataset.light }); buzz(10); }));
  $('#setSound').onchange = (e) => post('/api/sound', { on: e.target.checked, volume: +$('#setVolume').value });
  // 音量 1~10：拖动时只改数字，松手才发（避免一串指令挤 WiFi）；调音量顺便打开声音，再响一下「发现」试听
  $('#setVolume').oninput = (e) => ($('#volVal').textContent = e.target.value);
  $('#setVolume').onchange = (e) => {
    post('/api/sound', { on: true, volume: +e.target.value });
    post('/api/signal', { pattern: 'found' });
  };
  function paintLights(sig) {
    $$('#lightBtns button').forEach((b) => b.classList.toggle('on', b.dataset.light === sig.last));
    $('#tagLights').textContent = sig.last + (sig.muted ? ' · muted' : '');
    $('#aLights').textContent = sig.last + (sig.muted ? ' (muted)' : '');
    if (document.activeElement !== $('#setSound')) $('#setSound').checked = !sig.muted;
    if (sig.volume && document.activeElement !== $('#setVolume')) { $('#setVolume').value = sig.volume; $('#volVal').textContent = sig.volume; }
  }

  // 检测框叠加：按 object-fit: contain 换算到画面实际显示的区域
  const ov = $('#overlay'), og = ov.getContext('2d');
  let lastDets = [], lastDetAt = 0;
  function drawOverlay(dets, phase) {
    const now = performance.now();
    if (dets && dets.length) { lastDets = dets; lastDetAt = now; } else if (now - lastDetAt < 700) dets = lastDets;  // 单帧漏检时保留上一帧的框，避免闪烁
    const W = ov.clientWidth, H = ov.clientHeight, dpr = devicePixelRatio || 1;
    if (ov.width !== Math.round(W * dpr)) { ov.width = Math.round(W * dpr); ov.height = Math.round(H * dpr); }
    og.setTransform(dpr, 0, 0, dpr, 0, 0); og.clearRect(0, 0, W, H);
    const iw = img.naturalWidth || 320, ih = img.naturalHeight || 240, k = Math.min(W / iw, H / ih);
    const dw = iw * k, dh = ih * k, ox = (W - dw) / 2, oy = (H - dh) / 2;
    const color = ['LOCKED', 'ARRIVED'].includes(phase) ? '#3ddc97' : ['PROBE', 'ALIGN', 'APPROACH'].includes(phase) ? '#4cc9f0' : '#ffb020';
    for (const d of dets || []) {
      const x = ox + (d.cx - d.w / 2) * dw, y = oy + (d.cy - d.h / 2) * dh;
      og.lineWidth = 2; og.strokeStyle = color; og.strokeRect(x, y, d.w * dw, d.h * dh);
      const label = `person ${d.conf.toFixed(2)}`;
      og.font = '600 12px -apple-system, sans-serif';
      const tw = og.measureText(label).width + 8;
      og.fillStyle = color; og.fillRect(x, Math.max(0, y - 16), tw, 16);
      og.fillStyle = '#05140c'; og.fillText(label, x + 4, Math.max(12, y - 4));
    }
  }

  // ---------- 状态轮询 ----------
  const fmtT = (t) => new Date(t * 1000).toTimeString().slice(0, 8);
  const setChip = (id, cls, text) => { const c = $(id); c.className = 'chip ' + cls; return text; };
  let pollFails = 0;
  async function poll() {
    let s;
    try { s = await (await fetch('/api/status', { cache: 'no-store' })).json(); pollFails = 0; }
    catch { if (++pollFails >= 2) { $('#linkText').textContent = 'console lost'; setChip('#chipLink', 'bad'); } return; }

    // 小车链路
    const L = s.link;
    $('#linkText').textContent = setChip('#chipLink', L.ok === false ? 'bad' : L.ok ? 'ok' : '', L.ok === false ? 'offline' : L.ok ? (L.latency_ms != null ? L.latency_ms + ' ms' : 'ok') : 'idle');
    // 视频
    const S = s.stream;
    $('#streamText').textContent = setChip('#chipStream', S.connected ? 'ok' : 'bad', S.connected ? S.fps.toFixed(1) + ' fps' : 'lost');
    $('#novideo').classList.toggle('hide', S.connected);
    if (!S.connected) {
      $('#novideoWhy').textContent = s.mock ? 'Starting the simulator…'
        : `Can't reach the camera at ${s.camera_ip}. Join Yahboom_ESP32_WIFI and turn off the proxy's TUN mode.` + (S.error ? ' (' + S.error + ')' : '');
    }
    if (s.patrol_config && s.patrol_config.servo_center) servoCenter = s.patrol_config.servo_center;
    $('#chipMock').hidden = !s.mock;
    $('#camInfo').textContent = `Camera ${s.camera_ip} · ${s.mock ? 'simulator' : 'real car'} · uptime ${s.uptime}s`;
    $('#kLat').textContent = L.latency_ms != null ? L.latency_ms + ' ms' : '–';
    $('#kFps').textContent = S.connected ? S.fps.toFixed(1) + ' fps' : 'lost';
    $('#kAge').textContent = S.frame_age != null ? S.frame_age + ' s' : '–';

    if (s.net_warning && !estopped) banner(s.net_warning, 'bad', 4000);
    // 急停状态以服务端为准（多个页面同时打开时保持一致）
    if (s.control.estopped !== estopped) { estopped = s.control.estopped; paintEstop(); if (estopped) banner('Emergency stop is active.', 'bad', 0); else $('#banner').className = ''; }
    if (!drag && !servoTimer && Math.abs(s.control.servo_angle - angle) > 0 && !servoDirty) { angle = s.control.servo_angle; paintServo(); }

    // 录制
    const R = s.recording; recording = R.active;
    $('#recTag').hidden = !R.active;
    const mm = String(Math.floor(R.seconds / 60)).padStart(2, '0'), ss = String(Math.floor(R.seconds % 60)).padStart(2, '0');
    $('#recTime').textContent = `${mm}:${ss}`;
    $('#btnRec').textContent = R.active ? `Stop recording (${mm}:${ss})` : 'Start recording';
    $('#btnRec').classList.toggle('rec', R.active);
    $('#tagRec').textContent = R.active ? 'recording' : 'idle'; $('#tagRec').className = 'tag' + (R.active ? ' sim' : '');

    // 传感器
    const T = s.telemetry, simTag = T && T.simulated ? ['sim', 'tag sim'] : ['live', 'tag live'];
    const tag = (id, has) => { const el = $(id); el.textContent = has ? simTag[0] : 'no data'; el.className = has ? simTag[1] : 'tag'; };
    const us = T ? T.ultrasonic_cm : undefined;
    tag('#tagUs', !!T);
    if (!T) { $('#usVal').textContent = '–'; $('#usFill').style.width = '0'; }
    else if (us == null) { $('#usVal').textContent = 'no echo'; $('#usFill').style.width = '100%'; $('#usFill').style.background = 'var(--muted)'; }
    else {
      $('#usVal').textContent = us.toFixed(0) + ' cm'; $('#usFill').style.width = clamp(us / 150, 0, 1) * 100 + '%';
      $('#usFill').style.background = us < 15 ? 'var(--danger)' : us <= 30 ? 'var(--ok)' : 'var(--accent)';
    }
    tag('#tagLine', !!(T && T.line));
    [0, 1, 2].forEach((i) => ($('#ln' + i).style.height = T && T.line ? clamp(T.line[i] / 1023, 0, 1) * 100 + '%' : '0%'));
    tag('#tagBat', !!(T && T.battery_v != null));
    $('#batVal').textContent = T && T.battery_v != null ? T.battery_v.toFixed(2) + ' V' : '–';

    // 链路异常提示（只在真机且有指令发送失败时）
    if (!s.mock && L.ok === false && !estopped) banner('Cannot reach the car. Check the hotspot and that the proxy TUN mode is off.', 'bad', 2500);
    paintPatrol(s.patrol, s.detector, s.calibration);
    paintPreflight(s);
    if (s.signal) paintLights(s.signal);
    drawOverlay(s.detector.detections, s.patrol.phase);
    $('#logBox').textContent = s.log.length ? s.log.map((x) => `${fmtT(x.t)}  ${x.msg}`).reverse().join('\n') : 'No commands yet.';
  }
  setInterval(poll, 300); poll(); paintServo(); paintEstop();
})();
