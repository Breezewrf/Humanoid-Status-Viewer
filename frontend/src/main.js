import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import URDFLoader from "urdf-loader";
import { decode, encode } from "@msgpack/msgpack";
import { TransformTree, yawFromQuaternion } from "./scene_math.js";

const $ = (selector) => document.querySelector(selector);
const el = {
  flaskDot: $("#flask-dot"), gatewayDot: $("#gateway-dot"), nav2Dot: $("#nav2-dot"), cameraHealthDot: $("#camera-health-dot"),
  scene: $("#scene"), sceneStatus: $("#scene-status"), sceneHint: $("#scene-hint"), goalTool: $("#goal-tool"), viewToggle: $("#view-toggle"), resetView: $("#reset-view"),
  navState: $("#nav-state"), staleBadge: $("#stale-badge"), navMessage: $("#nav-message"), goalX: $("#goal-x"), goalY: $("#goal-y"), goalYaw: $("#goal-yaw"), goalExpiry: $("#goal-expiry"), remainingDistance: $("#remaining-distance"), eta: $("#eta"), confirm: $("#confirm-goal"), clear: $("#clear-goal"), cancel: $("#cancel-goal"),
  cameraSelect: $("#camera-select"), refresh: $("#refresh-button"), format: $("#format-select"), resolution: $("#resolution-select"), customResolution: $("#custom-resolution"), width: $("#width-input"), height: $("#height-input"), fps: $("#fps-select"), fpsInput: $("#fps-input"), quality: $("#quality-input"), qualityOutput: $("#quality-output"), apply: $("#apply-button"), formError: $("#form-error"), stream: $("#stream-image"), empty: $("#empty-state"), cameraState: $("#camera-state"), actualMode: $("#actual-mode"), measuredFps: $("#measured-fps"), frameCount: $("#frame-count"), subscribers: $("#subscriber-count"),
};
const state = { cameras: [], cameraId: null, cameraSignature: "", cameraTimer: null, ws: null, reconnect: 500, lastStatus: 0, nav: null, pending: new Map(), goalMode: false, dragStart: null, topView: false };

function dot(node, status) { node.className = status; }
function option(value, label) { const node = document.createElement("option"); node.value = value; node.textContent = label; return node; }
async function api(path, options = {}) { const response = await fetch(path, { ...options, headers: { "Content-Type": "application/json", ...(options.headers || {}) } }); const data = await response.json().catch(() => ({})); if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`); return data; }

// ---- Three.js scene -------------------------------------------------------
const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
el.scene.prepend(renderer.domElement);
const scene = new THREE.Scene();
scene.up.set(0, 0, 1);
const camera = new THREE.PerspectiveCamera(48, 1, 0.02, 2000);
camera.up.set(0, 0, 1); camera.position.set(7, -8, 8);
const controls = new OrbitControls(camera, renderer.domElement);
controls.target.set(0, 0, 0); controls.enableDamping = true; controls.dampingFactor = .08;
scene.add(new THREE.HemisphereLight(0xe8f4ed, 0x19251e, 2.2));
const light = new THREE.DirectionalLight(0xffffff, 2.2); light.position.set(4, -3, 9); scene.add(light);
scene.add(new THREE.GridHelper(40, 80, 0x34443a, 0x1b2821).rotateX(Math.PI / 2));
const layers = {
  map: new THREE.Group(), globalCostmap: new THREE.Group(), localCostmap: new THREE.Group(),
  globalPath: new THREE.Group(), localPath: new THREE.Group(), robot: new THREE.Group(), pointcloud: new THREE.Group(), goals: new THREE.Group(),
};
Object.values(layers).forEach((layer) => scene.add(layer));
const grids = new Map();

function gridPixels(payload, kind) {
  const bytes = new Uint8Array(payload.data);
  const pixels = new Uint8Array(bytes.length * 4);
  for (let i = 0; i < bytes.length; i++) {
    const signed = bytes[i] > 127 ? bytes[i] - 256 : bytes[i];
    let color;
    if (kind === "map") color = signed < 0 ? [39, 47, 42, 0] : [225 - signed * 1.7, 232 - signed * 1.8, 227 - signed * 1.7, 235];
    else color = signed <= 0 ? [0, 0, 0, 0] : kind === "globalCostmap" ? [239, 166 - signed, 53, Math.min(185, 45 + signed)] : [231, 76, 70, Math.min(180, 45 + signed)];
    pixels.set(color.map((v) => Math.max(0, v)), i * 4);
  }
  return pixels;
}

function renderGrid(kind, payload, frameId = payload._frameId || "map") {
  payload._frameId = frameId;
  const layer = layers[kind];
  layer.clear();
  const texture = new THREE.DataTexture(gridPixels(payload, kind), payload.width, payload.height, THREE.RGBAFormat);
  texture.needsUpdate = true; texture.magFilter = THREE.NearestFilter; texture.minFilter = THREE.NearestFilter; texture.flipY = false;
  const geometry = new THREE.PlaneGeometry(payload.width * payload.resolution, payload.height * payload.resolution);
  geometry.translate(payload.width * payload.resolution / 2, payload.height * payload.resolution / 2, 0);
  const material = new THREE.MeshBasicMaterial({ map: texture, transparent: true, depthWrite: kind === "map", side: THREE.DoubleSide });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.position.set(payload.origin.position[0], payload.origin.position[1], payload.origin.position[2] + (kind === "map" ? -.015 : kind === "globalCostmap" ? .015 : .025));
  mesh.quaternion.fromArray(payload.origin.orientation);
  layer.add(mesh); layer.userData.frameId = frameId; grids.set(kind, payload);
  if (kind === "map") el.sceneStatus.textContent = `${payload.width} × ${payload.height} · ${(payload.resolution * 100).toFixed(1)} cm/格`;
}

function updateGrid(kind, update) {
  const grid = grids.get(kind); if (!grid) return;
  const source = new Uint8Array(update.data); const data = new Uint8Array(grid.data);
  for (let row = 0; row < update.height; row++) data.set(source.subarray(row * update.width, (row + 1) * update.width), (update.y + row) * grid.width + update.x);
  grid.data = data; renderGrid(kind, grid);
}

function renderPath(kind, points, frameId = "map") {
  const layer = layers[kind]; layer.clear(); if (points.length < 2) return;
  const geometry = new THREE.BufferGeometry().setFromPoints(points.map((p) => new THREE.Vector3(p[0], p[1], p[2] + .08)));
  layer.add(new THREE.Line(geometry, new THREE.LineBasicMaterial({ color: kind === "globalPath" ? 0x38d584 : 0x45b8ef, linewidth: 2 })));
  layer.userData.frameId = frameId;
}

function arrow(color) { const object = new THREE.ArrowHelper(new THREE.Vector3(1, 0, 0), new THREE.Vector3(), .9, color, .28, .16); object.position.z = .1; return object; }
let previewArrow = null, activeArrow = null;
function showGoal(which, pose) {
  const isPreview = which === "preview"; let object = isPreview ? previewArrow : activeArrow;
  if (!object) { object = arrow(isPreview ? 0xffad42 : 0x38d584); layers.goals.add(object); if (isPreview) previewArrow = object; else activeArrow = object; }
  const p = pose.position; const q = pose.orientation; object.position.set(p[0], p[1], p[2] || .1); object.setDirection(new THREE.Vector3(Math.cos(yawFromQuaternion(q)), Math.sin(yawFromQuaternion(q)), 0)); object.visible = true;
}
const tfTree = new TransformTree();
let robotModel = null;
function loadRobot(urdf) {
  if (!urdf) return;
  try {
    const loader = new URDFLoader();
    loader.packages = (pkg) => `${gatewayHttp()}/assets/${encodeURIComponent(pkg)}`;
    const model = loader.parse(urdf); model.rotation.x = 0; model.traverse((node) => { if (node.material) { node.material.transparent = true; node.material.opacity = .92; } });
    layers.robot.clear(); layers.robot.add(model); robotModel = model;
  } catch (error) { el.sceneStatus.textContent = `URDF 加载失败：${error.message}`; }
}
function updateRobotPose() { if (!robotModel) return; const matrix = tfTree.fromFixed("base_link"); if (matrix) { robotModel.matrixAutoUpdate = false; robotModel.matrix.copy(matrix); } }

function renderPointcloud(payload, frameId = "map") {
  const array = new Float32Array(payload.data.buffer, payload.data.byteOffset, payload.count * 3);
  const geometry = new THREE.BufferGeometry(); geometry.setAttribute("position", new THREE.BufferAttribute(array.slice(), 3));
  layers.pointcloud.clear(); layers.pointcloud.add(new THREE.Points(geometry, new THREE.PointsMaterial({ color: 0x72d9b0, size: .025 }))); layers.pointcloud.userData.frameId = frameId;
}

function updateLayerFrames() {
  for (const name of ["map", "globalCostmap", "localCostmap", "globalPath", "localPath", "pointcloud"]) {
    const layer = layers[name], frameId = layer.userData.frameId;
    if (!frameId) continue;
    const matrix = frameId.replace(/^\//, "") === "map" ? new THREE.Matrix4() : tfTree.fromFixed(frameId);
    if (matrix) { layer.matrixAutoUpdate = false; layer.matrix.copy(matrix); }
  }
}

function resize() { const w = el.scene.clientWidth, h = el.scene.clientHeight; renderer.setSize(w, h, false); camera.aspect = w / Math.max(h, 1); camera.updateProjectionMatrix(); }
new ResizeObserver(resize).observe(el.scene); resize();
function animate() { requestAnimationFrame(animate); controls.update(); updateRobotPose(); updateLayerFrames(); renderer.render(scene, camera); } animate();
function resetView() { camera.position.set(7, -8, 8); controls.target.set(0, 0, 0); controls.update(); }
el.resetView.onclick = resetView;
el.viewToggle.onclick = () => { state.topView = !state.topView; if (state.topView) camera.position.set(0, 0, 16); else camera.position.set(7, -8, 8); controls.target.set(0, 0, 0); controls.update(); el.viewToggle.textContent = state.topView ? "透视" : "俯视"; };
document.querySelectorAll("[data-layer]").forEach((input) => input.addEventListener("change", () => { layers[input.dataset.layer].visible = input.checked; }));

// Goal gesture: the scene and camera controls are mutually exclusive.
const raycaster = new THREE.Raycaster(), pointer = new THREE.Vector2(), ground = new THREE.Plane(new THREE.Vector3(0, 0, 1), 0);
function groundPoint(event) { const rect = renderer.domElement.getBoundingClientRect(); pointer.set((event.clientX - rect.left) / rect.width * 2 - 1, -(event.clientY - rect.top) / rect.height * 2 + 1); raycaster.setFromCamera(pointer, camera); return raycaster.ray.intersectPlane(ground, new THREE.Vector3()); }
el.goalTool.onclick = () => { state.goalMode = !state.goalMode; controls.enabled = !state.goalMode; el.goalTool.classList.toggle("active", state.goalMode); el.sceneHint.textContent = state.goalMode ? "在地图上按下并拖动，松开确定方向" : "拖动旋转 · 右键平移 · 滚轮缩放"; };
renderer.domElement.addEventListener("pointerdown", (event) => { if (!state.goalMode || event.button !== 0) return; state.dragStart = groundPoint(event); renderer.domElement.setPointerCapture(event.pointerId); });
renderer.domElement.addEventListener("pointermove", (event) => { if (!state.dragStart) return; const end = groundPoint(event); const yaw = Math.atan2(end.y - state.dragStart.y, end.x - state.dragStart.x); showGoal("preview", { position: [state.dragStart.x, state.dragStart.y, .1], orientation: [0, 0, Math.sin(yaw / 2), Math.cos(yaw / 2)] }); });
renderer.domElement.addEventListener("pointerup", (event) => { if (!state.dragStart) return; const end = groundPoint(event); const start = state.dragStart; state.dragStart = null; let yaw = Math.atan2(end.y - start.y, end.x - start.x); if (start.distanceTo(end) < .05) yaw = 0; sendCommand("goal_preview", { frame_id: "map", x: start.x, y: start.y, yaw }); });

// ---- Gateway -------------------------------------------------------------
function gatewayHttp() { return `${location.protocol}//${location.hostname}:8765`; }
function gatewayWs() { return `${location.protocol === "https:" ? "wss" : "ws"}://${location.hostname}:8765/ws`; }
function connectGateway() {
  const ws = new WebSocket(gatewayWs(), "humanoid.msgpack.v1"); ws.binaryType = "arraybuffer"; state.ws = ws;
  ws.onopen = () => { state.reconnect = 500; dot(el.gatewayDot, "online"); };
  ws.onmessage = (event) => { try { handleEnvelope(decode(new Uint8Array(event.data))); } catch (error) { el.navMessage.textContent = `数据解析失败：${error.message}`; } };
  ws.onclose = () => { dot(el.gatewayDot, "offline"); state.pending.clear(); updateNavControls(); setTimeout(connectGateway, state.reconnect); state.reconnect = Math.min(10000, state.reconnect * 1.7); };
  ws.onerror = () => ws.close();
}
function handleEnvelope(message) {
  const p = message.payload;
  if (message.v !== 1) return;
  if (message.type === "tf" || message.type === "tf_static") tfTree.update(p.transforms);
  else if (["map", "global_costmap", "local_costmap"].includes(message.type)) renderGrid({ map: "map", global_costmap: "globalCostmap", local_costmap: "localCostmap" }[message.type], p, message.frame_id);
  else if (message.type.endsWith("_costmap_update")) updateGrid(message.type.startsWith("global") ? "globalCostmap" : "localCostmap", p);
  else if (message.type === "global_path" || message.type === "local_path") renderPath(message.type === "global_path" ? "globalPath" : "localPath", p.points, message.frame_id);
  else if (message.type === "joint_states" && robotModel) p.name.forEach((name, index) => robotModel.setJointValue(name, p.position[index]));
  else if (message.type === "robot_description") loadRobot(p.urdf);
  else if (message.type === "pointcloud") renderPointcloud(p, message.frame_id);
  else if (message.type === "system_status") { dot(el.nav2Dot, p.nav2_available ? "online" : "offline"); dot(el.cameraHealthDot, p.camera_online ? "online" : "warn"); }
  else if (message.type === "navigation_status") { state.nav = p; state.lastStatus = performance.now(); renderNavigation(); }
  else if (message.type === "command_ack") { const pending = state.pending.get(p.request_id); if (pending) state.pending.delete(p.request_id); if (!p.success) { el.navMessage.textContent = p.message; el.navMessage.classList.add("error"); } updateNavControls(); }
}
function sendCommand(command, payload = {}) {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
  const requestId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  state.pending.set(requestId, command); state.ws.send(encode({ v: 1, type: "command", request_id: requestId, command, payload })); updateNavControls();
  setTimeout(() => { if (state.pending.delete(requestId)) { el.navMessage.textContent = "命令响应超时，请检查 Gateway 状态。"; el.navMessage.classList.add("error"); updateNavControls(); } }, 4000);
}
function finite(value) { return Number.isFinite(value) ? value : null; }
function renderNavigation() {
  const nav = state.nav; if (!nav) return;
  el.navState.textContent = nav.state_text || "未知"; el.navMessage.textContent = nav.error || (nav.goal_active ? "机器人正在执行导航任务。" : nav.preview_valid ? "候选目标已通过机器人端校验，请确认后执行。" : "可在地图中设置候选目标。"); el.navMessage.classList.toggle("error", Boolean(nav.error));
  if (nav.preview_valid) { const p = nav.preview.position, yaw = yawFromQuaternion(nav.preview.orientation); el.goalX.textContent = p[0].toFixed(2); el.goalY.textContent = p[1].toFixed(2); el.goalYaw.textContent = `${THREE.MathUtils.radToDeg(yaw).toFixed(1)}°`; el.goalExpiry.textContent = `${Math.max(0, nav.preview_seconds_remaining).toFixed(1)} s`; showGoal("preview", nav.preview); } else { [el.goalX, el.goalY, el.goalYaw, el.goalExpiry].forEach((node) => node.textContent = "--"); if (previewArrow) previewArrow.visible = false; }
  if (nav.goal_active && nav.goal) showGoal("active", nav.goal); else if (activeArrow) activeArrow.visible = false;
  el.remainingDistance.textContent = finite(nav.remaining_distance) === null ? "--" : `${nav.remaining_distance.toFixed(2)} m`; el.eta.textContent = finite(nav.estimated_time_remaining) === null ? "--" : `${nav.estimated_time_remaining.toFixed(1)} s`; updateNavControls();
}
function updateNavControls() {
  const online = state.ws?.readyState === WebSocket.OPEN, fresh = state.lastStatus && performance.now() - state.lastStatus <= 3000, nav = state.nav || {}, busy = state.pending.size > 0;
  el.staleBadge.textContent = !online ? "离线" : !fresh ? "数据过期" : "实时"; el.staleBadge.className = `badge ${online && fresh ? "" : "warn"}`;
  el.goalTool.disabled = !online || !fresh || busy || nav.goal_active;
  if (el.goalTool.disabled && state.goalMode) { state.goalMode = false; state.dragStart = null; controls.enabled = true; el.goalTool.classList.remove("active"); el.sceneHint.textContent = "拖动旋转 · 右键平移 · 滚轮缩放"; }
  el.confirm.disabled = !online || !fresh || busy || !nav.preview_valid || nav.goal_active; el.clear.disabled = !online || !fresh || busy || !nav.preview_valid; el.cancel.disabled = !online || !fresh || busy || !nav.goal_active;
}
el.confirm.onclick = () => sendCommand("confirm"); el.clear.onclick = () => sendCommand("clear_preview"); el.cancel.onclick = () => sendCommand("cancel"); setInterval(() => { updateNavControls(); if (state.nav?.preview_valid) { state.nav.preview_seconds_remaining = Math.max(0, state.nav.preview_seconds_remaining - .25); el.goalExpiry.textContent = `${state.nav.preview_seconds_remaining.toFixed(1)} s`; } }, 250); connectGateway();

// ---- Existing Flask camera API ------------------------------------------
function currentCamera() { return state.cameras.find((camera) => camera.id === state.cameraId); }
function controlsEnabled(enabled) { [el.format, el.resolution, el.fps, el.quality, el.apply].forEach((node) => node.disabled = !enabled); }
function cameraModes() { return currentCamera()?.modes.filter((mode) => mode.pixel_format === el.format.value) || []; }
function selectedDimensions() { return el.resolution.value === "custom" ? [Number(el.width.value), Number(el.height.value)] : el.resolution.value.split("x").map(Number); }
function populateRates(value) { const [width, height] = selectedDimensions(); const rates = [...new Set(cameraModes().find((m) => m.width === width && m.height === height)?.fps || [])]; el.fps.replaceChildren(...rates.map((v) => option(String(v), `${v} FPS`)), option("custom", "自定义")); const exact = rates.find((v) => Math.abs(v - value) < .01); el.fps.value = exact === undefined ? "custom" : String(exact); el.fpsInput.value = value; el.fpsInput.classList.toggle("hidden", el.fps.value !== "custom"); }
function populateResolutions(width, height, fps) { const seen = new Set(), modes = cameraModes().filter((m) => { const key = `${m.width}x${m.height}`; if (seen.has(key)) return false; seen.add(key); return true; }); el.resolution.replaceChildren(...modes.map((m) => option(`${m.width}x${m.height}`, `${m.width} × ${m.height}`)), option("custom", "自定义")); el.resolution.value = seen.has(`${width}x${height}`) ? `${width}x${height}` : "custom"; el.customResolution.classList.toggle("hidden", el.resolution.value !== "custom"); el.width.value = width; el.height.value = height; populateRates(fps); }
function populateCamera(camera) { const config = camera.status.requested_config, formats = [...new Set(camera.modes.map((m) => m.pixel_format))]; if (!formats.includes(config.pixel_format)) formats.push(config.pixel_format); el.format.replaceChildren(...formats.map((v) => option(v, v))); el.format.value = config.pixel_format; el.quality.value = config.jpeg_quality; el.qualityOutput.value = config.jpeg_quality; populateResolutions(config.width, config.height, config.fps); }
function updateCamera(status = {}) { const name = status.state || "idle"; el.cameraState.textContent = status.last_error || name; el.measuredFps.textContent = status.measured_fps ? status.measured_fps.toFixed(1) : "--"; el.frameCount.textContent = Number(status.frame_sequence || 0).toLocaleString(); el.subscribers.textContent = status.subscribers ?? 0; const a = status.actual_config; el.actualMode.textContent = a ? `${a.width}×${a.height} @ ${a.fps || "?"}` : "--"; dot(el.cameraHealthDot, name === "streaming" ? "online" : name === "error" ? "offline" : "warn"); }
function selectCamera(camera) { state.cameraId = camera?.id || null; clearTimeout(state.cameraTimer); el.stream.removeAttribute("src"); el.stream.style.display = "none"; el.empty.classList.remove("hidden"); if (!camera) { controlsEnabled(false); updateCamera(); return; } localStorage.setItem("camera-id", camera.id); populateCamera(camera); controlsEnabled(true); updateCamera(camera.status); el.stream.src = `/stream/${encodeURIComponent(camera.id)}.mjpg?t=${Date.now()}`; pollCamera(); }
function renderCameras(preferred) { el.cameraSelect.replaceChildren(); if (!state.cameras.length) { el.cameraSelect.append(option("", "未检测到相机")); el.cameraSelect.disabled = true; selectCamera(null); return; } state.cameras.forEach((camera) => el.cameraSelect.append(option(camera.id, `${camera.name} (${camera.node})`))); el.cameraSelect.disabled = false; const selected = state.cameras.find((c) => c.id === preferred) || state.cameras.find((c) => c.id === localStorage.getItem("camera-id")) || state.cameras[0]; el.cameraSelect.value = selected.id; selectCamera(selected); }
async function pollCamera() { if (!state.cameraId) return; try { const status = await api(`/api/cameras/${encodeURIComponent(state.cameraId)}/status`); dot(el.flaskDot, "online"); updateCamera(status); } catch { dot(el.flaskDot, "offline"); } finally { if (state.cameraId) state.cameraTimer = setTimeout(pollCamera, 1000); } }
async function loadCameras(force = false) { el.refresh.disabled = true; try { const data = await api(force ? "/api/cameras/refresh" : "/api/cameras", { method: force ? "POST" : "GET" }); dot(el.flaskDot, "online"); const signature = JSON.stringify(data.cameras.map((c) => [c.id, c.modes])); const selected = state.cameraId; state.cameras = data.cameras; if (signature !== state.cameraSignature) { state.cameraSignature = signature; renderCameras(selected); } } catch { dot(el.flaskDot, "offline"); } finally { el.refresh.disabled = false; } }
el.cameraSelect.onchange = () => { state.cameraId = el.cameraSelect.value; selectCamera(currentCamera()); }; el.refresh.onclick = () => loadCameras(true); el.format.onchange = () => { const m = cameraModes()[0]; populateResolutions(m?.width || 640, m?.height || 480, m?.fps[0] || 30); }; el.resolution.onchange = () => { const custom = el.resolution.value === "custom"; el.customResolution.classList.toggle("hidden", !custom); populateRates(Number(el.fpsInput.value) || 30); }; el.fps.onchange = () => { el.fpsInput.classList.toggle("hidden", el.fps.value !== "custom"); if (el.fps.value !== "custom") el.fpsInput.value = el.fps.value; }; el.quality.oninput = () => { el.qualityOutput.value = el.quality.value; }; el.stream.onload = () => { el.stream.style.display = "block"; el.empty.classList.add("hidden"); }; el.stream.onerror = () => { el.stream.style.display = "none"; el.empty.classList.remove("hidden"); };
el.apply.onclick = async () => { const [width, height] = selectedDimensions(); const fps = Number(el.fps.value === "custom" ? el.fpsInput.value : el.fps.value); el.apply.disabled = true; try { updateCamera(await api(`/api/cameras/${encodeURIComponent(state.cameraId)}/config`, { method: "PUT", body: JSON.stringify({ pixel_format: el.format.value, width, height, fps, jpeg_quality: Number(el.quality.value) }) })); el.formError.classList.add("hidden"); } catch (error) { el.formError.textContent = error.message; el.formError.classList.remove("hidden"); } finally { el.apply.disabled = false; } };
loadCameras(); setInterval(loadCameras, 5000);
