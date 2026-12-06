// 「检索」「避障」两个面板：选阶段、填参数、看状态；开始 / 停止是底部的大按钮（#btnGo，键盘 Enter）。
// 状态用 app.js 每 300 ms 查到的那一份（car:status 事件），不自己再查；中文显示用 zh.js。
(() => {
  const $ = (s) => document.querySelector(s);
  const ui = window.carUI;
  const HINT = {
    1: '车不挪窝：摄像头扫 4 个角度、车身每次转 90°，看到 → 对准 → 靠近 → 停。人偶放在车周围 1~2 m。',
    2: '一个地方扫满一圈，没有就走下一段（边走边扫），扩展方形绕着起点。空地用。',
    3: '固件避障巡航一直走，摄像头一直扫一直认；认出就停下确认、对准、靠近；靠近时被挡住会横移绕开。有障碍物的场地用，四周用墙围住。',
  };
  const IDLE_MSG = { roam: '选好阶段，点下面的按钮（或按 Enter）开始。', avoid: '点下面的按钮（或按 Enter）开始。' };
  let stage = 1, mode = ui.mode(), R = null, estopped = false, noVideo = false;
  const stageButtons = document.querySelectorAll('#roamStages button');
  const num = (id, d) => { const v = +$(id).value; return Number.isFinite(v) && v > 0 ? v : d; };

  function paintStage() {
    stageButtons.forEach((x) => x.classList.toggle('on', +x.dataset.stage === stage));
    $('#roamHint').textContent = HINT[stage];
    document.querySelectorAll('.roam-opts label[data-for]').forEach((l) => (l.hidden = !l.dataset.for.includes(String(stage))));
    paintGo();
  }
  stageButtons.forEach((b) => (b.onclick = () => {
    if (R && R.running) return;  // 跑着的时候不换阶段
    stage = +b.dataset.stage;
    paintStage();
  }));

  // 底部大按钮：这个面板的任务在跑 → 停止；别的任务在跑 → 也是停止（一次只有一个任务）；否则开始
  function paintGo() {
    const go = $('#btnGo');
    const running = R && R.running;
    go.classList.toggle('stop', !!running);
    go.disabled = !running && (estopped || noVideo);
    if (running) go.textContent = (mode === 'avoid') === (R.stage === 0) ? '停止' : `停止${R.stage === 0 ? '避障巡航' : '检索'}`;
    else if (estopped) go.textContent = '先解除急停';
    else if (noVideo) go.textContent = '没有画面，不能开始';
    else go.textContent = mode === 'avoid' ? '开始避障巡航' : `开始阶段 ${stage}（${window.zhStage(stage)}）`;
  }
  $('#btnGo').onclick = async () => {
    if (mode === 'manual') return;
    ui.buzz(20);
    if (R && R.running) { ui.post('/api/roam', { action: 'stop' }); return; }
    const body = mode === 'avoid'
      ? { action: 'start', stage: 0, seconds: num('#avoidSeconds', 120) }
      : { action: 'start', stage, seconds: num('#roamSeconds', 300),
        ...(stage > 1 ? { leg_m: num('#roamLeg', 0.75), area_m: num('#roamArea', 3) } : {}) };
    $('#btnGo').disabled = true;  // 等这一轮真开始（下一次状态）再放开，免得连点开两次
    const r = await ui.post('/api/roam', body);
    if (r && r.ok === false) { ui.banner('没开始：' + window.zhError(r.error || 'already running'), 'bad', 4000); paintGo(); }
  };

  const lastLine = (events) => (events && events.length ? window.zh(events[events.length - 1]).trim() : '');
  const secs = (t) => (t ? Math.round(t) + ' s' : '');

  // 「现在」：在跑 → 步骤 + 用时 + 最新一句；跑完 → 结果 + 总用时 + 为什么停。
  // 颜色跟车灯一致：蓝 = 在跑 · 绿 = 到达 · 琥珀 = 没找到 / 时间到 / 出错（failed，灯也是琥珀色）· 灰 = 避障到点 / 被停 / 被接管
  function paintNow(prefix, mine) {
    let state = 'idle', phase = '待命', time = '', msg = IDLE_MSG[prefix];
    if (mine && R.running) {
      [state, phase] = R.active ? ['run', window.zhPhase(R.phase)] : ['busy', '停车收尾…'];
      [time, msg] = [secs(R.t), lastLine(R.events)];
    } else if (mine && R.error) {
      [state, phase, msg] = ['fail', '出错', R.error];
    } else if (mine) {
      state = R.result === 'ARRIVED' ? 'ok' : R.failed ? 'fail' : 'idle';
      phase = R.stage === 0 && !R.failed ? '巡航结束' : window.zhPhase(R.phase);
      [time, msg] = [secs(R.t), R.reason ? window.zh(R.reason) : lastLine(R.events)];
    }
    $(`#${prefix}Now`).dataset.state = state;
    $(`#${prefix}Now`).closest('.auto-panel').classList.toggle('running', !!(mine && R.running));  // 跑着时收起说明和参数
    $(`#${prefix}Phase`).textContent = phase;
    $(`#${prefix}Time`).textContent = time;
    $(`#${prefix}Msg`).textContent = msg;
    $(`#${prefix}Tag`).textContent = mine && R.running ? '进行中' : '空闲';
    $(`#${prefix}Tag`).className = 'tag' + (mine && R.running ? ' live' : '');
    $(`#${prefix}Log`).textContent = mine ? (R.error ? '出错：' + R.error + '\n' : '') + (R.events || []).map(window.zh).join('\n') : '';
  }

  function paintSearch(mine) {
    const running = mine && R.running;
    stageButtons.forEach((b) => (b.disabled = running && +b.dataset.stage !== stage));
    if (running && stage !== R.stage) { stage = R.stage; paintStage(); }
    paintNow('roam', mine);
    const L = R.last && R.last.stage > 0 ? R.last : null;
    $('#roamSeen').textContent = mine && R.found_s != null ? R.found_s + ' s' : '–';
    $('#roamSpot').textContent = mine && R.stations ? `${R.stations}${R.stage > 1 ? '（转了 ' + R.turns + ' 次）' : ''}` : '–';
    $('#roamRounds').textContent = R.rounds + (L && L.n ? `（总表第 ${L.n} 行）` : '');
  }

  function paintAvoid(mine) {
    paintNow('avoid', mine);
    $('#avoidCount').textContent = mine ? `${R.avoid_requests || 0} 次` : '–';
    $('#avoidRounds').textContent = R.rounds;
  }

  addEventListener('car:mode', (e) => { mode = e.detail; paintGo(); });
  addEventListener('car:status', (e) => {
    const s = e.detail;
    estopped = s.control.estopped;
    noVideo = !s.stream.connected;
    R = s.roam;
    if (R) {
      const ran = R.running || R.t > 0 || !!R.error;  // 这个控制台跑过（或正在跑）一轮
      paintSearch(ran && R.stage > 0);
      paintAvoid(ran && R.stage === 0);
    }
    paintGo();
  });
  paintStage();
})();
