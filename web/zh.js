// 网页显示用的中文：把后端的英文运行记录 / 状态翻成中文。后端、测试、文档里查的英文字样不变，
// 这里只是显示层；没收录的句子原样显示。新增巡检 / 找人偶的提示时，在这里补一条。
(() => {
  const D = '([+-]?\\d+(?:\\.\\d+)?)';  // 带符号的数
  const R = [
    // 找人偶（roam.py）
    [/recording (\S+)/, '开始录像 $1'],
    [/stage (\d): [a-z +]+$/, (_, s) => `阶段 ${s}：${window.zhStage(+s)}`],
    [/(cruise \(firmware avoids obstacles\)|drive straight) ~([\d.]+) m, camera sweeping/,
      (_, how, m) => `${how === 'drive straight' ? '直走' : '避障巡航'}（最多约 ${m} m），摄像头边走边扫`],
    [/stopped by the console \(e-stop \/ WiFi lost\)/, '控制台停下了（急停 / WiFi 断了）'],
    [/taken over \(manual \/ stop \/ e-stop\)/, '被接管（手动操作 / 停止 / 急停），自动任务结束'],
    [/stopped by the console: /, '控制台全停：'],
    [/console refused the cruise: /, '控制台不让开巡航：'],
    [/console refused the patrol: /, '控制台不让开巡检：'],
    [/camera lost for (\d+) s/, '画面断了 $1 秒：看不见就不走，停车结束'],
    [/all tasks stopped: /, '全部停止：'],
    [/Manual override/, '人工接管'],
    [/Stopped by user/, '用户按了停止'],
    [/Mode switch/, '切换模式'],
    [/Emergency stop/, '急停'],
    [/target seen while moving \((\d+) frames, conf ([\d.]+)\) -> stop and scan here/, '走的途中 $1 帧认出（置信度 $2）→ 停下在这里确认'],
    [/not confirmed here \((.*)\) -> cruise on/, '这里没确认住（$1）→ 接着巡航'],
    [/picture unchanged at 2 views -> asked the firmware to avoid/, '画面两个角度都没变 → 让固件马上避障'],
    [new RegExp(`turned ${D} deg \\((\\d+) ms\\) to the next spot`), '转 $1° ($2 ms) 去下一个地方'],
    [/done: (\S+)\s*(.*)$/, (_, r, why) => `结束：${window.zhResult(r)}${why ? '（' + why + '）' : ''}`],
    [/^patrol: /, '巡检：'],
    [/time up/, '时间到'],
    [/^stopped$/, '按了停止'],
    [/\b(SCAN|TURN|CONFIRM|PROBE|ALIGN|LOCKED|APPROACH|ARRIVED|NOT_FOUND|ABORTED): /,
      (_, p) => ({ SCAN: '扫描', TURN: '转身', CONFIRM: '确认', PROBE: '转向检查', ALIGN: '对准', LOCKED: '已对准',
        APPROACH: '靠近', ARRIVED: '到达', NOT_FOUND: '没找到', ABORTED: '中止' }[p] + '：')],
    // 到达 / 结束
    [/Arrived: stopped at the set distance/, '到达：在设定距离停住'],
    [/Arrived: target fills the frame/, '到达：目标占满画面'],
    [/Arrived: too close to see, crept the last steps/, '到达：太近看不清，最后几步盲走完'],
    [/Approach took too many steps/, '靠近步数太多，放弃'],
    [/Blocked by an obstacle, could not get around it/, '被障碍物挡住，绕不过去'],
    [/Blocked by emergency stop/, '急停中'],
    [/Blocked with the target still far \(box (\d+)%\): sidestepping (right|left) \((\d+)\/(\d+)\)/,
      (_, b, side, n, m) => `人偶还远（框 ${b}%）就被挡住：往${side === 'right' ? '右' : '左'}横移绕开（${n}/${m}）`],
    [/Obstacle in the way, sidestepping/, '前面有障碍物，横移绕开'],
    [/Camera-only scan done, no target in front/, '只转摄像头扫完，前面没有目标'],
    [/Could not center the target/, '没能对准目标'],
    [/No target after (\d+) revolutions/, '转了 $1 圈都没找到'],
    // 扫描
    [/Patrol started/, '巡检开始'],
    [/Scanning sector (\d+), view (\d+)\/(\d+)/, '扫描第 $1 个扇区，视点 $2/$3'],
    [/Scanned all directions (\d+)x, no target/, '所有方向扫了 $1 遍，没有目标'],
    [/Scanned all directions, no target/, '所有方向都扫过，没有目标'],
    [/No target in a full sweep, searching again/, '转完一圈没找到，接着找'],
    [/Turning (\d+) deg to the next sector/, '转 $1° 去下一个扇区'],
    [/No fresh frames at servo (\d+), skipped/, '舵机 $1° 没拿到新画面，跳过'],
    [/No fresh frames while (aligning|approaching)/, (_, w) => `${w === 'aligning' ? '对准' : '靠近'}时没有新画面`],
    // 确认
    [new RegExp(`Spotted something at ${D} deg while turning, confirming`), '转身途中在 $1° 看到东西，确认中'],
    [new RegExp(`Target spotted while turning, stopped \\(predicted ${D} deg\\)`), '转身途中发现目标，已刹车（预计 $1°）'],
    [new RegExp(`Candidate at ${D} deg, centering camera`), '候选在 $1°，摄像头转过去'],
    [new RegExp(`Candidate at ${D} deg, confirming (\\d+)/(\\d+)`), '候选在 $1°，确认 $2/$3'],
    [new RegExp(`Candidate at ${D} deg not confirmed`), '$1° 的候选没确认住'],
    [new RegExp(`Target confirmed at ${D} deg`), '确认找到，在 $1°'],
    [/Target found, checking turn direction/, '找到目标，检查转向'],
    [new RegExp(`Turn direction OK \\(target moved ${D} deg\\)`), '转向正确（目标移动 $1°）'],
    [new RegExp(`Turn direction was reversed \\(target moved ${D} deg\\), corrected`), '转向接反了（目标移动 $1°），已纠正'],
    // 对准
    [new RegExp(`Target at ${D} deg, already facing it`), '目标在 $1°，已经对着了'],
    [new RegExp(`Target at ${D} deg, camera pointed at it`), '目标在 $1°，摄像头已对着'],
    [new RegExp(`Out of view, expected at ${D} deg`), '目标在画面外，预计在 $1°'],
    [new RegExp(`Out of view, looking at ${D} deg`), '目标在画面外，摄像头转到 $1° 去看'],
    [new RegExp(`Target is at ${D} deg, not ${D} as expected`), '目标在 $1°，不是预计的 $2°'],
    [new RegExp(`Target at ${D} deg`), '目标在 $1°'],
    [new RegExp(`, turning ${D} \\(step (\\d+)\\)`), '，转 $1°（第 $2 步）'],
    [new RegExp(`Roughly facing the target \\(${D} deg\\)`), '大致对着目标（$1°）'],
    [new RegExp(`Facing the target \\(${D} deg\\), holding (\\d+)/(\\d+)`), '对着目标（$1°），保持 $2/$3'],
    [new RegExp(`Facing the target \\(${D} deg\\)`), '对准了（$1°），开始靠近'],
    [/Turn model (\d+) deg\/s \+ (\d+) deg coast ?/, '转速模型 $1°/s + 惯性 $2° '],
    [/\(x([\d.]+) vs calibration\)/, '（标定值的 $1 倍）'],
    [/Turn rate x([\d.]+) vs calibration/, '转速是标定值的 $1 倍'],
    // 靠近
    [/Approaching, step (\d+) \((\d+) ms\)/, '靠近，第 $1 步（$2 ms）'],
    [new RegExp(`Drifted ${D} deg, correcting before moving on`), '偏了 $1°，先修正再走'],
    [/Target fills (\d+)% of the frame/, '目标占画面 $1%'],
    [/Very close, creeping forward/, '很近了，小步往前蹭'],
    [/Almost there, (\d+) short step\(s\) to go/, '快到了，还剩 $1 小步'],
    [/Ignored a box at (\d+)% of the last size: up close the target cannot shrink/, '忽略一个只有上一框 $1% 的框：贴近时目标不会变小'],
    [/No movement after forward step \(diff ([\d.]+) < ([\d.]+)\)/, '前进后画面没变（差异 $1 < $2）'],
    [/Backed off (\d+) ms to make room for turning/, '后退 $1 ms，给转身留空间'],
    // 丢失
    [/Target lost while (aligning|approaching|checking turn direction)/,
      (_, w) => `${{ aligning: '对准', approaching: '靠近', 'checking turn direction': '检查转向' }[w]}时跟丢了`],
    [/Lost it (\d+)x here, moving on/, '这里跟丢 $1 次，换地方'],
    [/Lost it: looking where it was last seen, view (\d+)\/(\d+)/, '跟丢了：在最后看到的方向附近找，视点 $1/$2'],
    // 车
    [/Car did not seem to turn/, '车身好像没转'],
    [/Commands are not reaching the car \(WiFi lost\?\)/, '指令发不到小车（WiFi 断了？）'],
    [/Commands are not reaching the car/, '指令发不到小车'],
  ];
  window.zh = (msg) => R.reduce((s, [re, to]) => s.replace(re, to), String(msg ?? ''));
  const STAGE = { 0: '避障巡航', 1: '原地找', 2: '走着找', 3: '避障找' };
  window.zhStage = (n) => STAGE[n] || '?';
  const RESULT = { ARRIVED: '到达', LOCKED: '已对准', NOT_FOUND: '没找到', ABORTED: '中止', STOPPED: '已停止',
    INTERRUPTED: '被打断', stopped: '已停止' };
  window.zhResult = (r) => RESULT[r] || RESULT[String(r).toUpperCase()] || r;
  const PHASE = { IDLE: '空闲', SCAN: '原地扫一圈', TURN: '转身', CONFIRM: '确认', PROBE: '转向检查', ALIGN: '对准',
    LOCKED: '已对准', APPROACH: '靠近', MOVE: '去下一个地方', CRUISE: '避障巡航',
    ARRIVED: '到达', NOT_FOUND: '没找到', ABORTED: '中止', STOPPED: '已停止' };
  window.zhPhase = (p) => PHASE[p] || window.zhResult(p);
  // 后端拒绝时的原因
  const ERR = { 'detector not ready': '检测模型还在加载', 'emergency stop is active': '先解除急停',
    'search runner not available': '这个控制台没开找人偶功能',
    'another task is running': '已经有任务在跑：先按停止（或 Esc）', 'already running': '上一轮还在收尾，稍等再点',
    'no video': '摄像头没有画面：看不见就不走', 'taken over': '已被人工接管',
    'stop the patrol first': '先停掉正在跑的巡检' };
  window.zhError = (e) => ERR[e] || e;
})();
