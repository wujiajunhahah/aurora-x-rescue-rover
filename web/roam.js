// 「找人偶」面板：选阶段、开始 / 停止、看状态。只和 /api/roam、/api/status 说话，不依赖 app.js。
(() => {
  const $ = (s) => document.querySelector(s);
  const post = (path, body) =>
    fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then((r) => r.json()).catch(() => null);
  const PHASE = { IDLE: 'idle', SCAN: 'scanning all around', TURN: 'turning', CONFIRM: 'confirming', ALIGN: 'aligning',
    APPROACH: 'approaching', MOVE: 'driving to the next spot (camera sweeping)', CRUISE: 'cruising, avoiding obstacles (camera sweeping)',
    ARRIVED: 'arrived', NOT_FOUND: 'not found', ABORTED: 'aborted', STOPPED: 'stopped' };
  let running = false, stage = 1;
  document.querySelectorAll('#roamStages button').forEach((b) => (b.onclick = () => {
    if (running) return;  // 跑着的时候不换阶段
    stage = +b.dataset.stage;
    document.querySelectorAll('#roamStages button').forEach((x) => x.classList.toggle('on', x === b));
  }));

  $('#btnRoam').onclick = async () => {
    const r = await post('/api/roam', running ? { action: 'stop' } : { action: 'start', stage, leg_m: +$('#roamLeg').value || 0.75 });
    if (r && r.ok === false) $('#roamLog').textContent = 'Not started: ' + r.error;
  };

  async function poll() {
    let s;
    try { s = (await (await fetch('/api/status', { cache: 'no-store' })).json()).roam; } catch { return; }
    if (!s) return;
    running = s.running;
    $('#btnRoam').textContent = running ? 'Stop' : `Start stage ${stage}`;
    $('#btnRoam').classList.toggle('danger', running);
    $('#roamTag').textContent = running ? 'running' : s.last && s.last.result ? s.last.result.toLowerCase() : 'idle';
    $('#roamTag').className = 'tag' + (running ? ' live' : '');
    $('#roamPhase').textContent = PHASE[s.phase] || s.phase;
    $('#roamTime').textContent = s.t ? s.t.toFixed(0) + ' s' : '–';
    $('#roamSeen').textContent = s.found_s != null ? s.found_s + ' s' : '–';
    $('#roamSpot').textContent = s.stations ? `${s.stations}${s.stage > 1 ? ' (turns ' + s.turns + ')' : ''}` : '–';
    $('#roamRounds').textContent = s.rounds + (s.last && s.last.n ? ` (log #${s.last.n})` : '');
    $('#roamLog').textContent = (s.error ? 'Error: ' + s.error + '\n' : '') + (s.events || []).join('\n');
  }
  setInterval(poll, 500); poll();
})();
