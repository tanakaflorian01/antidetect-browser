/* AntiProfile Manager Frontend — Dual Keyless Engines (Chrome 150 + Firefox 158) */

const state = {
  profiles: [],
  engine: null,
  workspace: null,
  gateway: null,
  gpusByOs: {},
  editingId: null,
  editingPinned: false,
  editingColor: "",
  activeMenuProfileId: null,
  colorTargetId: null,
  remoteTargetId: null,
  reqTargetId: null,
  downloadPollTimer: null,
  radioValues: {
    tabMode: "single_initial",
    webrtcMode: "base_on_ip",
    geoMode: "prompt",
    canvasMode: "noise",
    clientRectMode: "noise",
    webglImageMode: "noise",
    audioMode: "noise",
    webglMetaMode: "masked",
    fontMode: "masked",
  },
};

const CPU_PRESETS = ["2", "4", "6", "8", "12", "16", "24", "32", "48", "64", "96", "128", "156", "256"];
const MEMORY_PRESETS = ["2", "4", "8", "16", "32", "64", "128", "156", "256", "512"];

const $ = (id) => document.getElementById(id);

function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(message, type = "info") {
  const box = $("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let data = {};
  try {
    data = await resp.json();
  } catch {
    data = {};
  }
  if (!resp.ok) {
    const err = new Error(data.error || `HTTP ${resp.status}`);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

function randomMac() {
  const first = (Math.floor(Math.random() * 256) & 0xfe) | 0x02;
  const bytes = [first];
  for (let i = 0; i < 5; i++) bytes.push(Math.floor(Math.random() * 256));
  return bytes.map((b) => b.toString(16).padStart(2, "0").toUpperCase()).join(":");
}

function randomDeviceName(osVal) {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  let suffix = "";
  for (let i = 0; i < 7; i++) suffix += chars[Math.floor(Math.random() * chars.length)];
  if (String(osVal || "").startsWith("macos")) return `MacBook-${suffix}`;
  if (osVal === "linux") return `linux-${suffix.toLowerCase()}`;
  return `DESKTOP-${suffix}`;
}

function setSegmentedValue(groupName, value) {
  state.radioValues[groupName] = value;
  const wrap = document.querySelector(`.segmented[data-radio="${groupName}"]`);
  if (!wrap) return;
  wrap.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.value === value);
  });
}

function bindSegmentedControls() {
  document.querySelectorAll(".segmented[data-radio]").forEach((wrap) => {
    const group = wrap.dataset.radio;
    wrap.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        setSegmentedValue(group, btn.dataset.value);
        syncModalConditionalFields();
        updateLiveSummary();
      });
    });
  });
}

function bindTabs() {
  document.querySelectorAll("#profileModal .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchTab(btn.dataset.tab);
    });
  });
}

function switchTab(tabName) {
  document.querySelectorAll("#profileModal .tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  document.querySelectorAll("#profileModal .tab-pane").forEach((p) => p.classList.toggle("active", p.dataset.pane === tabName));
}

function syncModalConditionalFields() {
  const proxyOn = $("fProxyEnabled").checked;
  $("proxyFieldsWrap").style.opacity = proxyOn ? "1" : "0.55";

  $("fWebrtcIp").disabled = state.radioValues.webrtcMode !== "fixed";

  const tzFromIp = $("fTimezoneFromIp").checked;
  $("manualTimezoneWrap").style.display = tzFromIp ? "none" : "block";

  const geoFromIp = $("fGeoFromIp").checked;
  $("manualGeoWrap").style.display = geoFromIp ? "none" : "grid";

  const preset = $("fScreenPreset").value;
  const isCustom = preset === "custom";
  $("customScreenWrap").style.opacity = isCustom ? "1" : "0.5";
  $("fScreenWidth").disabled = !isCustom;
  $("fScreenHeight").disabled = !isCustom;
  if (!isCustom && preset !== "auto" && preset.includes("x")) {
    const [w, h] = preset.split("x");
    $("fScreenWidth").value = w;
    $("fScreenHeight").value = h;
  } else if (preset === "auto") {
    $("fScreenWidth").value = "";
    $("fScreenHeight").value = "";
  }

  const browser = $("fBrowser").value;
  $("brandWrap").style.display = browser === "chrome" ? "block" : "none";
  $("searchEngineWrap").style.display = browser === "chrome" ? "block" : "none";
  $("fCustomUaEnabled").checked;
  $("fUserAgent").disabled = !$("fCustomUaEnabled").checked;
  $("manualLocaleWrap").style.display = $("fAutoLocaleFromIp").checked ? "none" : "block";

  const webglMasked = state.radioValues.webglMetaMode === "masked";
  const customGpu = $("fCustomGpuEnabled").checked;
  const isFirefox = browser === "firefox";

  $("webglSelectBox").style.opacity = webglMasked ? "1" : "0.6";
  $("fCustomGpuEnabled").disabled = !webglMasked;
  $("presetGpuWrap").classList.toggle("hidden", customGpu);
  $("customGpuWrap").classList.toggle("hidden", !customGpu);
  $("fWebglVendor").disabled = !webglMasked || customGpu;
  $("fWebglRenderer").disabled = !webglMasked || customGpu;
  $("fCustomGpuVendor").disabled = !webglMasked || !customGpu;
  $("fCustomGpuRenderer").disabled = !webglMasked || !customGpu;
  $("fAllowJsGpuFallback").disabled = !webglMasked;

  const selGpu = getGpuSelection();
  const osKey = $("fOsChoice").value.startsWith("macos") ? "macos" : $("fOsChoice").value;
  const gpus = state.gpusByOs[osKey] || [];
  const matched = selGpu.renderer ? gpus.find((g) => g.renderer === selGpu.renderer) : null;
  const isNative =
    !selGpu.renderer ||
    (isFirefox ? Boolean(matched?.camoufox_native) : Boolean(matched?.chrome_cpp_native));

  if (!webglMasked) {
    $("gpuEngineNote").textContent = state.radioValues.webglMetaMode === "block"
      ? "✓ Pure C++: Chặn WebGL cấp nhân trình duyệt"
      : "✓ Pure C++: Dùng GPU thật của máy";
  } else if (isNative) {
    $("gpuEngineNote").textContent = isFirefox
      ? "✓ Pure C++ (Camoufox): Giả lập GPU thật không tiêm JS"
      : "✓ Pure C++ (Chrome 148): Đồng bộ Seed C++, không tiêm JS";
  } else if ($("fAllowJsGpuFallback").checked) {
    $("gpuEngineNote").textContent = "JS Override đang bật cho GPU ngoài bảng C++";
  } else {
    $("gpuEngineNote").textContent = "⚠ GPU này ngoài bảng C++ (mở sẽ dùng Seed C++ mặc định hoặc tích JS Override)";
  }

  $("fCpuCustom").classList.toggle("hidden", $("fCpuCores").value !== "custom");
  $("fMemoryCustom").classList.toggle("hidden", $("fDeviceMemory").value !== "custom");
}

function getCpuValue() {
  const sel = $("fCpuCores").value;
  if (sel === "custom") {
    const n = Number($("fCpuCustom").value);
    return n > 0 ? Math.min(256, Math.max(1, Math.round(n))) : null;
  }
  return sel ? Number(sel) : null;
}

function setCpuValue(val) {
  if (val === null || val === undefined || val === "") {
    $("fCpuCores").value = "";
    $("fCpuCustom").value = "";
    return;
  }
  const s = String(val);
  if (CPU_PRESETS.includes(s)) {
    $("fCpuCores").value = s;
    $("fCpuCustom").value = "";
  } else {
    $("fCpuCores").value = "custom";
    $("fCpuCustom").value = s;
  }
}

function getMemoryValue() {
  const sel = $("fDeviceMemory").value;
  if (sel === "custom") {
    const n = Number($("fMemoryCustom").value);
    return n > 0 ? Math.min(512, Math.max(1, Math.round(n))) : null;
  }
  return sel ? Number(sel) : null;
}

function setMemoryValue(val) {
  if (val === null || val === undefined || val === "") {
    $("fDeviceMemory").value = "";
    $("fMemoryCustom").value = "";
    return;
  }
  const s = String(val);
  if (MEMORY_PRESETS.includes(s)) {
    $("fDeviceMemory").value = s;
    $("fMemoryCustom").value = "";
  } else {
    $("fDeviceMemory").value = "custom";
    $("fMemoryCustom").value = s;
  }
}

function getGpuSelection() {
  if ($("fCustomGpuEnabled").checked) {
    return {
      vendor: $("fCustomGpuVendor").value.trim(),
      renderer: $("fCustomGpuRenderer").value.trim(),
    };
  }
  return {
    vendor: $("fWebglVendor").value,
    renderer: $("fWebglRenderer").value,
  };
}

function shortenGpuName(renderer) {
  if (!renderer) return "";
  const m = renderer.match(/ANGLE\([^,]+,\s*([^,(]+)|ANGLE\s*\([^,]+,\s*([^,(]+)/i);
  if (m) return (m[1] || m[2]).trim().slice(0, 32);
  return renderer.slice(0, 32);
}

function updateLiveSummary() {
  const br = $("fBrowser").value;
  const brand = $("fBrowserBrand").value;
  const chVer = state.engine?.engines?.chrome?.version ? ` ${state.engine.engines.chrome.version.split(".")[0]}` : " 148";
  $("sumBrowser").textContent = br === "firefox" ? "Firefox (Camoufox 158)" : `${brand} (Chromium${chVer})`;

  const osMap = {
    windows: "Windows",
    macos_intel: "Mac (Intel)",
    macos_arm: "Mac (Apple Chip)",
    linux: "Linux",
  };
  $("sumOs").textContent = osMap[$("fOsChoice").value] || "Windows";

  if ($("fCustomUaEnabled").checked && $("fUserAgent").value.trim()) {
    $("sumUa").textContent = $("fUserAgent").value.trim().slice(0, 36);
  } else {
    $("sumUa").textContent = "Mặc định (Tự động)";
  }

  if ($("fProxyEnabled").checked && $("fProxyHost").value.trim()) {
    $("sumProxy").textContent = `${$("fProxyType").value.toUpperCase()} · ${$("fProxyHost").value.trim()}:${$("fProxyPort").value.trim() || "?"}`;
  } else {
    $("sumProxy").textContent = "Direct (Không proxy)";
  }

  $("sumLanguage").textContent = $("fAutoLocaleFromIp").checked
    ? "Theo IP Proxy"
    : $("fLocale").value.trim() || "Mặc định";

  $("sumTimezone").textContent = $("fTimezoneFromIp").checked
    ? "Theo IP Proxy"
    : $("fTimezone").value.trim() || "Mặc định";

  const wMode = state.radioValues.webrtcMode;
  $("sumWebrtc").textContent =
    wMode === "fixed" ? $("fWebrtcIp").value.trim() || "Fixed" : wMode;

  const gMode = state.radioValues.geoMode;
  $("sumGeo").textContent = $("fGeoFromIp").checked
    ? `${gMode} (Theo IP)`
    : `${gMode} (${$("fGeoLat").value || "?"}, ${$("fGeoLon").value || "?"})`;

  const sp = $("fScreenPreset").value;
  if (sp === "auto") {
    $("sumScreen").textContent = "Tự động theo máy";
  } else {
    $("sumScreen").textContent = `${$("fScreenWidth").value || "?"}×${$("fScreenHeight").value || "?"}`;
  }

  const wModeMeta = state.radioValues.webglMetaMode;
  const gpuSel = getGpuSelection();
  if (wModeMeta === "block") {
    $("sumWebgl").textContent = "Block WebGL";
  } else if (wModeMeta === "real") {
    $("sumWebgl").textContent = "Real (GPU thật)";
  } else if (gpuSel.renderer) {
    $("sumWebgl").textContent = shortenGpuName(gpuSel.renderer);
  } else {
    $("sumWebgl").textContent = "Tự động (Seed)";
  }

  const cpu = getCpuValue() ?? "Auto";
  const ram = getMemoryValue() ?? "Auto";
  $("sumHardware").textContent = `${cpu} cores · ${ram} GB`;
  $("sumDevice").textContent = `${$("fDeviceName").value.trim() || "-"} · ${$("fSeed").value || "-"}`;
}

async function fetchGpusForOs(osChoice) {
  const key = osChoice.startsWith("macos") ? "macos" : osChoice;
  if (state.gpusByOs[key]) return state.gpusByOs[key];
  try {
    const res = await apiFetch(`/api/engine/gpus?os=${encodeURIComponent(key)}`);
    state.gpusByOs[key] = res.gpus || [];
    return state.gpusByOs[key];
  } catch {
    return [];
  }
}

async function populateGpuSelects(osChoice, selectedVendor, selectedRenderer) {
  const gpus = await fetchGpusForOs(osChoice);
  const isFirefox = $("fBrowser").value === "firefox";
  const isNativeForEngine = (g) => (isFirefox ? Boolean(g.camoufox_native) : Boolean(g.chrome_cpp_native));
  const sortedGpus = [...gpus].sort((a, b) => Number(isNativeForEngine(b)) - Number(isNativeForEngine(a)));
  const vendors = Array.from(new Set(sortedGpus.map((g) => g.vendor)));

  const vSel = $("fWebglVendor");
  vSel.innerHTML =
    `<option value="">Tự động theo Seed (C++ Thuần)</option>` +
    vendors.map((v) => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join("");
  vSel.value = selectedVendor && vendors.includes(selectedVendor) ? selectedVendor : "";
  refreshRendererSelect(sortedGpus, vSel.value, selectedRenderer);
}

function refreshRendererSelect(gpus, vendor, selectedRenderer) {
  const rSel = $("fWebglRenderer");
  const isFirefox = $("fBrowser").value === "firefox";
  const isNativeForEngine = (g) => (isFirefox ? Boolean(g.camoufox_native) : Boolean(g.chrome_cpp_native));
  const filtered = (vendor ? gpus.filter((g) => g.vendor === vendor) : gpus).sort(
    (a, b) => Number(isNativeForEngine(b)) - Number(isNativeForEngine(a))
  );

  rSel.innerHTML =
    `<option value="">Tự động theo Vendor / Seed (C++ Thuần)</option>` +
    filtered
      .map((g) => {
        const tag = isNativeForEngine(g) ? " [C++ Thuần]" : " [Ngoài C++]";
        return `<option value="${escapeHtml(g.renderer)}">${escapeHtml(g.renderer + tag)}</option>`;
      })
      .join("");

  const renderers = filtered.map((g) => g.renderer);
  if (selectedRenderer && renderers.includes(selectedRenderer)) {
    rSel.value = selectedRenderer;
  } else if (vendor && renderers.length > 0 && !selectedRenderer) {
    rSel.value = renderers[0];
  } else {
    rSel.value = "";
  }
}

async function refreshEngine() {
  try {
    const data = await apiFetch("/api/engine/status");
    state.engine = data;
    renderEngineStatus();
  } catch {
    $("pillChromeText").textContent = "Chrome: Lỗi kiểm tra";
    $("pillFirefoxText").textContent = "Firefox: Lỗi kiểm tra";
  }
}

function renderEngineStatus() {
  const eng = state.engine;
  if (!eng) return;
  const engines = eng.engines || {};
  const ch = engines.chrome || {};
  const ff = engines.firefox || {};

  $("pillChrome").className = ch.installed ? "status-pill ok" : "status-pill";
  $("pillChromeText").textContent = ch.downloading
    ? "Chrome: Đang tải..."
    : ch.installed
    ? `Chrome ${ch.version}`
    : "Chrome: Chưa tải";

  $("pillFirefox").className = ff.installed ? "status-pill ok" : "status-pill";
  $("pillFirefoxText").textContent = ff.downloading
    ? "Firefox: Đang tải..."
    : ff.installed
    ? `Firefox ${ff.version}`
    : "Firefox: Chưa tải";

  const banner = $("setupBanner");
  if (!ch.installed && !ff.installed) {
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }

  $("engChrome").textContent = ch.downloading
    ? "Đang tải từ GitHub..."
    : ch.installed
    ? `Đã cài (${ch.version})`
    : ch.download_error
    ? `Lỗi: ${ch.download_error}`
    : "Chưa tải";

  $("engFirefox").textContent = ff.downloading
    ? "Đang tải từ GitHub..."
    : ff.installed
    ? `Đã cài (${ff.version})`
    : ff.download_error
    ? `Lỗi: ${ff.download_error}`
    : "Chưa tải";

  if (ch.downloading || ff.downloading) {
    $("downloadStatusText").textContent = "Đang tải và giải nén trình duyệt (~190MB), vui lòng đợi...";
  } else if (ch.download_error || ff.download_error) {
    $("downloadStatusText").textContent = ch.download_error || ff.download_error;
  } else {
    $("downloadStatusText").textContent = "";
  }
}

async function refreshWorkspace() {
  try {
    const data = await apiFetch("/api/workspace");
    state.workspace = data;
    $("workspacePathLabel").textContent = data.project_dir || "-";
    $("workspacePathLabel").title = data.project_dir || "";
  } catch {
    $("workspacePathLabel").textContent = "Không tải được thư mục dự án";
  }
}

function renderWorkspaceRecents() {
  const box = $("wsRecentList");
  const cur = state.workspace?.project_dir || "";
  const recents = state.workspace?.recent_projects || [];
  if (!recents.length) {
    box.innerHTML = `<div class="hint">Chưa có thư mục gần đây.</div>`;
    return;
  }
  box.innerHTML = recents
    .map((dir) => {
      const isActive = dir.toLowerCase() === cur.toLowerCase();
      return `<button type="button" class="ws-recent-item ${isActive ? "active" : ""}" data-ws-path="${escapeHtml(dir)}">
        <span>📁 ${escapeHtml(dir)}</span>
        <span>${isActive ? "Đang dùng" : "Chọn"}</span>
      </button>`;
    })
    .join("");
}

function openWorkspaceModal() {
  $("workspaceFeedback").textContent = "";
  $("wsPathInput").value = state.workspace?.project_dir || "";
  renderWorkspaceRecents();
  $("workspaceModal").classList.remove("hidden");
}

function closeContextMenu() {
  state.activeMenuProfileId = null;
  $("rowActionMenu").classList.add("hidden");
}

function openContextMenu(profileId, anchorEl) {
  const prof = state.profiles.find((p) => p.id === profileId);
  if (!prof) return;
  state.activeMenuProfileId = profileId;
  $("ctxPinLabel").textContent = prof.pinned ? "Bỏ ghim đầu" : "Ghim lên đầu";

  const menu = $("rowActionMenu");
  menu.classList.remove("hidden");
  const rect = anchorEl.getBoundingClientRect();
  const mw = menu.offsetWidth || 226;
  const mh = menu.offsetHeight || 390;

  let left = rect.right - mw;
  if (left < 8) left = 8;
  if (left + mw > window.innerWidth - 8) left = window.innerWidth - mw - 8;

  let top = rect.bottom + 6;
  if (top + mh > window.innerHeight - 10) {
    top = Math.max(8, rect.top - mh - 6);
  }
  menu.style.left = `${Math.round(left)}px`;
  menu.style.top = `${Math.round(top)}px`;
}

async function copyTextSafe(text, toastMsg) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(toastMsg, "ok");
  } catch {
    const tmp = document.createElement("textarea");
    tmp.value = text;
    document.body.appendChild(tmp);
    tmp.select();
    document.execCommand("copy");
    tmp.remove();
    showToast(toastMsg, "ok");
  }
}

async function refreshProfiles() {
  try {
    const data = await apiFetch("/api/profiles");
    state.profiles = data.profiles || [];
    updateGroupFilter();
    renderProfiles();
  } catch (err) {
    showToast(`Không tải được danh sách profile: ${err.message}`, "err");
  }
}

function updateGroupFilter() {
  const select = $("filterGroup");
  const current = select.value;
  const groups = Array.from(new Set(state.profiles.map((p) => p.group || "Default group"))).sort();
  select.innerHTML = `<option value="">Tất cả nhóm</option>` + groups.map((g) => `<option value="${escapeHtml(g)}">${escapeHtml(g)}</option>`).join("");
  if (groups.includes(current)) {
    select.value = current;
  }
}

function formatDateShort(iso) {
  if (!iso) return "Chưa mở lần nào";
  try {
    return new Date(iso).toLocaleString("vi-VN");
  } catch {
    return iso;
  }
}

function renderProfiles() {
  const query = $("searchInput").value.trim().toLowerCase();
  const groupFilter = $("filterGroup").value;
  const statusFilter = $("filterStatus").value;

  const total = state.profiles.length;
  const runningCount = state.profiles.filter((p) => p.running).length;
  $("statTotal").textContent = total;
  $("statRunning").textContent = runningCount;

  const filtered = state.profiles
    .filter((p) => {
      if (groupFilter && (p.group || "Default group") !== groupFilter) return false;
      if (statusFilter === "running" && !p.running) return false;
      if (statusFilter === "stopped" && p.running) return false;
      if (!query) return true;
      const conn = p.connection || {};
      const hw = p.hardware || {};
      const hay = [p.id, p.name, p.group, p.account_label, p.notes, p.start_url, conn.proxy_host, hw.webgl_renderer]
        .join(" ")
        .toLowerCase();
      return hay.includes(query);
    })
    .sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)));

  const tbody = $("profilesBody");
  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-state">${
      total === 0
        ? 'Chưa có tài khoản nào trong thư mục dự án này. Bấm <strong>+ Tạo nhanh</strong> hoặc <strong>+ Tạo Profile mới</strong> để bắt đầu.'
        : "Không tìm thấy profile phù hợp với bộ lọc."
    }</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((p) => {
      const hw = p.hardware || {};
      const sw = p.software || {};
      const conn = p.connection || {};
      const quick = p.quick || {};
      const sess = p.session || {};

      const browserBadge = sw.browser === "firefox" ? "Firefox" : sw.browser_brand || "Chrome";
      const osBadge = sw.os === "macos_arm" ? "Mac M" : sw.os === "macos_intel" ? "Mac" : (sw.os || "win").toUpperCase();
      const resBadge = hw.screen_width && hw.screen_height ? `${hw.screen_width}×${hw.screen_height}` : "Auto";
      const specBadge = `${hw.hardware_concurrency || "Auto"}C · ${hw.device_memory || "Auto"}GB`;
      const gpuShort = hw.webgl_renderer ? shortenGpuName(hw.webgl_renderer) : "";
      const tabBadge = quick.tab_mode === "single_locked" ? "Khóa 1 Tab" : quick.tab_mode === "single_initial" ? "1 Tab" : "Đa Tab";
      const seedBadge = `Seed ${hw.seed || "-"}`;

      const proxyText = conn.proxy_enabled
        ? `${(conn.proxy_type || "http").toUpperCase()} · ${escapeHtml(conn.proxy_host)}:${escapeHtml(conn.proxy_port)}`
        : "Direct (IP máy)";

      const statusHtml = p.running
        ? `<span class="status-badge running">● Đang chạy (${sess.tab_count || 1} tab)</span>
           ${sess.remote_port ? `<div><button type="button" class="port-badge" data-action="copy-port" data-port="${escapeHtml(sess.remote_port)}" title="Bấm để copy URL CDP">Port ${escapeHtml(sess.remote_port)}</button></div>` : ""}
           <div class="prof-sub" title="${escapeHtml(sess.current_url || "")}">${escapeHtml((sess.current_url || "").slice(0, 42))}</div>`
        : `<span class="status-badge stopped">○ Đã dừng</span>
           <div class="prof-sub">${escapeHtml(formatDateShort(p.last_opened_at))}</div>`;

      const launchOrStopBtn = p.running
        ? `<button class="btn btn-sm btn-soft" data-action="focus" data-id="${escapeHtml(p.id)}" title="Đưa cửa sổ lên trên">Hiện</button>
           <button class="btn btn-sm btn-danger" data-action="stop" data-id="${escapeHtml(p.id)}">Đóng</button>`
        : `<button class="btn btn-sm btn-green" data-action="launch" data-id="${escapeHtml(p.id)}">▶ Mở</button>`;

      const colorDot = p.color ? `<span class="color-dot" style="background:${escapeHtml(p.color)}"></span>` : "";
      const pinIcon = p.pinned ? `<span class="pin-badge" title="Đã ghim lên đầu">📌</span>` : "";
      const rowStyle = p.color ? `style="box-shadow: inset 4px 0 0 ${escapeHtml(p.color)}"` : "";

      return `
        <tr ${rowStyle}>
          <td>
            <div class="prof-name-row">
              ${pinIcon}
              ${colorDot}
              <span class="prof-name">${escapeHtml(p.name)}</span>
              <span class="tag-pill">${escapeHtml(p.group || "Default group")}</span>
            </div>
            ${p.account_label ? `<div class="prof-sub"><strong>${escapeHtml(p.account_label)}</strong></div>` : ""}
            ${p.notes ? `<div class="prof-sub">${escapeHtml(p.notes.slice(0, 70))}</div>` : ""}
          </td>
          <td>
            <div class="meta-list">
              <span class="meta-badge">${escapeHtml(browserBadge)}</span>
              <span class="meta-badge">${escapeHtml(osBadge)}</span>
              <span class="meta-badge">${escapeHtml(resBadge)}</span>
              <span class="meta-badge">${escapeHtml(specBadge)}</span>
              ${gpuShort ? `<span class="meta-badge" title="${escapeHtml(hw.webgl_renderer)}">${escapeHtml(gpuShort)}</span>` : ""}
              <span class="meta-badge">${escapeHtml(seedBadge)}</span>
              <span class="meta-badge">${escapeHtml(tabBadge)}</span>
            </div>
          </td>
          <td>
            <div>${proxyText}</div>
            ${conn.proxy_enabled && conn.timezone_from_ip ? '<div class="prof-sub">Auto GeoIP &amp; Timezone</div>' : ""}
          </td>
          <td>${statusHtml}</td>
          <td>
            <div class="actions-cell">
              ${launchOrStopBtn}
              <button class="btn btn-sm btn-outline btn-kebab" data-action="menu" data-id="${escapeHtml(p.id)}" title="Menu thao tác">⋮</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

async function populateModal(profile, initialTab = "quick") {
  const isEdit = Boolean(profile && profile.id);
  state.editingId = isEdit ? profile.id : null;
  state.editingPinned = isEdit ? Boolean(profile.pinned) : false;
  state.editingColor = isEdit ? profile.color || "" : "";
  $("modalFeedback").textContent = "";
  $("modalFeedback").className = "feedback-msg";

  const p = profile || {
    name: `Profile ${Math.floor(1000 + Math.random() * 8999)}`,
    group: "Default group",
    account_label: "",
    notes: "",
    start_url: "chrome://newtab",
    quick: {
      tab_mode: "single_initial",
      new_tab_url: "chrome://newtab",
      humanize: false,
      disable_coop: true,
      block_images: false,
      enable_cache: true,
    },
    connection: {
      proxy_enabled: false,
      proxy_type: "http",
      proxy_host: "",
      proxy_port: "",
      proxy_username: "",
      proxy_password: "",
      proxy_bypass: "",
      webrtc_mode: "base_on_ip",
      webrtc_ip: "",
      timezone_from_ip: true,
      timezone: "",
      geo_mode: "prompt",
      geo_from_ip: true,
      geo_latitude: null,
      geo_longitude: null,
      block_port_scan: "3389;5900;19995;9495;9496",
      custom_dns: "",
      static_bypass_extensions: "",
    },
    hardware: {
      seed: Math.floor(10000 + Math.random() * 89999),
      screen_preset: "1600x900",
      screen_width: 1600,
      screen_height: 900,
      match_window_size: true,
      canvas_mode: "noise",
      client_rect_mode: "noise",
      webgl_image_mode: "noise",
      audio_mode: "noise",
      audio_sample_rate: null,
      webgl_metadata_mode: "masked",
      webgl_vendor: "",
      webgl_renderer: "",
      hardware_concurrency: 6,
      device_memory: 8,
      bluetooth_enabled: false,
      hide_media_devices: true,
      mac_address: randomMac(),
    },
    software: {
      browser: "chrome",
      browser_brand: "Chrome",
      search_engine: "google",
      os: "windows",
      custom_ua_enabled: false,
      user_agent: "",
      font_mode: "masked",
      auto_locale_from_ip: true,
      locale: "",
      device_name: randomDeviceName("windows"),
      color_scheme: "",
    },
  };

  $("fName").value = p.name || "";
  $("fGroup").value = p.group || "Default group";
  $("fAccountLabel").value = p.account_label || "";
  $("fStartUrl").value = p.start_url && p.start_url !== "local" ? p.start_url : "chrome://newtab";
  $("fNotes").value = p.notes || "";

  const q = p.quick || {};
  $("fNewTabUrl").value = q.new_tab_url && q.new_tab_url !== "local" ? q.new_tab_url : "chrome://newtab";
  setSegmentedValue("tabMode", q.tab_mode || "single_initial");
  $("fEnableCache").checked = q.enable_cache !== false;
  $("fBlockImages").checked = Boolean(q.block_images);
  $("fDisableCoop").checked = q.disable_coop !== false;
  $("fHumanize").checked = Boolean(q.humanize);

  const c = p.connection || {};
  $("fProxyQuick").value = "";
  $("proxyTestResult").textContent = "Chưa kiểm tra";
  $("proxyTestResult").className = "proxy-result";
  $("fProxyEnabled").checked = Boolean(c.proxy_enabled);
  $("fProxyType").value = c.proxy_type || "http";
  $("fProxyHost").value = c.proxy_host || "";
  $("fProxyPort").value = c.proxy_port || "";
  $("fProxyUser").value = c.proxy_username || "";
  $("fProxyPass").value = c.proxy_password || "";
  $("fProxyBypass").value = c.proxy_bypass || "";
  setSegmentedValue("webrtcMode", c.webrtc_mode || "base_on_ip");
  $("fWebrtcIp").value = c.webrtc_ip || "";
  $("fTimezoneFromIp").checked = c.timezone_from_ip !== false;
  $("fTimezone").value = c.timezone || "";
  setSegmentedValue("geoMode", c.geo_mode || "prompt");
  $("fGeoFromIp").checked = c.geo_from_ip !== false;
  $("fGeoLat").value = c.geo_latitude ?? "";
  $("fGeoLon").value = c.geo_longitude ?? "";
  $("fBlockPortScan").value = c.block_port_scan ?? "";
  $("fCustomDns").value = c.custom_dns || "";
  $("fStaticBypass").value = c.static_bypass_extensions || "";

  const h = p.hardware || {};
  $("fScreenPreset").value = h.screen_preset || "1600x900";
  $("fScreenWidth").value = h.screen_width ?? "";
  $("fScreenHeight").value = h.screen_height ?? "";
  $("fMatchWindowSize").checked = h.match_window_size !== false;
  setSegmentedValue("canvasMode", h.canvas_mode || "noise");
  setSegmentedValue("clientRectMode", h.client_rect_mode || "noise");
  setSegmentedValue("webglImageMode", h.webgl_image_mode || "noise");
  setSegmentedValue("audioMode", h.audio_mode || "noise");
  setSegmentedValue("webglMetaMode", h.webgl_metadata_mode || "masked");
  setCpuValue(h.hardware_concurrency ?? "");
  setMemoryValue(h.device_memory ?? "");
  $("fAudioRate").value = h.audio_sample_rate ?? "";
  $("fBluetooth").checked = Boolean(h.bluetooth_enabled);
  $("fHideMedia").checked = Boolean(h.hide_media_devices);
  $("fMacAddress").value = h.mac_address || randomMac();
  $("fSeed").value = h.seed ?? "";
  $("fCustomGpuEnabled").checked = false;
  $("fCustomGpuVendor").value = "";
  $("fCustomGpuRenderer").value = "";
  $("fAllowJsGpuFallback").checked = Boolean(h.allow_js_gpu_fallback);

  const s = p.software || {};
  $("fBrowser").value = s.browser || "chrome";
  $("fBrowserBrand").value = s.browser_brand || "Chrome";
  $("fSearchEngine").value = s.search_engine || "google";
  $("fOsChoice").value = s.os || "windows";
  $("fCustomUaEnabled").checked = Boolean(s.custom_ua_enabled);
  $("fUserAgent").value = s.user_agent || "";
  setSegmentedValue("fontMode", s.font_mode || "masked");
  $("fColorScheme").value = s.color_scheme || "";
  $("fAutoLocaleFromIp").checked = s.auto_locale_from_ip !== false;
  $("fLocale").value = s.locale || "";
  $("fDeviceName").value = s.device_name || randomDeviceName(s.os || "windows");

  $("fCookiesText").value = "";
  $("btnImportCookies").disabled = !isEdit;
  $("btnExportCookies").disabled = !isEdit;
  $("btnClearBrowserData").disabled = !isEdit;
  $("fCookiesText").placeholder = isEdit
    ? 'Dán JSON cookie [...] hoặc Netscape cookies.txt vào đây để Import, hoặc bấm "Đọc Cookies" khi trình duyệt đang mở...'
    : "Lưu profile trước để Import/Export cookies.";

  switchTab(initialTab);
  syncModalConditionalFields();
  updateLiveSummary();
  $("profileModal").classList.remove("hidden");

  await populateGpuSelects(s.os || "windows", h.webgl_vendor || "", h.webgl_renderer || "");
  if (h.webgl_renderer) {
    const gpus = await fetchGpusForOs(s.os || "windows");
    const matched = gpus.some((g) => g.renderer === h.webgl_renderer);
    if (!matched) {
      $("fCustomGpuEnabled").checked = true;
      $("fCustomGpuVendor").value = h.webgl_vendor || "";
      $("fCustomGpuRenderer").value = h.webgl_renderer || "";
      syncModalConditionalFields();
    }
  }
  updateLiveSummary();
}

function collectModalPayload() {
  const sp = $("fScreenPreset").value;
  const gpuSel = getGpuSelection();
  return {
    name: $("fName").value.trim(),
    group: $("fGroup").value.trim() || "Default group",
    account_label: $("fAccountLabel").value.trim(),
    pinned: state.editingPinned,
    color: state.editingColor,
    start_url: $("fStartUrl").value.trim() || "chrome://newtab",
    notes: $("fNotes").value.trim(),
    quick: {
      tab_mode: state.radioValues.tabMode,
      new_tab_url: $("fNewTabUrl").value.trim() || "chrome://newtab",
      humanize: $("fHumanize").checked,
      disable_coop: $("fDisableCoop").checked,
      block_images: $("fBlockImages").checked,
      enable_cache: $("fEnableCache").checked,
    },
    connection: {
      proxy_enabled: $("fProxyEnabled").checked,
      proxy_type: $("fProxyType").value,
      proxy_host: $("fProxyHost").value.trim(),
      proxy_port: $("fProxyPort").value.trim(),
      proxy_username: $("fProxyUser").value.trim(),
      proxy_password: $("fProxyPass").value.trim(),
      proxy_bypass: $("fProxyBypass").value.trim(),
      webrtc_mode: state.radioValues.webrtcMode,
      webrtc_ip: $("fWebrtcIp").value.trim(),
      timezone_from_ip: $("fTimezoneFromIp").checked,
      timezone: $("fTimezone").value.trim(),
      geo_mode: state.radioValues.geoMode,
      geo_from_ip: $("fGeoFromIp").checked,
      geo_latitude: $("fGeoLat").value !== "" ? Number($("fGeoLat").value) : null,
      geo_longitude: $("fGeoLon").value !== "" ? Number($("fGeoLon").value) : null,
      block_port_scan: $("fBlockPortScan").value.trim(),
      custom_dns: $("fCustomDns").value.trim(),
      static_bypass_extensions: $("fStaticBypass").value.trim(),
    },
    hardware: {
      seed: $("fSeed").value ? Number($("fSeed").value) : null,
      screen_preset: sp,
      screen_width: sp === "custom" && $("fScreenWidth").value ? Number($("fScreenWidth").value) : undefined,
      screen_height: sp === "custom" && $("fScreenHeight").value ? Number($("fScreenHeight").value) : undefined,
      match_window_size: $("fMatchWindowSize").checked,
      canvas_mode: state.radioValues.canvasMode,
      client_rect_mode: state.radioValues.clientRectMode,
      webgl_image_mode: state.radioValues.webglImageMode,
      audio_mode: state.radioValues.audioMode,
      audio_sample_rate: $("fAudioRate").value ? Number($("fAudioRate").value) : null,
      webgl_metadata_mode: state.radioValues.webglMetaMode,
      webgl_vendor: gpuSel.vendor,
      webgl_renderer: gpuSel.renderer,
      allow_js_gpu_fallback: $("fAllowJsGpuFallback").checked,
      hardware_concurrency: getCpuValue(),
      device_memory: getMemoryValue(),
      bluetooth_enabled: $("fBluetooth").checked,
      hide_media_devices: $("fHideMedia").checked,
      mac_address: $("fMacAddress").value.trim(),
    },
    software: {
      browser: $("fBrowser").value,
      browser_brand: $("fBrowserBrand").value,
      search_engine: $("fSearchEngine").value,
      os: $("fOsChoice").value,
      custom_ua_enabled: $("fCustomUaEnabled").checked,
      user_agent: $("fUserAgent").value.trim(),
      font_mode: state.radioValues.fontMode,
      auto_locale_from_ip: $("fAutoLocaleFromIp").checked,
      locale: $("fLocale").value.trim(),
      device_name: $("fDeviceName").value.trim(),
      color_scheme: $("fColorScheme").value,
    },
  };
}

async function saveProfileFromModal() {
  const payload = collectModalPayload();
  if (state.editingId) {
    const res = await apiFetch(`/api/profiles/${encodeURIComponent(state.editingId)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    showToast(
      res.needs_restart
        ? "Đã lưu cấu hình. Mở lại trình duyệt profile này để áp dụng thay đổi."
        : "Đã cập nhật cấu hình profile",
      "ok"
    );
    return res.profile;
  } else {
    const res = await apiFetch("/api/profiles", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.editingId = res.profile.id;
    showToast("Đã tạo profile mới", "ok");
    return res.profile;
  }
}

async function launchProfile(id, remotePort = null) {
  const replaceActive = $("toggleAutoSwitch").checked;
  try {
    showToast(remotePort !== null ? `Đang mở trình duyệt (remote port)...` : "Đang khởi chạy trình duyệt...", "info");
    const body = { replace_active: replaceActive };
    if (remotePort !== null) body.remote_port = remotePort;
    const res = await apiFetch(`/api/profiles/${encodeURIComponent(id)}/launch`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    const rp = res.session?.remote_port;
    showToast(rp ? `Đã mở trình duyệt · CDP Port ${rp}` : "Đã mở trình duyệt!", "ok");
    await refreshProfiles();
  } catch (err) {
    showToast(`Lỗi mở trình duyệt: ${err.message}`, "err");
  }
}

async function stopProfile(id) {
  try {
    await apiFetch(`/api/profiles/${encodeURIComponent(id)}/stop`, { method: "POST", body: "{}" });
    showToast("Đã đóng trình duyệt", "ok");
    await refreshProfiles();
  } catch (err) {
    showToast(`Lỗi đóng trình duyệt: ${err.message}`, "err");
  }
}

async function openEngineModal() {
  $("engineFeedback").textContent = "";
  $("engineModal").classList.remove("hidden");
  await refreshEngine();
}

function stopDownloadPolling() {
  if (state.downloadPollTimer) {
    clearInterval(state.downloadPollTimer);
    state.downloadPollTimer = null;
  }
}

async function triggerEngineDownload(target) {
  try {
    await apiFetch("/api/engine/download", {
      method: "POST",
      body: JSON.stringify({ engine: target }),
    });
    await refreshEngine();
    stopDownloadPolling();
    state.downloadPollTimer = setInterval(async () => {
      await refreshEngine();
      const eng = state.engine?.engines?.[target];
      if (eng && !eng.downloading) {
        stopDownloadPolling();
        if (eng.installed) {
          showToast(`Tải ${target} thành công!`, "ok");
        } else if (eng.download_error) {
          showToast(`Lỗi tải ${target}: ${eng.download_error}`, "err");
        }
      }
    }, 2500);
  } catch (err) {
    showToast(err.message, "err");
  }
}

function bindEvents() {
  bindSegmentedControls();
  bindTabs();

  $("searchInput").addEventListener("input", renderProfiles);
  $("filterGroup").addEventListener("change", renderProfiles);
  $("filterStatus").addEventListener("change", renderProfiles);

  $("btnNewProfile").addEventListener("click", () => populateModal(null));
  $("btnQuickCreate").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/profiles", { method: "POST", body: "{}" });
      showToast(`Đã tạo nhanh: ${res.profile.name}`, "ok");
      await refreshProfiles();
    } catch (err) {
      showToast(`Lỗi tạo nhanh: ${err.message}`, "err");
    }
  });

  $("btnCloseModal").addEventListener("click", () => $("profileModal").classList.add("hidden"));
  $("btnCancelModal").addEventListener("click", () => $("profileModal").classList.add("hidden"));

  // Update summary & conditional visibility on any input change inside modal
  $("profileModal").addEventListener("input", () => {
    syncModalConditionalFields();
    updateLiveSummary();
  });
  $("profileModal").addEventListener("change", async (e) => {
    if (e.target.id === "fOsChoice" || e.target.id === "fBrowser") {
      const curSel = getGpuSelection();
      await populateGpuSelects($("fOsChoice").value, e.target.id === "fBrowser" ? curSel.vendor : "", e.target.id === "fBrowser" ? curSel.renderer : "");
    } else if (e.target.id === "fWebglVendor") {
      const gpus = await fetchGpusForOs($("fOsChoice").value);
      refreshRendererSelect(gpus, $("fWebglVendor").value, "");
    }
    syncModalConditionalFields();
    updateLiveSummary();
  });

  document.querySelectorAll(".chip-btn[data-url]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("fStartUrl").value = btn.dataset.url;
      updateLiveSummary();
    });
  });

  document.querySelectorAll(".chip-btn[data-newtab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("fNewTabUrl").value = btn.dataset.newtab;
      updateLiveSummary();
    });
  });

  $("btnRandomSeed").addEventListener("click", () => {
    $("fSeed").value = String(Math.floor(10000 + Math.random() * 89999));
    updateLiveSummary();
  });
  $("btnRandomMac").addEventListener("click", () => {
    $("fMacAddress").value = randomMac();
    updateLiveSummary();
  });
  $("btnRandomDevice").addEventListener("click", () => {
    $("fDeviceName").value = randomDeviceName($("fOsChoice").value);
    updateLiveSummary();
  });

  $("btnRandomizeAll").addEventListener("click", async () => {
    const coresPool = ["4", "6", "8", "12", "16", "24", "32", "64"];
    const ramPool = ["4", "8", "16", "32", "64", "128", "156"];
    const screenPool = ["1366x768", "1536x864", "1600x900", "1920x1080"];
    const chosenScreen = screenPool[Math.floor(Math.random() * screenPool.length)];
    $("fSeed").value = String(Math.floor(10000 + Math.random() * 89999));
    $("fMacAddress").value = randomMac();
    $("fDeviceName").value = randomDeviceName($("fOsChoice").value);
    setCpuValue(coresPool[Math.floor(Math.random() * coresPool.length)]);
    setMemoryValue(ramPool[Math.floor(Math.random() * ramPool.length)]);
    $("fScreenPreset").value = chosenScreen;
    $("fCustomGpuEnabled").checked = false;
    $("fAllowJsGpuFallback").checked = false;
    const gpus = await fetchGpusForOs($("fOsChoice").value);
    const isFirefox = $("fBrowser").value === "firefox";
    const pool = isFirefox
      ? gpus.filter((g) => g.camoufox_native)
      : gpus.filter((g) => g.chrome_cpp_native);
    const usePool = pool.length > 0 ? pool : gpus;
    if (usePool.length > 0) {
      const pick = usePool[Math.floor(Math.random() * usePool.length)];
      await populateGpuSelects($("fOsChoice").value, pick.vendor, pick.renderer);
    }
    syncModalConditionalFields();
    updateLiveSummary();
    showToast("Đã tạo ngẫu nhiên thông số phần cứng & GPU mới", "info");
  });

  $("btnParseProxy").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/proxy/parse", {
        method: "POST",
        body: JSON.stringify({ raw: $("fProxyQuick").value }),
      });
      const c = res.connection;
      $("fProxyEnabled").checked = true;
      $("fProxyType").value = c.proxy_type;
      $("fProxyHost").value = c.proxy_host;
      $("fProxyPort").value = c.proxy_port;
      $("fProxyUser").value = c.proxy_username || "";
      $("fProxyPass").value = c.proxy_password || "";
      syncModalConditionalFields();
      updateLiveSummary();
      showToast("Đã tách thông tin Proxy", "ok");
    } catch (err) {
      showToast(err.message, "err");
    }
  });

  $("btnCheckProxy").addEventListener("click", async () => {
    const out = $("proxyTestResult");
    out.textContent = "Đang kiểm tra kết nối proxy...";
    out.className = "proxy-result";
    try {
      const res = await apiFetch("/api/proxy/check", {
        method: "POST",
        body: JSON.stringify({
          connection: {
            proxy_enabled: true,
            proxy_type: $("fProxyType").value,
            proxy_host: $("fProxyHost").value.trim(),
            proxy_port: $("fProxyPort").value.trim(),
            proxy_username: $("fProxyUser").value.trim(),
            proxy_password: $("fProxyPass").value.trim(),
          },
        }),
      });
      if (res.ok) {
        const parts = [`IP: ${res.ip}`];
        if (res.country) parts.push(`${res.city ? res.city + ", " : ""}${res.country}`);
        if (res.timezone) parts.push(`TZ: ${res.timezone}`);
        if (res.latency_ms != null) parts.push(`${res.latency_ms}ms`);
        out.textContent = parts.join(" · ");
        out.className = "proxy-result ok";
      } else {
        out.textContent = `Thất bại: ${res.error || "Không kết nối được"}`;
        out.className = "proxy-result err";
      }
    } catch (err) {
      out.textContent = `Lỗi: ${err.message}`;
      out.className = "proxy-result err";
    }
  });

  $("btnSaveOnly").addEventListener("click", async () => {
    try {
      await saveProfileFromModal();
      await refreshProfiles();
      $("profileModal").classList.add("hidden");
    } catch (err) {
      $("modalFeedback").textContent = err.message;
      $("modalFeedback").className = "feedback-msg";
    }
  });

  $("btnSaveAndLaunch").addEventListener("click", async () => {
    try {
      const profile = await saveProfileFromModal();
      await refreshProfiles();
      $("profileModal").classList.add("hidden");
      await launchProfile(profile.id);
    } catch (err) {
      $("modalFeedback").textContent = err.message;
      $("modalFeedback").className = "feedback-msg";
    }
  });

  $("btnExportCookies").addEventListener("click", async () => {
    if (!state.editingId) return;
    try {
      const fmt = $("fCookieFormat").value;
      const res = await apiFetch(
        `/api/profiles/${encodeURIComponent(state.editingId)}/cookies?format=${encodeURIComponent(fmt)}`
      );
      $("fCookiesText").value = res.text || "";
      showToast(
        res.message || `Đã đọc ${(res.cookies || []).length} cookies (${res.source})`,
        res.message ? "info" : "ok"
      );
    } catch (err) {
      showToast(`Lỗi đọc cookies: ${err.message}`, "err");
    }
  });

  $("btnCopyCookies").addEventListener("click", async () => {
    const val = $("fCookiesText").value;
    if (!val) return;
    try {
      await navigator.clipboard.writeText(val);
      showToast("Đã copy cookies", "ok");
    } catch {
      $("fCookiesText").select();
      document.execCommand("copy");
      showToast("Đã copy cookies", "ok");
    }
  });

  $("btnImportCookies").addEventListener("click", async () => {
    if (!state.editingId) return;
    try {
      const res = await apiFetch(`/api/profiles/${encodeURIComponent(state.editingId)}/cookies`, {
        method: "POST",
        body: JSON.stringify({ raw: $("fCookiesText").value }),
      });
      showToast(
        res.mode === "live"
          ? `Đã nạp trực tiếp ${res.count} cookies vào trình duyệt đang mở!`
          : `Đã lưu ${res.count} cookies vào hàng chờ (sẽ tự nạp khi mở trình duyệt).`,
        "ok"
      );
    } catch (err) {
      showToast(`Lỗi import cookies: ${err.message}`, "err");
    }
  });

  $("btnClearBrowserData").addEventListener("click", async () => {
    if (!state.editingId) return;
    if (!window.confirm("Xóa toàn bộ cookies, lịch sử, localStorage của profile này?")) return;
    try {
      await apiFetch(`/api/profiles/${encodeURIComponent(state.editingId)}/clear-data`, {
        method: "POST",
        body: "{}",
      });
      $("fCookiesText").value = "";
      showToast("Đã dọn sạch dữ liệu trình duyệt", "ok");
      await refreshProfiles();
    } catch (err) {
      showToast(err.message, "err");
    }
  });

  $("profilesBody").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-action]");
    if (!btn) return;
    const id = btn.dataset.id;
    const action = btn.dataset.action;

    if (action === "launch") {
      closeContextMenu();
      await launchProfile(id);
    } else if (action === "focus") {
      closeContextMenu();
      try {
        await apiFetch(`/api/profiles/${encodeURIComponent(id)}/focus`, { method: "POST", body: "{}" });
      } catch (err) {
        showToast(err.message, "err");
      }
    } else if (action === "stop") {
      closeContextMenu();
      await stopProfile(id);
    } else if (action === "copy-port") {
      await copyTextSafe(`http://127.0.0.1:${btn.dataset.port}`, `Đã copy http://127.0.0.1:${btn.dataset.port}`);
    } else if (action === "menu") {
      e.stopPropagation();
      if (state.activeMenuProfileId === id && !$("rowActionMenu").classList.contains("hidden")) {
        closeContextMenu();
      } else {
        openContextMenu(id, btn);
      }
    }
  });

  // Floating Row Action Menu handlers
  $("rowActionMenu").addEventListener("click", async (e) => {
    const item = e.target.closest("button[data-menu-action]");
    if (!item) return;
    const action = item.dataset.menuAction;
    const id = state.activeMenuProfileId;
    closeContextMenu();
    if (!id) return;
    const prof = state.profiles.find((p) => p.id === id);

    if (action === "pin") {
      try {
        const nextPinned = !Boolean(prof?.pinned);
        await apiFetch(`/api/profiles/${encodeURIComponent(id)}`, {
          method: "PUT",
          body: JSON.stringify({ pinned: nextPinned }),
        });
        showToast(nextPinned ? "Đã ghim profile lên đầu" : "Đã bỏ ghim profile", "ok");
        await refreshProfiles();
      } catch (err) {
        showToast(err.message, "err");
      }
    } else if (action === "edit") {
      if (prof) await populateModal(prof, "quick");
    } else if (action === "clone") {
      try {
        const res = await apiFetch(`/api/profiles/${encodeURIComponent(id)}/clone`, {
          method: "POST",
          body: JSON.stringify({ new_seed: true, copy_browser_data: false }),
        });
        showToast(`Đã nhân bản: ${res.profile.name}`, "ok");
        await refreshProfiles();
      } catch (err) {
        showToast(err.message, "err");
      }
    } else if (action === "color") {
      state.colorTargetId = id;
      $("colorTargetLabel").textContent = prof?.name || id;
      $("colorModal").classList.remove("hidden");
    } else if (action === "import-cookie") {
      if (prof) await populateModal(prof, "cookies");
    } else if (action === "export-cookie") {
      if (prof) {
        await populateModal(prof, "cookies");
        $("btnExportCookies").click();
      }
    } else if (action === "open-folder") {
      try {
        const res = await apiFetch(`/api/profiles/${encodeURIComponent(id)}/open-folder`, {
          method: "POST",
          body: "{}",
        });
        showToast(`Đã mở thư mục: ${res.path}`, "ok");
      } catch (err) {
        showToast(err.message, "err");
      }
    } else if (action === "shortcut") {
      try {
        const res = await apiFetch(`/api/profiles/${encodeURIComponent(id)}/desktop-shortcut`, {
          method: "POST",
          body: "{}",
        });
        showToast(`Đã tạo shortcut Desktop: ${res.shortcut_path}`, "ok");
      } catch (err) {
        showToast(`Lỗi tạo shortcut: ${err.message}`, "err");
      }
    } else if (action === "remote-port") {
      state.remoteTargetId = id;
      $("remotePortTargetLabel").textContent = prof?.name || id;
      $("remotePortInput").value = "9222";
      $("remotePortModal").classList.remove("hidden");
    } else if (action === "http-request") {
      openRequestModal(id, prof?.name || id);
    } else if (action === "copy-id") {
      await copyTextSafe(id, `Đã copy ID: ${id}`);
    } else if (action === "delete") {
      if (!window.confirm(`Xóa hoàn toàn profile "${prof?.name || id}" và dữ liệu trình duyệt đi kèm?`)) return;
      try {
        await apiFetch(`/api/profiles/${encodeURIComponent(id)}`, { method: "DELETE" });
        showToast("Đã xóa profile", "ok");
        await refreshProfiles();
      } catch (err) {
        showToast(err.message, "err");
      }
    }
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest("#rowActionMenu") && !e.target.closest('button[data-action="menu"]')) {
      closeContextMenu();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeContextMenu();
  });
  window.addEventListener("resize", closeContextMenu);

  // Color Modal
  $("btnCloseColorModal").addEventListener("click", () => $("colorModal").classList.add("hidden"));
  $("colorSwatches").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-color]");
    if (!btn || !state.colorTargetId) return;
    const color = btn.dataset.color || "";
    try {
      await apiFetch(`/api/profiles/${encodeURIComponent(state.colorTargetId)}`, {
        method: "PUT",
        body: JSON.stringify({ color }),
      });
      $("colorModal").classList.add("hidden");
      showToast(color ? "Đã đổi màu sắc profile" : "Đã xóa màu profile", "ok");
      await refreshProfiles();
    } catch (err) {
      showToast(err.message, "err");
    }
  });

  // Remote Port Modal
  $("btnCloseRemoteModal").addEventListener("click", () => $("remotePortModal").classList.add("hidden"));
  $("btnCancelRemoteModal").addEventListener("click", () => $("remotePortModal").classList.add("hidden"));
  $("btnConfirmRemoteLaunch").addEventListener("click", async () => {
    if (!state.remoteTargetId) return;
    const raw = $("remotePortInput").value.trim();
    const port = raw === "" ? 0 : Number(raw);
    $("remotePortModal").classList.add("hidden");
    await launchProfile(state.remoteTargetId, port);
  });

  // Workspace / Project Folder Controls
  $("btnOpenProjectFolder").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/workspace/open", { method: "POST", body: "{}" });
      showToast(`Đã mở thư mục dự án: ${res.path}`, "ok");
    } catch (err) {
      showToast(err.message, "err");
    }
  });
  $("btnOpenWorkspaceModal").addEventListener("click", openWorkspaceModal);
  $("btnCloseWorkspaceModal").addEventListener("click", () => $("workspaceModal").classList.add("hidden"));
  $("btnCancelWorkspaceModal").addEventListener("click", () => $("workspaceModal").classList.add("hidden"));
  $("wsRecentList").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-ws-path]");
    if (btn) $("wsPathInput").value = btn.dataset.wsPath;
  });
  $("btnPickFolderDialog").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/workspace/pick", { method: "POST", body: "{}" });
      if (!res.cancelled && res.path) {
        $("wsPathInput").value = res.path;
      }
    } catch (err) {
      $("workspaceFeedback").textContent = err.message;
    }
  });
  $("btnApplyWorkspace").addEventListener("click", async () => {
    const targetDir = $("wsPathInput").value.trim();
    if (!targetDir) {
      $("workspaceFeedback").textContent = "Vui lòng nhập hoặc chọn đường dẫn thư mục dự án";
      return;
    }
    try {
      let res;
      try {
        res = await apiFetch("/api/workspace/select", {
          method: "POST",
          body: JSON.stringify({ project_dir: targetDir, force_stop: false }),
        });
      } catch (err) {
        if (err.status === 409) {
          if (!window.confirm("Đang có trình duyệt mở. Đóng toàn bộ trình duyệt hiện tại và chuyển sang thư mục dự án mới?")) {
            return;
          }
          res = await apiFetch("/api/workspace/select", {
            method: "POST",
            body: JSON.stringify({ project_dir: targetDir, force_stop: true }),
          });
        } else {
          throw err;
        }
      }
      state.workspace = res;
      $("workspacePathLabel").textContent = res.project_dir;
      $("workspaceModal").classList.add("hidden");
      showToast(`Đã chuyển thư mục dự án: ${res.project_dir}`, "ok");
      await refreshProfiles();
    } catch (err) {
      $("workspaceFeedback").textContent = err.message;
    }
  });

  // Engine Modal
  $("btnOpenEngineModal").addEventListener("click", openEngineModal);
  $("btnBannerSetup").addEventListener("click", openEngineModal);
  $("btnCloseEngineModal").addEventListener("click", () => $("engineModal").classList.add("hidden"));
  $("btnDoneEngineModal").addEventListener("click", () => $("engineModal").classList.add("hidden"));
  $("btnDownloadChrome").addEventListener("click", () => triggerEngineDownload("chrome"));
  $("btnDownloadFirefox").addEventListener("click", () => triggerEngineDownload("firefox"));

  // API Gateway & MCP Modal
  $("btnOpenGatewayModal").addEventListener("click", openGatewayModal);
  $("btnCloseGatewayModal").addEventListener("click", () => $("gatewayModal").classList.add("hidden"));
  $("btnCancelGatewayModal").addEventListener("click", () => $("gatewayModal").classList.add("hidden"));
  $("gwMcpEnabled").addEventListener("change", () => {
    $("gwMcpDetails").classList.toggle("hidden", !$("gwMcpEnabled").checked);
    updateMcpPreview();
  });
  $("btnCopyGatewayUrl").addEventListener("click", () => {
    copyTextSafe($("gwApiUrl").value, `Đã copy ${$("gwApiUrl").value}`);
  });
  $("btnTestGatewayApi").addEventListener("click", testGatewayApi);
  $("btnRegenerateMcpToken").addEventListener("click", regenerateMcpToken);
  $("btnCopyMcpConfig").addEventListener("click", () => {
    copyTextSafe($("gwMcpConfigPreview").value, "Đã sao chép cấu hình MCP (.mcp.json)");
  });
  $("btnTestMcpServer").addEventListener("click", testMcpServer);
  $("btnSaveGateway").addEventListener("click", saveGatewaySettings);

  // Shared Resources Modal
  $("btnOpenResourcesModal").addEventListener("click", openResourcesModal);
  $("btnCloseResourcesModal").addEventListener("click", () => $("resourcesModal").classList.add("hidden"));
  $("btnDoneResourcesModal").addEventListener("click", () => $("resourcesModal").classList.add("hidden"));
  document.querySelectorAll("#resourcesModal .res-tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchResTab(btn.dataset.restab));
  });
  $("btnAddGroup").addEventListener("click", addGroupFromModal);
  $("btnAddProxy").addEventListener("click", addProxyFromModal);
  $("btnPickExtFolder").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/extensions/pick", { method: "POST", body: "{}" });
      if (!res.cancelled && res.path) $("resExtPath").value = res.path;
    } catch (err) {
      $("resourcesFeedback").textContent = err.message;
    }
  });
  $("btnAddExtension").addEventListener("click", addExtensionFromModal);
  $("resGroupsList").addEventListener("click", handleGroupListClick);
  $("resProxiesList").addEventListener("click", handleProxyListClick);
  $("resExtensionsList").addEventListener("click", handleExtensionListClick);
  $("resExtensionsList").addEventListener("change", handleExtensionToggle);

  // Profile HTTP Request Modal
  $("btnCloseReqModal").addEventListener("click", () => $("profileRequestModal").classList.add("hidden"));
  $("btnCancelReqModal").addEventListener("click", () => $("profileRequestModal").classList.add("hidden"));
  $("btnSendProfileRequest").addEventListener("click", sendProfileHttpRequest);
}

// ---------------- API Gateway & MCP helpers ----------------

function updateMcpPreview() {
  const mcpUrl = state.gateway?.mcp_url || `${window.location.origin}/mcp`;
  const token = $("gwMcpToken").value || "<MCP_TOKEN>";
  const cfg = {
    mcpServers: {
      antiprofile: {
        type: "http",
        url: mcpUrl,
        headers: {
          Authorization: `Bearer ${token}`,
        },
      },
    },
  };
  $("gwMcpConfigPreview").value = JSON.stringify(cfg, null, 2);
}

async function openGatewayModal() {
  $("gatewayFeedback").textContent = "";
  $("gwTestResult").textContent = "";
  $("gatewayModal").classList.remove("hidden");
  try {
    const data = await apiFetch("/api/gateway");
    state.gateway = data;
    $("gwApiUrl").value = data.api_base_url || window.location.origin;
    $("gwAllowRemote").checked = Boolean(data.allow_remote);
    $("gwPort").value = data.port ?? 9495;
    $("gwDefaultArgs").value = data.default_launch_args || "";
    $("gwMcpEnabled").checked = Boolean(data.mcp_enabled);
    $("gwMcpToken").value = data.mcp_token || "";
    $("gwMcpDetails").classList.toggle("hidden", !Boolean(data.mcp_enabled));
    updateMcpPreview();
  } catch (err) {
    $("gatewayFeedback").textContent = err.message;
  }
}

async function testGatewayApi() {
  $("gwTestResult").textContent = "Đang kiểm thử...";
  try {
    const res = await apiFetch("/api/v1");
    $("gwTestResult").textContent = res.success ? `✓ OK (${res.sender})` : `✕ ${res.message}`;
  } catch (err) {
    $("gwTestResult").textContent = `✕ ${err.message}`;
  }
}

async function regenerateMcpToken() {
  try {
    const data = await apiFetch("/api/gateway/regenerate-token", { method: "POST", body: "{}" });
    state.gateway = data;
    $("gwMcpToken").value = data.mcp_token || "";
    updateMcpPreview();
    showToast("Đã tạo lại MCP Bearer token", "ok");
  } catch (err) {
    $("gatewayFeedback").textContent = err.message;
  }
}

async function saveGatewaySettings() {
  $("gatewayFeedback").textContent = "";
  try {
    const payload = {
      port: Number($("gwPort").value) || 9495,
      allow_remote: $("gwAllowRemote").checked,
      mcp_enabled: $("gwMcpEnabled").checked,
      default_launch_args: $("gwDefaultArgs").value.trim(),
    };
    const data = await apiFetch("/api/gateway", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.gateway = data;
    updateMcpPreview();
    if (data.restart_required) {
      $("gatewayFeedback").textContent = "Đã lưu! Khởi động lại ứng dụng để áp dụng cổng mới hoặc remote access.";
      showToast("Đã lưu API Gateway (cần mở lại app để đổi cổng/remote)", "info");
    } else {
      $("gatewayFeedback").textContent = "Đã lưu cài đặt API Gateway & MCP!";
      showToast("Đã lưu cài đặt API Gateway & MCP", "ok");
    }
  } catch (err) {
    $("gatewayFeedback").textContent = err.message;
  }
}

async function testMcpServer() {
  $("gatewayFeedback").textContent = "";
  if (!$("gwMcpEnabled").checked) {
    $("gatewayFeedback").textContent = "Hãy bật switch MCP và bấm Lưu cài đặt trước khi kiểm thử.";
    return;
  }
  try {
    const token = $("gwMcpToken").value;
    const resp = await fetch("/mcp", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: 1,
        method: "initialize",
        params: { protocolVersion: "2025-06-18" },
      }),
    });
    const data = await resp.json();
    if (resp.ok && data.result?.protocolVersion) {
      $("gatewayFeedback").textContent = `✓ MCP OK · protocol ${data.result.protocolVersion}`;
      showToast("MCP Server phản hồi OK!", "ok");
    } else {
      $("gatewayFeedback").textContent = data.error?.message || data.error || `HTTP ${resp.status}`;
    }
  } catch (err) {
    $("gatewayFeedback").textContent = err.message;
  }
}

// ---------------- Shared Resources (Groups / Proxies / Extensions) ----------------

function switchResTab(tabName) {
  document.querySelectorAll("#resourcesModal .res-tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.restab === tabName));
  document.querySelectorAll("#resourcesModal .res-pane").forEach((p) => p.classList.toggle("active", p.dataset.respane === tabName));
}

async function openResourcesModal() {
  $("resourcesFeedback").textContent = "";
  $("resourcesModal").classList.remove("hidden");
  await refreshResources();
}

async function refreshResources() {
  try {
    const [gRes, pRes, eRes] = await Promise.all([
      apiFetch("/api/groups"),
      apiFetch("/api/proxies"),
      apiFetch("/api/extensions"),
    ]);
    renderGroupsList(gRes.groups || []);
    renderProxiesList(pRes.proxies || []);
    renderExtensionsList(eRes.extensions || []);
  } catch (err) {
    $("resourcesFeedback").textContent = err.message;
  }
}

function renderGroupsList(groups) {
  const box = $("resGroupsList");
  if (!groups.length) {
    box.innerHTML = `<div class="hint">Chưa có group nào.</div>`;
    return;
  }
  box.innerHTML = groups
    .map(
      (g) => `<div class="res-item">
        <div class="res-item-main">
          <div class="res-item-title">${escapeHtml(g.name)}</div>
          <div class="res-item-sub">ID: ${escapeHtml(g.id)}</div>
        </div>
        <div class="btn-group">
          <button type="button" class="btn btn-soft btn-sm" data-grp-act="copy" data-id="${escapeHtml(g.id)}">Copy ID</button>
          <button type="button" class="btn btn-danger-soft btn-sm" data-grp-act="delete" data-id="${escapeHtml(g.id)}">Xóa</button>
        </div>
      </div>`
    )
    .join("");
}

function renderProxiesList(proxies) {
  const box = $("resProxiesList");
  if (!proxies.length) {
    box.innerHTML = `<div class="hint">Chưa có proxy dùng chung nào.</div>`;
    return;
  }
  box.innerHTML = proxies
    .map(
      (p) => `<div class="res-item">
        <div class="res-item-main">
          <div class="res-item-title">${escapeHtml(p.raw_proxy)}</div>
          <div class="res-item-sub">ID: ${escapeHtml(p.id)}</div>
        </div>
        <div class="btn-group">
          <button type="button" class="btn btn-soft btn-sm" data-px-act="copy" data-raw="${escapeHtml(p.raw_proxy)}">Copy Proxy</button>
          <button type="button" class="btn btn-danger-soft btn-sm" data-px-act="delete" data-id="${escapeHtml(p.id)}">Xóa</button>
        </div>
      </div>`
    )
    .join("");
}

function renderExtensionsList(exts) {
  const box = $("resExtensionsList");
  if (!exts.length) {
    box.innerHTML = `<div class="hint">Chưa đăng ký unpacked extension nào.</div>`;
    return;
  }
  box.innerHTML = exts
    .map(
      (e) => `<div class="res-item">
        <div class="res-item-main">
          <div class="res-item-title">${escapeHtml(e.name)} <span class="hint">v${escapeHtml(e.version)}</span></div>
          <div class="res-item-sub">${escapeHtml(e.path)}</div>
        </div>
        <div class="btn-group" style="align-items: center;">
          <label class="switch">
            <input type="checkbox" class="ext-toggle" data-id="${escapeHtml(e.id)}" ${e.is_active ? "checked" : ""} />
            <span class="switch-ui"></span>
          </label>
          <button type="button" class="btn btn-danger-soft btn-sm" data-ext-act="delete" data-id="${escapeHtml(e.id)}">Xóa</button>
        </div>
      </div>`
    )
    .join("");
}

async function addGroupFromModal() {
  const name = $("resGroupName").value.trim();
  if (!name) return;
  try {
    await apiFetch("/api/groups", { method: "POST", body: JSON.stringify({ name }) });
    $("resGroupName").value = "";
    await refreshResources();
    showToast("Đã thêm group", "ok");
  } catch (err) {
    $("resourcesFeedback").textContent = err.message;
  }
}

async function handleGroupListClick(e) {
  const btn = e.target.closest("button[data-grp-act]");
  if (!btn) return;
  const { grpAct, id } = btn.dataset;
  if (grpAct === "copy") {
    await copyTextSafe(id, `Đã copy Group ID: ${id}`);
  } else if (grpAct === "delete") {
    try {
      await apiFetch(`/api/groups/${encodeURIComponent(id)}/delete`, { method: "POST", body: "{}" });
      await refreshResources();
    } catch (err) {
      $("resourcesFeedback").textContent = err.message;
    }
  }
}

async function addProxyFromModal() {
  const raw = $("resProxyRaw").value.trim();
  if (!raw) return;
  try {
    await apiFetch("/api/proxies", { method: "POST", body: JSON.stringify({ raw_proxy: raw }) });
    $("resProxyRaw").value = "";
    await refreshResources();
    showToast("Đã lưu proxy vào kho", "ok");
  } catch (err) {
    $("resourcesFeedback").textContent = err.message;
  }
}

async function handleProxyListClick(e) {
  const btn = e.target.closest("button[data-px-act]");
  if (!btn) return;
  const { pxAct, id, raw } = btn.dataset;
  if (pxAct === "copy") {
    await copyTextSafe(raw, "Đã copy chuỗi Proxy");
  } else if (pxAct === "delete") {
    try {
      await apiFetch(`/api/proxies/${encodeURIComponent(id)}/delete`, { method: "POST", body: "{}" });
      await refreshResources();
    } catch (err) {
      $("resourcesFeedback").textContent = err.message;
    }
  }
}

async function addExtensionFromModal() {
  const path = $("resExtPath").value.trim();
  if (!path) return;
  try {
    await apiFetch("/api/extensions", { method: "POST", body: JSON.stringify({ path }) });
    $("resExtPath").value = "";
    await refreshResources();
    showToast("Đã thêm Extension", "ok");
  } catch (err) {
    $("resourcesFeedback").textContent = err.message;
  }
}

async function handleExtensionListClick(e) {
  const btn = e.target.closest("button[data-ext-act='delete']");
  if (!btn) return;
  try {
    await apiFetch(`/api/extensions/${encodeURIComponent(btn.dataset.id)}/delete`, { method: "POST", body: "{}" });
    await refreshResources();
  } catch (err) {
    $("resourcesFeedback").textContent = err.message;
  }
}

async function handleExtensionToggle(e) {
  const chk = e.target.closest("input.ext-toggle");
  if (!chk) return;
  try {
    await apiFetch(`/api/extensions/${encodeURIComponent(chk.dataset.id)}/state`, {
      method: "POST",
      body: JSON.stringify({ active: chk.checked }),
    });
    showToast(chk.checked ? "Đã bật extension" : "Đã tắt extension", "ok");
  } catch (err) {
    $("resourcesFeedback").textContent = err.message;
  }
}

// ---------------- Profile HTTP Request Modal ----------------

function openRequestModal(profileId, name) {
  state.reqTargetId = profileId;
  $("reqTargetLabel").textContent = name || profileId;
  $("reqFeedback").textContent = "";
  $("reqMetaBadge").textContent = "";
  $("reqResponseOut").value = "";
  $("profileRequestModal").classList.remove("hidden");
}

async function sendProfileHttpRequest() {
  if (!state.reqTargetId) return;
  $("reqFeedback").textContent = "";
  $("reqMetaBadge").textContent = "Đang gửi...";
  $("reqResponseOut").value = "";
  try {
    const payload = {
      method: $("reqMethod").value,
      url: $("reqUrl").value.trim(),
      include_cookies: $("reqIncludeCookies").checked,
      body: $("reqBody").value.trim() || null,
    };
    const res = await apiFetch(`/api/profiles/${encodeURIComponent(state.reqTargetId)}/request`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    $("reqMetaBadge").textContent = `HTTP ${res.status_code} · ${res.time_ms} ms`;
    $("reqResponseOut").value = res.body || "";
  } catch (err) {
    $("reqMetaBadge").textContent = "";
    $("reqFeedback").textContent = err.message;
  }
}

async function init() {
  bindEvents();
  await Promise.all([refreshWorkspace(), refreshEngine(), refreshProfiles()]);
  setInterval(refreshProfiles, 3000);
}

init();
