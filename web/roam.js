// 「找人偶」面板：选阶段、填参数、开始 / 停止、看状态。只和 /api/roam、/api/status 说话，不依赖 app.js。
// 中文显示用 zh.js（window.zh / zhResult / zhError）。
(() => {
  const $ = (s) => document.querySelector(s);
  const post = (path, body) =>
    fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then((r) => r.json()).catch(() => null);
  const PHASE = { IDLE: '空闲', SCAN: '原地扫一圈', TURN: '转身', CONFIRM: '确认', ALIGN: '对准', APPROACH: '靠近',
    MOVE: '去下一个地方（摄像头边走边扫）', CRUISE: '避障巡航（摄像头边走边扫）',
    ARRIVED: '到达', NOT_FOUND: '没找到', ABORTED: '中止', STOPPED: '已停止' };
  const HINT = {
    1: '车不挪窝：摄像头扫 4 个角度、车身每次转 90°，看到 → 对准 → 靠近 → 停。人偶放在车周围 1~2 m。',
    2: '一个地方扫满一圈，没有就走下一段（边走边扫），扩展方形绕着起点。空地用。',
    3: '固件避障巡航一直走，摄像头一直扫一直认；认出就停下确认、对准、靠近；靠近时被挡住会横移绕开。有障碍物的场地用。',
  };
  let running = false, stage = 1;
  const stageButtons = document.querySelectorAll('#roamStages button');
  function paintStage() {
    stageButtons.forEach((x) => x.classList.toggle('on', +x.dataset.stage === stage));
    $('#roamHint').textContent = HINT[stage];
    if (!running) $('#btnRoam').textContent = `开始阶段 ${stage}（${window.zhStage(stage)}）`;
    document.querySelectorAll('.roam-opts label[data-for]').forEach((l) => (l.hidden = !l.dataset.for.includes(String(stage))));
  }
  stageButtons.forEach((b) => (b.onclick = () => {
    if (running) return;  // 跑着的时候不换阶段
    stage = +b.dataset.stage;
    paintStage();
  }));
  paintStage();

  const num = (id, d) => { const v = +$(id).value; return Number.isFinite(v) && v > 0 ? v : d; };
  $('#btnRoam').onclick = async () => {
    const body = running ? { action: 'stop' } : {
      action: 'start', stage, seconds: num('#roamSeconds', 300),
      ...(stage > 1 ? { leg_m: num('#roamLeg', 0.75), area_m: num('#roamArea', 3) } : {}),
      ...(stage === 3 ? { wall: Math.max(0, Math.round(+$('#roamWall').value || 0)) } : {}),
    };
    const r = await post('/api/roam', body);
    if (r && r.ok === false) $('#roamLog').textContent = '没开始：' + window.zhError(r.error || '已经在跑');
  };

  async function poll() {
    let s;
    try { s = (await (await fetch('/api/status', { cache: 'no-store' })).json()).roam; } catch { return; }
    if (!s) return;
    running = s.running;
    stageButtons.forEach((b) => (b.disabled = running && +b.dataset.stage !== stage));
    $('#btnRoam').textContent = running ? '停止' : `开始阶段 ${stage}（${window.zhStage(stage)}）`;
    $('#btnRoam').classList.toggle('danger', running);
    $('#roamTag').textContent = running ? '运行中' : s.last && s.last.result ? window.zhResult(s.last.result) : '空闲';
    $('#roamTag').className = 'tag' + (running ? ' live' : '');
    $('#roamPhase').textContent = PHASE[s.phase] || window.zhResult(s.phase);
    $('#roamTime').textContent = s.t ? s.t.toFixed(0) + ' s' : '–';
    $('#roamSeen').textContent = s.found_s != null ? s.found_s + ' s' : '–';
    $('#roamSpot').textContent = s.stations ? `${s.stations}${s.stage > 1 ? '（转了 ' + s.turns + ' 次）' : ''}` : '–';
    $('#roamRounds').textContent = s.rounds + (s.last && s.last.n ? `（实验总表第 ${s.last.n} 行）` : '');
    $('#roamLog').textContent = (s.error ? '出错：' + s.error + '\n' : '') + (s.events || []).map(window.zh).join('\n');
  }
  setInterval(poll, 500); poll();
})();
