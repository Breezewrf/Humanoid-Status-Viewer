const elements = {
  serverDot: document.querySelector("#server-dot"),
  serverState: document.querySelector("#server-state"),
  cameraSelect: document.querySelector("#camera-select"),
  refreshButton: document.querySelector("#refresh-button"),
  deviceMeta: document.querySelector("#device-meta"),
  formatSelect: document.querySelector("#format-select"),
  resolutionSelect: document.querySelector("#resolution-select"),
  customResolution: document.querySelector("#custom-resolution"),
  widthInput: document.querySelector("#width-input"),
  heightInput: document.querySelector("#height-input"),
  fpsSelect: document.querySelector("#fps-select"),
  fpsInput: document.querySelector("#fps-input"),
  qualityInput: document.querySelector("#quality-input"),
  qualityOutput: document.querySelector("#quality-output"),
  applyButton: document.querySelector("#apply-button"),
  formError: document.querySelector("#form-error"),
  streamImage: document.querySelector("#stream-image"),
  emptyState: document.querySelector("#empty-state"),
  cameraDot: document.querySelector("#camera-dot"),
  cameraState: document.querySelector("#camera-state"),
  actualMode: document.querySelector("#actual-mode"),
  measuredFps: document.querySelector("#measured-fps"),
  frameCount: document.querySelector("#frame-count"),
  subscriberCount: document.querySelector("#subscriber-count"),
  lastFrame: document.querySelector("#last-frame"),
  eventLine: document.querySelector("#event-line"),
};

const state = { cameras: [], selectedId: null, cameraSignature: "", statusTimer: null };

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

function setServerState(online, label) {
  elements.serverDot.className = `state-dot ${online ? "online" : "offline"}`;
  elements.serverState.textContent = label;
}

function option(value, label) {
  const item = document.createElement("option");
  item.value = value;
  item.textContent = label;
  return item;
}

function currentCamera() {
  return state.cameras.find((camera) => camera.id === state.selectedId) || null;
}

function renderCameraList(preferredId) {
  elements.cameraSelect.replaceChildren();
  if (!state.cameras.length) {
    elements.cameraSelect.append(option("", "No camera detected"));
    elements.cameraSelect.disabled = true;
    selectCamera(null);
    return;
  }
  state.cameras.forEach((camera) => {
    elements.cameraSelect.append(option(camera.id, `${camera.name} (${camera.node})`));
  });
  elements.cameraSelect.disabled = false;
  const remembered = localStorage.getItem("camera-id");
  const selected = state.cameras.find((camera) => camera.id === preferredId)
    || state.cameras.find((camera) => camera.id === remembered)
    || state.cameras[0];
  elements.cameraSelect.value = selected.id;
  selectCamera(selected);
}

function selectCamera(camera) {
  state.selectedId = camera?.id || null;
  clearTimeout(state.statusTimer);
  elements.streamImage.removeAttribute("src");
  elements.streamImage.style.display = "none";
  elements.emptyState.classList.remove("hidden");
  elements.formError.classList.add("hidden");
  if (!camera) {
    elements.deviceMeta.textContent = "Waiting for a video device";
    setControlsEnabled(false);
    updateStatus({ state: "idle", frame_sequence: 0, subscribers: 0, measured_fps: 0 });
    return;
  }

  localStorage.setItem("camera-id", camera.id);
  const details = [camera.node, camera.driver, camera.bus_info].filter(Boolean);
  elements.deviceMeta.textContent = details.join(" | ");
  populateControls(camera, camera.status.requested_config);
  setControlsEnabled(true);
  updateStatus(camera.status);
  elements.emptyState.querySelector("strong").textContent = "Waiting for frames";
  elements.emptyState.querySelector("span").textContent = "The camera worker is connecting.";
  elements.streamImage.src = `/stream/${encodeURIComponent(camera.id)}.mjpg?t=${Date.now()}`;
  pollStatus();
}

function setControlsEnabled(enabled) {
  [elements.formatSelect, elements.resolutionSelect, elements.fpsSelect,
    elements.qualityInput, elements.applyButton].forEach((control) => {
    control.disabled = !enabled;
  });
}

function populateControls(camera, config) {
  const formats = [...new Set(camera.modes.map((mode) => mode.pixel_format))];
  if (!formats.includes(config.pixel_format)) formats.push(config.pixel_format);
  elements.formatSelect.replaceChildren(...formats.map((format) => option(format, format)));
  elements.formatSelect.value = config.pixel_format;
  elements.widthInput.value = config.width;
  elements.heightInput.value = config.height;
  elements.qualityInput.value = config.jpeg_quality;
  elements.qualityOutput.value = config.jpeg_quality;
  populateResolutions(config.width, config.height, config.fps);
}

function modesForFormat() {
  const camera = currentCamera();
  return camera ? camera.modes.filter((mode) => mode.pixel_format === elements.formatSelect.value) : [];
}

function populateResolutions(width, height, fps) {
  const modes = modesForFormat();
  const seen = new Set();
  const items = modes.filter((mode) => {
    const key = `${mode.width}x${mode.height}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  elements.resolutionSelect.replaceChildren(
    ...items.map((mode) => option(`${mode.width}x${mode.height}`, `${mode.width} x ${mode.height}`)),
    option("custom", "Custom"),
  );
  const requested = `${width}x${height}`;
  elements.resolutionSelect.value = seen.has(requested) ? requested : "custom";
  elements.customResolution.classList.toggle("hidden", elements.resolutionSelect.value !== "custom");
  elements.widthInput.value = width;
  elements.heightInput.value = height;
  populateFrameRates(fps);
}

function selectedDimensions() {
  if (elements.resolutionSelect.value === "custom") {
    return [Number(elements.widthInput.value), Number(elements.heightInput.value)];
  }
  return elements.resolutionSelect.value.split("x").map(Number);
}

function populateFrameRates(currentFps) {
  const [width, height] = selectedDimensions();
  const mode = modesForFormat().find((item) => item.width === width && item.height === height);
  const rates = [...new Set(mode?.fps || [])];
  elements.fpsSelect.replaceChildren(
    ...rates.map((fps) => option(String(fps), `${fps} FPS`)),
    option("custom", "Custom"),
  );
  const exact = rates.find((fps) => Math.abs(fps - currentFps) < 0.01);
  elements.fpsSelect.value = exact === undefined ? "custom" : String(exact);
  elements.fpsInput.value = currentFps;
  elements.fpsInput.classList.toggle("hidden", elements.fpsSelect.value !== "custom");
}

function updateStatus(status = {}) {
  const cameraState = status.state || "idle";
  elements.cameraState.textContent = cameraState;
  elements.cameraDot.className = cameraState;
  elements.measuredFps.textContent = status.measured_fps ? status.measured_fps.toFixed(1) : "--";
  elements.frameCount.textContent = Number(status.frame_sequence || 0).toLocaleString();
  elements.subscriberCount.textContent = status.subscribers ?? 0;
  elements.lastFrame.textContent = status.last_frame_at
    ? `${Math.max(0, (Date.now() / 1000) - status.last_frame_at).toFixed(1)}s ago`
    : "--";
  const actual = status.actual_config;
  elements.actualMode.textContent = actual
    ? `${actual.pixel_format || "?"}  ${actual.width}x${actual.height} @ ${actual.fps || "?"}`
    : "--";
  elements.eventLine.textContent = status.last_error || `Camera state: ${cameraState}`;
}

async function pollStatus() {
  if (!state.selectedId) return;
  try {
    const status = await api(`/api/cameras/${encodeURIComponent(state.selectedId)}/status`);
    setServerState(true, "Server online");
    updateStatus(status);
  } catch (error) {
    setServerState(false, "Server unavailable");
    elements.eventLine.textContent = error.message;
  } finally {
    if (state.selectedId) state.statusTimer = setTimeout(pollStatus, 1000);
  }
}

async function loadCameras(force = false) {
  elements.refreshButton.disabled = true;
  try {
    const path = force ? "/api/cameras/refresh" : "/api/cameras";
    const data = await api(path, { method: force ? "POST" : "GET" });
    setServerState(true, "Server online");
    const signature = JSON.stringify(data.cameras.map((camera) => [camera.id, camera.modes]));
    const selected = state.selectedId;
    state.cameras = data.cameras;
    if (signature !== state.cameraSignature) {
      state.cameraSignature = signature;
      renderCameraList(selected);
    }
  } catch (error) {
    setServerState(false, "Server unavailable");
    elements.eventLine.textContent = error.message;
  } finally {
    elements.refreshButton.disabled = false;
  }
}

elements.cameraSelect.addEventListener("change", () => {
  state.selectedId = elements.cameraSelect.value;
  selectCamera(currentCamera());
});
elements.refreshButton.addEventListener("click", () => loadCameras(true));
elements.formatSelect.addEventListener("change", () => {
  const mode = modesForFormat()[0];
  populateResolutions(mode?.width || 640, mode?.height || 480, mode?.fps[0] || 30);
});
elements.resolutionSelect.addEventListener("change", () => {
  const custom = elements.resolutionSelect.value === "custom";
  elements.customResolution.classList.toggle("hidden", !custom);
  if (!custom) {
    const [width, height] = selectedDimensions();
    elements.widthInput.value = width;
    elements.heightInput.value = height;
  }
  populateFrameRates(Number(elements.fpsInput.value) || 30);
});
elements.fpsSelect.addEventListener("change", () => {
  const custom = elements.fpsSelect.value === "custom";
  elements.fpsInput.classList.toggle("hidden", !custom);
  if (!custom) elements.fpsInput.value = elements.fpsSelect.value;
});
elements.qualityInput.addEventListener("input", () => {
  elements.qualityOutput.value = elements.qualityInput.value;
});
elements.streamImage.addEventListener("load", () => {
  elements.streamImage.style.display = "block";
  elements.emptyState.classList.add("hidden");
});
elements.streamImage.addEventListener("error", () => {
  elements.streamImage.style.display = "none";
  elements.emptyState.classList.remove("hidden");
});

elements.applyButton.addEventListener("click", async () => {
  const [width, height] = selectedDimensions();
  const fps = elements.fpsSelect.value === "custom"
    ? Number(elements.fpsInput.value)
    : Number(elements.fpsSelect.value);
  elements.applyButton.disabled = true;
  elements.applyButton.textContent = "Applying...";
  elements.formError.classList.add("hidden");
  try {
    const status = await api(`/api/cameras/${encodeURIComponent(state.selectedId)}/config`, {
      method: "PUT",
      body: JSON.stringify({
        pixel_format: elements.formatSelect.value,
        width,
        height,
        fps,
        jpeg_quality: Number(elements.qualityInput.value),
      }),
    });
    updateStatus(status);
  } catch (error) {
    elements.formError.textContent = error.message;
    elements.formError.classList.remove("hidden");
  } finally {
    elements.applyButton.disabled = false;
    elements.applyButton.textContent = "Apply configuration";
  }
});

loadCameras();
setInterval(() => loadCameras(false), 5000);
