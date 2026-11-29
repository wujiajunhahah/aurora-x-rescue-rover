// 3D 场景构件：房间、障碍物、小车、人偶、胶带框、传感器范围、轨迹。
// 坐标约定：模拟器 (x, y) 米、y 朝上 → three.js (x, 高度, -y)；heading 0 = +y、顺时针为正 → rotation.y = -h。
import * as THREE from "three";

export const DEG = Math.PI / 180;
export const toV3 = (x, y, up = 0) => new THREE.Vector3(x, up, -y);
export const yawOf = (hDeg) => -hDeg * DEG;

const mat = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.7, ...extra });
const shadow = (m) => { m.castShadow = m.receiveShadow = true; return m; };

// 一个透明材质，统一用于传感器范围、桌面等（不写深度，避免互相遮挡出错）
const ghost = (color, opacity) =>
  new THREE.MeshBasicMaterial({ color, transparent: true, opacity, depthWrite: false, side: THREE.DoubleSide });

// ---------------- 世界：渲染器、灯光、地毯 ----------------
export function createWorld(host, room) {
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.localClippingEnabled = true;
  host.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.background = new THREE.Color("#d9dee4");
  scene.add(new THREE.HemisphereLight(0xf4f7fb, 0x5b5f66, 1.5));
  const sun = new THREE.DirectionalLight(0xffffff, 1.8);
  sun.position.set(room / 2 + 3, 9, -room / 2 + 4);
  sun.target.position.set(room / 2, 0, -room / 2);
  sun.castShadow = true;
  sun.shadow.mapSize.set(4096, 4096);
  Object.assign(sun.shadow.camera, { left: -8, right: 8, top: 8, bottom: -8, near: 1, far: 25 });
  sun.shadow.bias = -0.0005;
  scene.add(sun, sun.target);

  const size = room + 2;
  const floor = new THREE.Mesh(
    new THREE.PlaneGeometry(size, size),
    new THREE.MeshStandardMaterial({ map: carpetTexture(size), roughness: 1 }),
  );
  floor.rotation.x = -Math.PI / 2;
  floor.position.set(room / 2, 0, -room / 2);
  floor.receiveShadow = true;
  scene.add(floor);
  return { renderer, scene };
}

// 地毯：50 cm 方块，带细噪点；一张贴图覆盖 2 m
function carpetTexture(floorSize) {
  const n = 512, c = document.createElement("canvas");
  c.width = c.height = n;
  const g = c.getContext("2d");
  g.fillStyle = "#6b7480";
  g.fillRect(0, 0, n, n);
  for (let i = 0; i < 26000; i++) {
    const l = 38 + Math.random() * 22;
    g.fillStyle = `hsl(212, 9%, ${l}%)`;
    g.fillRect(Math.random() * n, Math.random() * n, 1.5, 1.5);
  }
  g.strokeStyle = "rgba(40,45,52,.55)";
  g.lineWidth = 2;
  for (let i = 0; i <= n; i += n / 4) {
    g.beginPath(); g.moveTo(i, 0); g.lineTo(i, n); g.moveTo(0, i); g.lineTo(n, i); g.stroke();
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(floorSize / 2, floorSize / 2);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}

// ---------------- 布局：墙、桌腿、桌面、椅子、柜子、电线 ----------------
const H = { wall: 0.5, leg: 0.72, cabinet: 0.6 };

export function buildLayout(layout) {
  const g = new THREE.Group();
  const desks = new THREE.Group();
  desks.name = "desks";
  const M = {
    wall: mat("#cfd5dc"), leg: mat("#9aa1a9", { metalness: 0.6, roughness: 0.35 }),
    cabinet: mat("#eef0f2", { roughness: 0.5 }), cable: mat("#151515", { roughness: 0.5 }),
  };
  const edge = new THREE.LineBasicMaterial({ color: "#7d858e" });
  for (const o of layout.obs) {
    if (o[0] === "d") { g.add(chair(o[2], o[3], o[4])); continue; }
    const [, kind, x0, y0, x1, y1] = o;
    const w = x1 - x0, d = y1 - y0;
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    if (kind === "cable") {
      const along = w >= d, len = Math.max(w, d);
      const m = shadow(new THREE.Mesh(new THREE.CylinderGeometry(0.008, 0.008, len, 8), M.cable));
      m.rotation.set(along ? 0 : Math.PI / 2, 0, along ? Math.PI / 2 : 0);
      m.position.copy(toV3(cx, cy, 0.008));
      g.add(m);
      continue;
    }
    const h = H[kind] ?? 0.4;
    const geo = new THREE.BoxGeometry(w, h, d);
    const m = shadow(new THREE.Mesh(geo, M[kind] ?? M.wall));
    m.position.copy(toV3(cx, cy, h / 2));
    g.add(m);
    if (kind !== "leg") {
      const e = new THREE.LineSegments(new THREE.EdgesGeometry(geo), edge);
      e.position.copy(m.position);
      g.add(e);
    }
    if (kind === "cabinet") g.add(drawerLines(x0, y0, x1, y1));
  }
  const top = ghost("#c9b48f", 0.32);
  for (const [x0, y0, x1, y1] of layout.desks ?? []) {
    const m = new THREE.Mesh(new THREE.BoxGeometry(x1 - x0 - 0.01, 0.025, y1 - y0 + 0.1), top);
    m.position.copy(toV3((x0 + x1) / 2, (y0 + y1) / 2, H.leg + 0.012));
    desks.add(m);
  }
  g.add(desks);
  return g;
}

// 活动柜正面（朝 -y 的一面）三条抽屉缝
function drawerLines(x0, y0, x1, y1) {
  const pts = [];
  for (const z of [0.2, 0.38, 0.5]) pts.push(toV3(x0 + 0.02, y0 - 0.001, z), toV3(x1 - 0.02, y0 - 0.001, z));
  return new THREE.LineSegments(
    new THREE.BufferGeometry().setFromPoints(pts),
    new THREE.LineBasicMaterial({ color: "#8f969e" }),
  );
}

// 五星脚办公椅：五根脚 + 气杆 + 椅面 + 靠背；朝向按位置取伪随机
function chair(x, y, r) {
  const g = new THREE.Group();
  const dark = mat("#2d3138", { roughness: 0.6 }), seatM = mat("#e07b2a", { roughness: 0.8 });
  for (let k = 0; k < 5; k++) {
    const a = (k * 2 * Math.PI) / 5;
    const leg = shadow(new THREE.Mesh(new THREE.BoxGeometry(0.035, 0.03, r - 0.03), dark));
    leg.position.set(Math.sin(a) * (r - 0.03) / 2, 0.06, Math.cos(a) * (r - 0.03) / 2);
    leg.rotation.y = a;
    const wheel = shadow(new THREE.Mesh(new THREE.SphereGeometry(0.025, 10, 8), dark));
    wheel.position.set(Math.sin(a) * (r - 0.03), 0.025, Math.cos(a) * (r - 0.03));
    g.add(leg, wheel);
  }
  const post = shadow(new THREE.Mesh(new THREE.CylinderGeometry(0.025, 0.03, 0.36, 12), dark));
  post.position.y = 0.24;
  const seat = shadow(new THREE.Mesh(new THREE.CylinderGeometry(0.23, 0.23, 0.07, 28), seatM));
  seat.position.y = 0.45;
  const back = shadow(new THREE.Mesh(new THREE.BoxGeometry(0.4, 0.42, 0.05), seatM));
  back.position.set(0, 0.74, 0.22);
  back.rotation.x = -0.12;
  g.add(post, seat, back);
  g.position.copy(toV3(x, y));
  g.rotation.y = ((Math.sin(x * 12.9898 + y * 78.233) * 43758.5453) % 1) * Math.PI * 2;
  return g;
}

// ---------------- 人偶（目标）：红色，约 45 cm 高 ----------------
export function buildTarget([x, y, r]) {
  const g = new THREE.Group();
  const red = mat("#d62828", { roughness: 0.45 }), darkRed = mat("#8f1a1a", { roughness: 0.5 });
  const base = shadow(new THREE.Mesh(new THREE.CylinderGeometry(0.09, 0.1, 0.02, 32), darkRed));
  base.position.y = 0.01;
  const cap = (rad, len, px, py, rz = 0) => {
    const m = shadow(new THREE.Mesh(new THREE.CapsuleGeometry(rad, len, 6, 14), red));
    m.position.set(px, py, 0);
    m.rotation.z = rz;
    return m;
  };
  const head = shadow(new THREE.Mesh(new THREE.SphereGeometry(0.045, 24, 16), red));
  head.position.y = 0.41;
  g.add(base, cap(0.022, 0.15, -0.03, 0.11), cap(0.022, 0.15, 0.03, 0.11), cap(0.055, 0.1, 0, 0.27),
    cap(0.017, 0.14, -0.08, 0.27, 0.25), cap(0.017, 0.14, 0.08, 0.27, -0.25), head);
  // 地上的红圈 = 目标半径；找到后脉动
  const ring = new THREE.Mesh(new THREE.RingGeometry(r, r + 0.03, 48), ghost("#ff3b3b", 0.8));
  ring.rotation.x = -Math.PI / 2;
  ring.position.y = 0.004;
  ring.name = "ring";
  g.add(ring);
  g.position.copy(toV3(x, y));
  return g;
}

// ---------------- 3×3 m 范围：方案 D 是黑色胶带，其余是虚线（C 为推算围栏） ----------------
export function buildArea([sx, sy, sh], size, style) {
  const g = new THREE.Group();
  g.position.copy(toV3(sx, sy));
  g.rotation.y = yawOf(sh);
  const half = size / 2;
  if (style === "tape") {
    const m = new THREE.MeshStandardMaterial({ color: "#0c0c0c", roughness: 0.35 });
    const w = 0.05;
    for (const [x, z, sw, sd] of [
      [0, -half, size + w, w], [0, half, size + w, w], [-half, 0, w, size - w], [half, 0, w, size - w],
    ]) {
      const s = new THREE.Mesh(new THREE.PlaneGeometry(sw, sd), m);
      s.rotation.x = -Math.PI / 2;
      s.position.set(x, 0.003, z);
      s.receiveShadow = true;
      g.add(s);
    }
  } else {
    const pts = [[-half, -half], [half, -half], [half, half], [-half, half], [-half, -half]]
      .map(([x, z]) => new THREE.Vector3(x, 0.006, z));
    const line = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints(pts),
      new THREE.LineDashedMaterial({
        color: style === "fence" ? "#2a7de1" : "#e9eef3", dashSize: 0.12, gapSize: 0.08,
      }),
    );
    line.computeLineDistances();
    g.add(line);
  }
  // 起点标记：小三角指向起点车头
  const tri = new THREE.Mesh(new THREE.CircleGeometry(0.08, 3), ghost("#ffffff", 0.7));
  tri.rotation.set(-Math.PI / 2, 0, Math.PI / 2);
  tri.position.y = 0.005;
  g.add(tri);
  return g;
}

// ---------------- 小车：约 24 cm 宽、22 cm 长，车头朝局部 -Z ----------------
export const CAR = { camH: 0.105, camFwd: 0.105, sonarH: 0.06, sonarFwd: 0.115 };

export function buildCar() {
  const car = new THREE.Group();
  const body = new THREE.Group();
  body.name = "body";
  const black = mat("#24272c", { roughness: 0.5 }), yellow = mat("#f2b705", { roughness: 0.45 });
  const grey = mat("#6c737c", { roughness: 0.4, metalness: 0.4 }), blue = mat("#1f5fbf", { roughness: 0.4 });
  const add = (geo, m, x, y, z) => {
    const o = shadow(new THREE.Mesh(geo, m));
    o.position.set(x, y, z);
    body.add(o);
    return o;
  };
  add(new THREE.BoxGeometry(0.15, 0.03, 0.22), black, 0, 0.045, 0); // 底盘
  add(new THREE.BoxGeometry(0.16, 0.006, 0.2), yellow, 0, 0.075, 0.005); // 顶板
  add(new THREE.BoxGeometry(0.07, 0.022, 0.055), blue, 0, 0.09, 0.03); // 控制板
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) { // 麦轮
    const w = add(new THREE.CylinderGeometry(0.04, 0.04, 0.035, 20), grey, sx * 0.1, 0.04, sz * 0.075);
    w.rotation.z = Math.PI / 2;
    const hub = add(new THREE.CylinderGeometry(0.018, 0.018, 0.037, 12), yellow, sx * 0.1, 0.04, sz * 0.075);
    hub.rotation.z = Math.PI / 2;
  }
  for (const sx of [-0.022, 0.022]) { // 超声波两只「眼睛」
    const e = add(new THREE.CylinderGeometry(0.0085, 0.0085, 0.012, 16), grey, sx, CAR.sonarH, -CAR.sonarFwd);
    e.rotation.x = Math.PI / 2;
  }
  add(new THREE.BoxGeometry(0.06, 0.018, 0.006), blue, 0, CAR.sonarH, -CAR.sonarFwd + 0.008);
  add(new THREE.BoxGeometry(0.008, 0.03, 0.008), black, 0, 0.092, -CAR.camFwd + 0.01); // 摄像头支架
  add(new THREE.BoxGeometry(0.03, 0.026, 0.02), black, 0, CAR.camH, -CAR.camFwd + 0.006); // 摄像头
  const lens = add(new THREE.CylinderGeometry(0.006, 0.006, 0.006, 12), mat("#111", { metalness: 0.8, roughness: 0.2 }),
    0, CAR.camH, -CAR.camFwd - 0.006);
  lens.rotation.x = Math.PI / 2;
  car.add(body);
  return car;
}

// 传感器范围（挂在小车上）：超声波 ±15° 扇形（淡：2 m 量程，深：20 cm 避障距离），摄像头 61° 视锥
export function buildSensors(cfg) {
  const g = new THREE.Group();
  const fan = (r0, r1, half, color, opacity, y) => {
    const m = new THREE.Mesh(new THREE.RingGeometry(r0, r1, 32, 1, Math.PI / 2 - half, 2 * half), ghost(color, opacity));
    m.rotation.x = -Math.PI / 2;
    m.position.y = y;
    return m;
  };
  const sonarHalf = cfg.sonar.cone_deg * DEG, avoid = cfg.sonar.avoid_cm / 100;
  const sonar = new THREE.Group();
  sonar.add(fan(CAR.sonarFwd, cfg.robot_r_m + cfg.sonar.max_m, sonarHalf, "#2bb673", 0.13, 0.012));
  sonar.add(fan(CAR.sonarFwd, cfg.robot_r_m + avoid, sonarHalf, "#2bb673", 0.55, 0.014));
  sonar.name = "sonar";

  const camera = new THREE.Group();
  camera.name = "camera";
  const hf = (cfg.camera.fov_deg / 2) * DEG, range = cfg.camera.detect_m;
  camera.add(fan(CAR.camFwd, range, hf, "#8a5cf6", 0.16, 0.008));
  // 3D 视锥（4:3 画面）；地面以下裁掉
  const vf = Math.atan(Math.tan(hf) * 0.75);
  const apex = new THREE.Vector3(0, CAR.camH, -CAR.camFwd);
  const corner = (sx, sy) => apex.clone().add(new THREE.Vector3(sx * Math.tan(hf) * range, sy * Math.tan(vf) * range, -range));
  const c = [corner(-1, 1), corner(1, 1), corner(1, -1), corner(-1, -1)];
  const clip = [new THREE.Plane(new THREE.Vector3(0, 1, 0), 0)];
  const pts = [];
  for (let i = 0; i < 4; i++) pts.push(apex, c[i], c[i], c[(i + 1) % 4]);
  camera.add(new THREE.LineSegments(
    new THREE.BufferGeometry().setFromPoints(pts),
    new THREE.LineBasicMaterial({ color: "#8a5cf6", transparent: true, opacity: 0.7, clippingPlanes: clip }),
  ));
  const faces = new THREE.BufferGeometry().setFromPoints([
    apex, c[0], c[1], apex, c[1], c[2], apex, c[2], c[3], apex, c[3], c[0],
  ]);
  camera.add(new THREE.Mesh(faces, Object.assign(ghost("#8a5cf6", 0.07), { clippingPlanes: clip })));
  g.add(sonar, camera);
  return g;
}

// ---------------- 轨迹：贴地的带子（宽 3 cm），按播放进度 setDrawRange ----------------
export function buildTrail(track, color, opacity, width = 0.03) {
  const n = track.t.length;
  const pos = new Float32Array(n * 2 * 3);
  let px = 0, pz = 1; // 上一段的法向（原地转时保持不变）
  for (let i = 0; i < n; i++) {
    const j = Math.min(i + 1, n - 1), k = Math.max(i - 1, 0);
    const dx = track.x[j] - track.x[k], dy = track.y[j] - track.y[k];
    const len = Math.hypot(dx, dy);
    if (len > 1e-4) { px = dy / len; pz = dx / len; } // 前进 (dx, 0, -dy) 的右法向 = (dy, 0, dx)
    const x = track.x[i], z = -track.y[i];
    pos.set([x - px * width / 2, 0.01, z - pz * width / 2, x + px * width / 2, 0.01, z + pz * width / 2], i * 6);
  }
  const idx = [];
  for (let i = 0; i < n - 1; i++) {
    const a = 2 * i;
    idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  geo.setIndex(idx);
  const m = new THREE.Mesh(geo, ghost(color, opacity));
  m.renderOrder = 2;
  return { mesh: m, upto: (i) => geo.setDrawRange(0, Math.max(0, i) * 6) };
}

// 事件标记：贴地小圆点 + 细杆
export function buildPin(x, y, color) {
  const g = new THREE.Group();
  const m = new THREE.MeshBasicMaterial({ color });
  const stem = new THREE.Group(); // 杆和球：只在俯视时显示，跟车 / 车载视角里会挡住车前方
  stem.name = "stem";
  const stick = new THREE.Mesh(new THREE.CylinderGeometry(0.004, 0.004, 0.22, 6), m);
  stick.position.y = 0.11;
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.025, 12, 8), m);
  head.position.y = 0.23;
  stem.add(stick, head);
  const dot = new THREE.Mesh(new THREE.CircleGeometry(0.035, 16), ghost(color, 0.6));
  dot.rotation.x = -Math.PI / 2;
  dot.position.y = 0.012;
  g.add(stem, dot);
  g.position.copy(toV3(x, y));
  return g;
}

export function disposeTree(obj) {
  obj.traverse((o) => {
    o.geometry?.dispose();
    const ms = Array.isArray(o.material) ? o.material : o.material ? [o.material] : [];
    ms.forEach((m) => { m.map?.dispose(); m.dispose(); });
  });
  obj.removeFromParent();
}
