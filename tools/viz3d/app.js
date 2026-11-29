// 回放控制：读 tools/export_replay.py 导出的 JSON，按持续累加的播放时钟插值小车位姿并渲染。
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import {
  CAR, DEG, buildArea, buildCar, buildLayout, buildPin, buildSensors, buildTarget, buildTrail,
  createWorld, disposeTree, toV3, yawOf,
} from "./scene.js";

const $ = (id) => document.getElementById(id);
const SPEEDS = [2, 5, 10, 20];
const CAMS = { top: "俯视", follow: "跟车", onboard: "车载摄像头" };
const KINDS = {
  found: ["看到人偶", "#d62828"], tape: ["压到胶带", "#111111"], avoid: ["超声波避障", "#1a9a5c"],
  bump: ["撞上（没听到）", "#e76f51"], stall: ["画面不动·兜底", "#d98a1c"], stuck: ["卡死", "#9b2226"],
  fence: ["推算围栏", "#2a7de1"], info: ["其他", "#6b7280"],
};
const AREA_STYLE = { A: "plain", B: "plain", C: "fence", D: "tape" };

const params = new URLSearchParams(location.search);
const S = {
  data: null, seed: null, scheme: params.get("scheme") || "D", cam: params.get("cam") || "top",
  speed: 5, t: 0, playing: false, run: null, track: null, evIdx: -2,
};

// ---------------- 场景 ----------------
const stage = $("stage");
const { renderer, scene } = createWorld(stage, 10);
const topCam = new THREE.PerspectiveCamera(45, 1, 0.05, 80);
const followCam = new THREE.PerspectiveCamera(55, 1, 0.02, 60);
const boardCam = new THREE.PerspectiveCamera(48, 1, 0.02, 30);
const pipCam = new THREE.OrthographicCamera(-2.2, 2.2, 2.2, -2.2, 0.1, 40);
pipCam.up.set(0, 0, -1); // 小地图上方 = 模拟器 +y
const controls = new OrbitControls(topCam, renderer.domElement);
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.48;
controls.minDistance = 0.5;
controls.maxDistance = 25;

const car = buildCar();
const body = car.getObjectByName("body");
car.add(boardCam);
boardCam.position.set(0, CAR.camH, -CAR.camFwd - 0.012);
scene.add(car);
let sensors = null, layoutGroup = null, target = null, runGroup = null, trail = null, pins = [];

// ---------------- 数据 ----------------
async function loadUrl(url) {
  try {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    setData(await r.json());
  } catch (e) {
    showMsg(`读不到回放数据 <code>${url}</code>（${e.message}）。<br><br>先在仓库根目录导出：<br>
      <code>../.venv/bin/python tools/export_replay.py</code><br><br>再起本地服务（仓库根目录）：<br>
      <code>python3 -m http.server 8001</code>，打开 <code>http://localhost:8001/tools/viz3d/</code>`);
  }
}

function setData(data) {
  showMsg(null);
  S.data = data;
  if (sensors) disposeTree(sensors);
  sensors = buildSensors(data);
  car.add(sensors);
  $("gen").textContent = `数据 ${data.generated}`;
  $("seed").innerHTML = data.layouts.map((l, i) => `<option value="${i}">#${l.seed}</option>`).join("");
  $("schemes").innerHTML = Object.entries(data.schemes)
    .map(([k, s]) => `<button data-k="${k}"><b>${k}</b><span>${s.label}</span></button>`).join("");
  if (!data.schemes[S.scheme]) S.scheme = Object.keys(data.schemes).at(-1);
  const want = Number(params.get("seed"));
  const idx = Math.max(0, data.layouts.findIndex((l) => l.seed === want));
  setLayout(params.has("seed") ? idx : 0);
}

function setLayout(i) {
  const n = S.data.layouts.length;
  S.layout = (i + n) % n;
  const L = S.data.layouts[S.layout];
  $("seed").value = String(S.layout);
  if (layoutGroup) disposeTree(layoutGroup);
  if (target) disposeTree(target);
  layoutGroup = buildLayout(L);
  target = buildTarget(L.target);
  scene.add(layoutGroup, target);
  layoutGroup.getObjectByName("desks").visible = $("tgDesks").checked;
  resetTopView();
  setScheme(S.scheme);
}

function setScheme(k) {
  S.scheme = k;
  const L = S.data.layouts[S.layout];
  const run = S.data.runs[L.seed][k];
  S.run = run;
  const f = run.track, n = f.length / 4;
  const tr = { t: new Float64Array(n), x: new Float64Array(n), y: new Float64Array(n), h: new Float64Array(n) };
  for (let i = 0; i < n; i++) {
    tr.t[i] = f[4 * i]; tr.x[i] = f[4 * i + 1]; tr.y[i] = f[4 * i + 2]; tr.h[i] = f[4 * i + 3];
  }
  S.track = tr;

  if (runGroup) disposeTree(runGroup);
  runGroup = new THREE.Group();
  runGroup.add(buildArea(L.start, S.data.area.size_m, AREA_STYLE[k] ?? "plain"));
  const ghostTrail = buildTrail(tr, "#1f5fbf", 0.18);
  ghostTrail.mesh.name = "ghost";
  ghostTrail.mesh.visible = $("tgGhost").checked;
  trail = buildTrail(tr, "#1f5fbf", 0.95);
  runGroup.add(ghostTrail.mesh, trail.mesh);
  pins = run.events.map(([t, kind]) => {
    const p = poseAt(t);
    const pin = buildPin(p.x, p.y, KINDS[kind]?.[1] ?? KINDS.info[1]);
    runGroup.add(pin);
    return { t, pin };
  });
  scene.add(runGroup);

  document.querySelectorAll("#schemes button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
  $("hudScheme").textContent = `布局 #${L.seed} · 方案 ${k}：${S.data.schemes[k].label}`;
  renderCompare();
  renderEvents();
  $("time").max = String(run.end_s);
  seek(0);
  syncUrl();
}

// ---------------- 回放 ----------------
// 第一个采样点之前用起点位姿；之后在相邻采样点间线性插值（航向走最短弧）
function poseAt(t) {
  const tr = S.track, n = tr.t.length;
  const L = S.data.layouts[S.layout];
  if (n === 0 || t <= tr.t[0]) {
    const [x, y, h] = n && t >= tr.t[0] ? [tr.x[0], tr.y[0], tr.h[0]] : L.start;
    return { x, y, h, i: 0 };
  }
  let lo = 0, hi = n - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (tr.t[mid] <= t) lo = mid; else hi = mid - 1; }
  if (lo === n - 1) return { x: tr.x[lo], y: tr.y[lo], h: tr.h[lo], i: lo };
  const a = (t - tr.t[lo]) / Math.max(1e-9, tr.t[lo + 1] - tr.t[lo]);
  const dh = ((((tr.h[lo + 1] - tr.h[lo]) % 360) + 540) % 360) - 180;
  return {
    x: tr.x[lo] + (tr.x[lo + 1] - tr.x[lo]) * a,
    y: tr.y[lo] + (tr.y[lo + 1] - tr.y[lo]) * a,
    h: tr.h[lo] + dh * a,
    i: lo,
  };
}

function seek(t) {
  S.t = Math.min(Math.max(0, t), S.run.end_s);
  applyTime();
}

function applyTime() {
  const p = poseAt(S.t);
  car.position.copy(toV3(p.x, p.y));
  car.rotation.y = yawOf(p.h);
  trail.upto(p.i);
  for (const { t, pin } of pins) pin.visible = $("tgPins").checked && t <= S.t;
  $("time").value = String(S.t);
  $("tt").textContent = `${S.t.toFixed(1)} / ${S.run.end_s.toFixed(1)} s`;
  updateState();
  updateEvents();
}

function updateState() {
  const r = S.run, el = $("hudState");
  let cls = "", txt = "巡航中";
  if (r.found_s != null && S.t >= r.found_s) { cls = "found"; txt = `找到人偶 · ${r.found_s.toFixed(1)} s`; }
  else if (r.stuck_s != null && S.t >= r.stuck_s) { cls = "stuck"; txt = `卡住不动 · ${r.stuck_s.toFixed(1)} s`; }
  else if (S.t >= r.end_s && r.found_s == null) { cls = "timeout"; txt = `超时 · ${r.end_s.toFixed(0)} s 没找到`; }
  el.className = `chip ${cls}`;
  el.textContent = txt;
}

function setPlaying(on) {
  if (on && S.t >= S.run.end_s) seek(0);
  S.playing = on;
  $("play").textContent = on ? "❚❚ 暂停" : "▶ 播放";
}

// ---------------- 侧栏 ----------------
function outcome(r) {
  if (r.found_s != null) return ['<span class="ok">✓ 找到</span>', r.found_s];
  if (r.stuck_s != null) return ['<span class="bad">✗ 卡住</span>', r.stuck_s];
  return ['<span class="bad">✗ 超时</span>', r.end_s];
}

function renderCompare() {
  const runs = S.data.runs[S.data.layouts[S.layout].seed];
  $("cmp").tBodies[0].innerHTML = Object.keys(S.data.schemes).map((k) => {
    const r = runs[k], [res, t] = outcome(r);
    return `<tr data-k="${k}" class="${k === S.scheme ? "cur" : ""}"><td><b>${k}</b></td><td>${res}</td>
      <td>${t.toFixed(0)} s</td><td>${r.collisions}</td><td>${k === "D" ? r.tape_hits : "—"}</td>
      <td>${r.max_outside_m > 0 ? r.max_outside_m.toFixed(2) + " m" : "0"}</td></tr>`;
  }).join("");
}

function renderEvents() {
  $("log").innerHTML = S.run.events.map(([t, kind, msg], i) => {
    const [label, color] = KINDS[kind] ?? KINDS.info;
    return `<div class="ev" data-i="${i}"><span class="t">${t.toFixed(1)}</span>
      <span class="k" style="color:${color}">${label}</span><span class="m">${msg}</span></div>`;
  }).join("") || '<div class="ev"><span></span><span></span><span class="m">（没有事件）</span></div>';
  $("log").scrollTop = 0;
  S.evIdx = -2;
}

// 只在当前事件变化时改 DOM；只滚事件栏自己（不用 scrollIntoView，免得整页跟着滚）
function updateEvents() {
  const ev = S.run.events;
  let idx = -1;
  while (idx + 1 < ev.length && ev[idx + 1][0] <= S.t) idx++;
  const hud = $("hudEvent");
  const last = ev[idx];
  if (last && S.t - last[0] < 2.5) {
    const [label, color] = KINDS[last[1]] ?? KINDS.info;
    hud.style.display = "";
    hud.style.color = color;
    hud.textContent = label;
  } else hud.style.display = "none";
  if (idx === S.evIdx) return;
  S.evIdx = idx;
  const log = $("log");
  log.querySelectorAll(".ev[data-i]").forEach((el) => {
    const i = Number(el.dataset.i);
    el.classList.toggle("past", i <= idx);
    el.classList.toggle("cur", i === idx);
  });
  const cur = log.querySelector(`.ev[data-i="${idx}"]`);
  if (cur) log.scrollTop = cur.offsetTop - log.clientHeight / 2 + cur.offsetHeight / 2;
  else log.scrollTop = 0;
}

// ---------------- 相机 ----------------
function resetTopView() {
  const [sx, sy] = S.data.layouts[S.layout].start;
  controls.target.copy(toV3(sx, sy));
  topCam.position.copy(toV3(sx, sy - 1.5, 8.5));
  controls.update();
}

function setCam(mode) {
  if (!CAMS[mode]) mode = "top";
  if (mode === "top" && S.cam === "top" && S.data) resetTopView(); // 再点一次「俯视」= 复位
  S.cam = mode;
  controls.enabled = mode === "top";
  document.querySelectorAll("#cams button").forEach((b) => b.classList.toggle("on", b.dataset.c === mode));
  $("pipLabel").style.display = mode === "top" ? "none" : "block";
  if (mode === "follow") placeFollow(1);
  syncUrl();
}

const _f = new THREE.Vector3(), _goal = new THREE.Vector3(), _look = new THREE.Vector3();
function placeFollow(alpha) {
  _f.set(-Math.sin(car.rotation.y), 0, -Math.cos(car.rotation.y)); // 车头方向
  // 贴近车尾、低于桌面（0.72 m），免得相机钻进柜子或被桌面挡住
  _goal.copy(car.position).addScaledVector(_f, -0.55).setY(0.4);
  followCam.position.lerp(_goal, alpha);
  _look.copy(car.position).addScaledVector(_f, 0.4).setY(0.06);
  followCam.lookAt(_look);
}

function resize() {
  const w = stage.clientWidth, h = stage.clientHeight;
  if (!w || !h) return;
  renderer.setSize(w, h, false);
  for (const c of [topCam, followCam, boardCam]) c.aspect = w / h;
  // 车载视角保持水平 61°（摄像头真实视野），竖直视野随窗口比例算
  boardCam.fov = 2 * Math.atan(Math.tan(((S.data?.camera.fov_deg ?? 61) / 2) * DEG) / (w / h)) / DEG;
  for (const c of [topCam, followCam, boardCam]) c.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(stage);

// ---------------- 主循环：播放时钟持续累加（不从采样点回算） ----------------
let last = performance.now();
function frame(now) {
  const dt = Math.min(0.1, (now - last) / 1000);
  last = now;
  if (S.run) {
    if (S.playing) {
      S.t += dt * S.speed;
      if (S.t >= S.run.end_s) { S.t = S.run.end_s; setPlaying(false); }
      applyTime();
    }
    const ring = target?.getObjectByName("ring");
    if (ring) {
      const found = S.run.found_s != null && S.t >= S.run.found_s;
      ring.scale.setScalar(found ? 1 + 0.35 * (0.5 + 0.5 * Math.sin(now / 160)) : 1);
    }
  }
  render(dt);
  requestAnimationFrame(frame);
}

function render(dt) {
  const w = stage.clientWidth, h = stage.clientHeight;
  const showSensors = $("tgSensors").checked;
  if (sensors) sensors.visible = showSensors && S.cam !== "onboard";
  for (const { pin } of pins) pin.getObjectByName("stem").visible = S.cam === "top";
  car.visible = S.cam !== "onboard";
  let cam = topCam;
  if (S.cam === "top") controls.update();
  else if (S.cam === "follow") { placeFollow(1 - Math.exp(-dt * 6)); cam = followCam; }
  else cam = boardCam;
  renderer.setScissorTest(false);
  renderer.setViewport(0, 0, w, h);
  renderer.render(scene, cam);

  if (S.cam !== "top" && S.run) { // 小地图：车周围 4.4 m，俯视正交
    const size = Math.round(Math.min(220, w * 0.3, h * 0.4));
    car.visible = true;
    if (sensors) sensors.visible = showSensors;
    pipCam.position.set(car.position.x, 20, car.position.z);
    pipCam.lookAt(car.position.x, 0, car.position.z);
    renderer.setScissorTest(true);
    renderer.setScissor(w - size - 12, 12, size, size);
    renderer.setViewport(w - size - 12, 12, size, size);
    renderer.render(scene, pipCam);
    renderer.setScissorTest(false);
    $("pipLabel").style.bottom = `${size + 14}px`;
  }
}

// ---------------- 真车模型（可选，docs/viewer/car.glb） ----------------
let glb = null, glbLoading = false;
function setGlb(on) {
  if (on && !glb && !glbLoading) {
    glbLoading = true;
    $("tgGlb").disabled = true;
    new GLTFLoader().load("../../docs/viewer/car.glb", (g) => {
      glb = new THREE.Group();
      const root = new THREE.Group();
      root.rotation.x = -Math.PI / 2; // STEP 是 Z 向上、车头 +Y → 转成 Y 向上、车头 -Z
      root.add(g.scene);
      g.scene.traverse((o) => { if (o.isMesh) o.castShadow = true; });
      glb.add(root);
      glb.updateMatrixWorld(true);
      const box = new THREE.Box3().setFromObject(glb), c = box.getCenter(new THREE.Vector3());
      root.position.set(-c.x, -box.min.y, -c.z);
      car.add(glb);
      $("tgGlb").disabled = false;
      setGlb($("tgGlb").checked);
    }, undefined, (e) => {
      console.error(e);
      $("tgGlb").checked = false;
      $("tgGlb").disabled = false;
      $("tgGlb").parentElement.title = "car.glb 读不到";
    });
    return;
  }
  if (glb) glb.visible = on;
  body.visible = !(on && glb);
}

// ---------------- 交互 ----------------
function showMsg(html) {
  $("msg").style.display = html ? "flex" : "none";
  if (html) $("msgText").innerHTML = html;
}

function syncUrl() {
  if (!S.data) return;
  const q = new URLSearchParams(location.search);
  q.set("seed", S.data.layouts[S.layout].seed);
  q.set("scheme", S.scheme);
  q.set("cam", S.cam);
  history.replaceState(null, "", `?${q}`);
}

$("speeds").insertAdjacentHTML("beforeend", SPEEDS.map((s) => `<button data-s="${s}">${s}×</button>`).join(""));
$("cams").insertAdjacentHTML("beforeend",
  Object.entries(CAMS).map(([k, v], i) => `<button data-c="${k}" title="${i + 1}">${v}</button>`).join(""));
function setSpeed(s) {
  S.speed = s;
  document.querySelectorAll("#speeds button").forEach((b) => b.classList.toggle("on", Number(b.dataset.s) === s));
}
setSpeed(S.speed);
setCam(S.cam);

$("speeds").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setSpeed(Number(b.dataset.s)); });
$("cams").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setCam(b.dataset.c); });
$("schemes").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setScheme(b.dataset.k); });
$("cmp").addEventListener("click", (e) => { const r = e.target.closest("tr[data-k]"); if (r) setScheme(r.dataset.k); });
$("log").addEventListener("click", (e) => {
  const el = e.target.closest(".ev[data-i]");
  if (el) seek(S.run.events[Number(el.dataset.i)][0]);
});
$("play").addEventListener("click", () => S.run && setPlaying(!S.playing));
$("time").addEventListener("input", (e) => S.run && seek(Number(e.target.value)));
$("seed").addEventListener("change", (e) => setLayout(Number(e.target.value)));
$("prevSeed").addEventListener("click", () => S.data && setLayout(S.layout - 1));
$("nextSeed").addEventListener("click", () => S.data && setLayout(S.layout + 1));
$("tgGhost").addEventListener("change", (e) => { const g = runGroup?.getObjectByName("ghost"); if (g) g.visible = e.target.checked; });
$("tgPins").addEventListener("change", () => S.run && applyTime());
$("tgDesks").addEventListener("change", (e) => { const d = layoutGroup?.getObjectByName("desks"); if (d) d.visible = e.target.checked; });
$("tgGlb").addEventListener("change", (e) => setGlb(e.target.checked));
$("file").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  if (f) setData(JSON.parse(await f.text()));
});
// 点完按钮就失焦，免得空格再触发一次按钮
addEventListener("click", (e) => e.target.closest("button")?.blur());
addEventListener("keydown", (e) => {
  if (!S.run || e.target.matches("input[type=file], select")) return;
  const k = e.key;
  if (k === " ") { e.preventDefault(); setPlaying(!S.playing); }
  else if (k === "ArrowLeft" || k === "ArrowRight") { e.preventDefault(); seek(S.t + (k === "ArrowLeft" ? -1 : 1)); }
  else if (CAMS[Object.keys(CAMS)[Number(k) - 1]]) setCam(Object.keys(CAMS)[Number(k) - 1]);
  else if (k === "[" || k === "]") setLayout(S.layout + (k === "[" ? -1 : 1));
});

loadUrl(params.get("data") || "./data/replay.json");
requestAnimationFrame(frame);
