const $ = (id) => document.getElementById(id);

const state = {
  current: null,
  lastFileData: null,
  monitorRunning: false,
  monitorSeq: 0,
  pendingResult: null,
  pollTimer: null,
  windowsLoaded: false,
  showOverlay: false,
  calData: null,
  calRecognized: null,
  llmCommentEnabled: false,
  cardCounter: null,
};

const seatName = { self: "你", left: "左家", right: "右家", unknown: "未知", none: "无 / 领出" };
const stageName = { play: "出牌阶段", bidding: "夺权阶段", waiting: "等待 / 预判" };
const actionName = {
  play: "出牌",
  pass: "放弃",
  review: "先核对牌面",
  bid: "建议夺权",
  bid_cautious: "可谨慎夺权",
  skip_bid: "暂不夺权",
  waiting: "等待轮到你出牌",
  no_play: "无牌可出 · 跳过决策",
};

function displayRank(rank) {
  if (rank === "SJ") return "小王";
  if (rank === "BJ") return "大王";
  return rank;
}

function cardLabel(detail, fallbackRank) {
  if (detail && detail.text) return detail.text;
  return displayRank(fallbackRank || "");
}

function setLoading(loading) {
  $("loading").hidden = !loading;
}

async function postJSON(url, payload) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `请求失败：${response.status}`);
  return data;
}

function makeChip(detail, fallbackRank) {
  const chip = document.createElement("span");
  chip.className = "card-chip";
  const rank = detail?.rank || fallbackRank;
  if (detail?.red || rank === "BJ") chip.classList.add("red");
  if (rank === "SJ" || rank === "BJ") {
    chip.classList.add("joker");
    if (rank === "SJ") chip.classList.add("small");
  }
  if (detail?.uncertain) chip.classList.add("uncertain");
  chip.textContent = cardLabel(detail, fallbackRank);
  if (detail && typeof detail.confidence === "number") {
    const bar = document.createElement("span");
    bar.className = "conf-bar";
    const fill = document.createElement("i");
    fill.style.width = `${Math.max(8, Math.round(detail.confidence * 100))}%`;
    bar.appendChild(fill);
    chip.appendChild(bar);
    chip.title = `置信度 ${(detail.confidence * 100).toFixed(0)}%`;
  }
  return chip;
}

function renderCards(containerId, ranks, details) {
  const container = $(containerId);
  container.replaceChildren();
  if (!ranks || !ranks.length) {
    const empty = document.createElement("span");
    empty.className = "muted";
    empty.textContent = "无";
    container.appendChild(empty);
    return;
  }
  ranks.forEach((rank, index) => container.appendChild(makeChip(details?.[index], rank)));
}

function renderList(id, items, severityKey) {
  const list = $(id);
  list.replaceChildren();
  const values = items && items.length ? items : ["暂无"];
  values.forEach((item) => {
    const li = document.createElement("li");
    li.textContent = typeof item === "string" ? item : item.message;
    if (severityKey && typeof item === "object") li.classList.add(`severity-${item[severityKey] || "low"}`);
    list.appendChild(li);
  });
}

function topText(current) {
  if (current.top_hidden) return "背面（未揭晓）";
  if (!current.top_cards || !current.top_cards.length) return "未识别";
  return current.top_cards.map(displayRank).join(" ");
}

function renderAdvice(advice) {
  const recommendation = $("recommendation");
  const rec = advice?.recommended;
  recommendation.classList.remove("empty", "review", "pass", "waiting", "no-play");
  if (!rec) {
    recommendation.classList.add("empty");
    recommendation.querySelector("strong").textContent = "等待实时画面";
    recommendation.querySelector("p").textContent = "监控开启并完成识别后，这里会显示出牌、放弃或保守核对建议。";
    $("legalCount").textContent = "—";
  } else {
    if (rec.action === "review") recommendation.classList.add("review");
    if (rec.action === "pass") recommendation.classList.add("pass");
    if (rec.action === "waiting") recommendation.classList.add("waiting");
    if (rec.action === "no_play") recommendation.classList.add("no-play");
    recommendation.querySelector("strong").textContent = rec.text || actionName[rec.action] || "—";
    recommendation.querySelector("p").textContent = rec.reason || "暂无说明";
    $("legalCount").textContent = `合法方案 ${advice.legal_move_count ?? 0}`;
  }

  const conditional = $("conditional");
  if (advice?.conditional_recommendation) {
    const item = advice.conditional_recommendation;
    conditional.hidden = false;
    conditional.textContent = `条件建议：若校正后确认无误，${item.text}${item.reason ? `。${item.reason}` : ""}`;
  } else {
    conditional.hidden = true;
    conditional.textContent = "";
  }

  renderList("reasons", advice?.reasons || []);
  renderList("risks", advice?.risks || []);

  const alternatives = $("alternatives");
  alternatives.replaceChildren();
  const items = advice?.alternatives || [];
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "暂无";
    alternatives.appendChild(empty);
  } else {
    items.slice(0, 4).forEach((item) => {
      const card = document.createElement("div");
      card.className = "alt-card";
      const title = document.createElement("strong");
      title.textContent = item.text || actionName[item.action] || "备选";
      const reason = document.createElement("small");
      reason.textContent = item.reason || "";
      card.append(title, reason);
      alternatives.appendChild(card);
    });
  }
}

function renderUncertainties(items) {
  renderList("uncertainties", items || [], "severity");
}

function renderState(current) {
  $("stageText").textContent = stageName[current.stage] || "未知";
  $("turnText").textContent = current.stage === "bidding"
    ? "夺权判定"
    : current.no_play ? "无牌可出"
      : current.own_turn ? "轮到我出牌" : "等待他人出牌";
  $("landlordText").textContent = seatName[current.landlord] || "未知";
  $("targetText").textContent = seatName[current.target_seat] || "未知";
  const orderBasis = $("orderBasis");
  orderBasis.hidden = !current.target_basis;
  orderBasis.textContent = current.target_basis || "";
  $("topText").textContent = topText(current);
  $("legalCount").textContent = `合法方案 ${current.advice?.legal_move_count ?? 0}`;

  renderCards("handCards", current.hand, current.hand_detail);
  renderCards("leftCards", current.played?.left, current.played_detail?.left);
  renderCards("selfCards", current.played?.self, current.played_detail?.self);
  renderCards("rightCards", current.played?.right, current.played_detail?.right);

  const confidence = current.hand_detail?.length
    ? Math.round((current.hand_detail.reduce((sum, item) => sum + (item.confidence || 0), 0) / current.hand_detail.length) * 100)
    : null;
  $("handConfidence").textContent = confidence === null ? "手动校正" : `平均置信度 ${confidence}%`;
  $("leftPass").textContent = current.passed?.left ? "已放弃" : current.played?.left?.length ? "有可见牌" : "无可见牌";
  $("selfPass").textContent = current.passed?.self ? "已放弃" : current.played?.self?.length ? "有可见牌" : "无可见牌";
  $("rightPass").textContent = current.passed?.right ? "已放弃" : current.played?.right?.length ? "有可见牌" : "无可见牌";

  $("handInput").value = (current.hand || []).map(displayRank).join(" ");
  $("leftInput").value = (current.played?.left || []).map(displayRank).join(" ");
  $("selfInput").value = (current.played?.self || []).map(displayRank).join(" ");
  $("rightInput").value = (current.played?.right || []).map(displayRank).join(" ");
  $("leftCount").value = current.counts?.left ?? "";
  $("rightCount").value = current.counts?.right ?? "";
  $("selfCount").value = current.counts?.self ?? "";
  $("landlordSelect").value = current.landlord || "unknown";
  $("targetSelect").value = current.target_seat || "none";
  $("stageSelect").value = current.stage || "play";
  $("ownTurn").checked = Boolean(current.own_turn);
  $("noPlay").checked = Boolean(current.no_play);
}

function renderCardCounter(data) {
  if (!data) return;
  state.cardCounter = data;
  $("counterTurns").textContent = `${data.turns || 0} 手`;
  $("counterPlayed").textContent = `${data.total_played || 0} 张`;
  $("counterUnseen").textContent = `${data.unseen_total ?? "—"} 张`;
  $("counterOpponents").textContent = data.opponent_total != null ? `${data.opponent_total} 张` : "—";

  const chips = (containerId, items, emptyText) => {
    const box = $(containerId);
    box.replaceChildren();
    if (!items || !items.length) {
      const span = document.createElement("span");
      span.className = "muted";
      span.textContent = emptyText;
      box.appendChild(span);
      return;
    }
    items.forEach((item) => {
      const chip = document.createElement("span");
      chip.className = "counter-chip";
      chip.textContent = typeof item === "string" ? item : item.text || `${item.rank} ${item.count}`;
      box.appendChild(chip);
    });
  };
  chips("highUnseen", Object.entries(data.high_unseen || {}).map(([rank, count]) => `${rank} × ${count}`), "暂无数据");
  chips("possibleBombs", (data.possible_bombs || []).map((item) => item.text), "暂未发现可能成炸弹的点数");

  const grid = $("unseenGrid");
  grid.replaceChildren();
  const ranks = Object.entries(data.unseen_by_rank || {});
  if (!ranks.length) {
    const span = document.createElement("span");
    span.className = "muted";
    span.textContent = "暂无数据";
    grid.appendChild(span);
  } else {
    ranks.forEach(([rank, count]) => {
      const cell = document.createElement("div");
      cell.className = "counter-rank";
      const label = document.createElement("small");
      label.textContent = displayRank(rank);
      const value = document.createElement("strong");
      value.textContent = String(count);
      cell.append(label, value);
      grid.appendChild(cell);
    });
  }

  renderList("playLog", (data.history || []).map((item) => {
    const seat = seatName[item.seat] || item.seat;
    return `${item.index}. ${seat} · ${item.text || "无"}（${item.type_name || "未知"}）`;
  }));
}

function applyResult(result, preserveVisualState = false) {
  const incoming = result.state || {};
  state.current = preserveVisualState && state.current
    ? { ...state.current, ...incoming, hand_detail: incoming.hand_detail || state.current.hand_detail, played_detail: incoming.played_detail || state.current.played_detail, top_detail: incoming.top_detail || state.current.top_detail, top_hidden: state.current.top_hidden }
    : incoming;
  renderState(state.current);
  renderAdvice(state.current.advice);
  renderUncertainties(result.uncertainties || []);
  if (result.card_counter) renderCardCounter(result.card_counter);
}

async function analyzeImageData(dataUrl) {
  setLoading(true);
  try {
    const result = await postJSON("/api/analyze", { image: dataUrl });
    applyResult(result);
  } catch (error) {
    alert(error.message);
  } finally {
    setLoading(false);
  }
}

async function handleFile(file) {
  if (!file) return;
  if (state.monitorRunning) await stopMonitor(true);
  if (!file.type.startsWith("image/")) {
    alert("请选择图片文件。");
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    state.lastFileData = reader.result;
    $("preview").src = reader.result;
    $("preview").hidden = false;
    $("emptyState").hidden = true;
    analyzeImageData(reader.result);
  };
  reader.readAsDataURL(file);
}

async function reanalyze() {
  if (!state.current) {
    alert("请先导入截图。");
    return;
  }
  const corrected = {
    hand_text: $("handInput").value,
    left_text: $("leftInput").value,
    self_text: $("selfInput").value,
    right_text: $("rightInput").value,
    count_left: $("leftCount").value,
    count_right: $("rightCount").value,
    count_self: $("selfCount").value,
    landlord: $("landlordSelect").value,
    target_seat: $("targetSelect").value,
    stage: $("stageSelect").value,
    own_turn: $("ownTurn").checked && $("stageSelect").value !== "waiting",
    no_play: $("noPlay").checked,
  };
  try {
    const result = await postJSON("/api/reanalyze", { state: corrected });
    applyResult(result, true);
  } catch (error) {
    alert(error.message);
  }
}

async function loadSample(number) {
  if (state.monitorRunning) await stopMonitor(true);
  setLoading(true);
  try {
    const result = await postJSON("/api/sample", { sample: number });
    state.lastFileData = null;
    $("preview").src = `/sample-image/${number}?t=${Date.now()}`;
    $("preview").hidden = false;
    $("emptyState").hidden = true;
    applyResult(result);
  } catch (error) {
    alert(error.message);
  } finally {
    setLoading(false);
  }
}

$("fileInput").addEventListener("change", (event) => handleFile(event.target.files[0]));
$("reanalyzeButton").addEventListener("click", reanalyze);

async function newGame() {
  try {
    const status = await postJSON("/api/new-game", {});
    state.current = null;
    state.lastFileData = null;
    state.pendingResult = null;
    state.monitorSeq = 0;
    $("fileInput").value = "";
    $("preview").hidden = true;
    $("emptyState").hidden = false;
    $("liveTag").hidden = true;
    renderAdvice(null);
    renderUncertainties([]);
    renderMonitor(status);
    renderComment(status.comment);
    if (status.card_counter) renderCardCounter(status.card_counter);
    schedulePoll();
  } catch (error) {
    $("monitorError").hidden = false;
    $("monitorError").textContent = `新开一局失败：${error.message}`;
  }
}

$("newGameButton").addEventListener("click", newGame);
$("clearButton").addEventListener("click", newGame);
$("counterResetButton").addEventListener("click", async () => {
  try {
    renderCardCounter(await postJSON("/api/card-counter/reset", {}));
  } catch (error) {
    $("monitorError").hidden = false;
    $("monitorError").textContent = `清空记牌失败：${error.message}`;
  }
});

["dragenter", "dragover"].forEach((name) => $("dropZone").addEventListener(name, (event) => {
  event.preventDefault();
  $("dropZone").classList.add("dragging");
}));
["dragleave", "drop"].forEach((name) => $("dropZone").addEventListener(name, (event) => {
  event.preventDefault();
  $("dropZone").classList.remove("dragging");
}));
$("dropZone").addEventListener("drop", (event) => handleFile(event.dataTransfer.files[0]));
document.querySelectorAll("[data-sample]").forEach((button) => {
  button.addEventListener("click", () => loadSample(Number(button.dataset.sample)));
});

/* ---------------- 实时监控 ---------------- */

async function getJSON(url) {
  const response = await fetch(url, { cache: "no-store" });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `请求失败：${response.status}`);
  return data;
}

function monitorConfig() {
  return {
    hwnd: Number($("windowSelect").value),
    interval: Number($("intervalSelect").value),
    mode: $("captureMode").value,
    area: $("captureArea").value,
    fit: $("captureFit").value,
    sensitivity: $("sensitivitySelect").value,
  };
}

function isEditingCorrection() {
  const active = document.activeElement;
  if (!active || !["INPUT", "SELECT", "TEXTAREA"].includes(active.tagName)) return false;
  return Boolean(document.querySelector(".recognition-panel")?.contains(active));
}

async function loadWindows() {
  try {
    const data = await getJSON("/api/windows");
    const select = $("windowSelect");
    const previous = select.value;
    select.replaceChildren();
    const demo = document.createElement("option");
    demo.value = String(data.demo_hwnd);
    demo.textContent = data.supported === false
      ? "演示模式（循环播放实机截图；当前系统不支持捕获真实窗口）"
      : "演示模式（循环播放 4 张实机截图，无需游戏窗口）";
    select.appendChild(demo);
    if (data.supported === false) {
      const notice = data.message || "当前系统不支持实时窗口捕获，请使用演示模式或截图导入 / 视频校准工具。";
      $("monitorError").hidden = false;
      $("monitorError").textContent = notice;
      $("startButton").title = notice;
    }
    (data.windows || []).forEach((item) => {
      const option = document.createElement("option");
      option.value = String(item.hwnd);
      option.textContent = `${item.title.slice(0, 46)}  [${item.client_rect[0]}×${item.client_rect[1]}]`;
      select.appendChild(option);
    });
    if (previous && [...select.options].some((option) => option.value === previous)) select.value = previous;
    state.windowsLoaded = true;
  } catch (error) {
    $("monitorError").hidden = false;
    $("monitorError").textContent = `窗口列表读取失败：${error.message}`;
  }
}

function renderMonitor(status) {
  const editing = isEditingCorrection();
  const auto = $("autoApply").checked;
  state.monitorRunning = status.running;
  const badge = $("monitorBadge");
  badge.className = "badge " + (status.running ? (editing || !auto ? "paused" : "live") : "idle");
  badge.textContent = status.running ? (editing ? "编辑中 · 暂缓覆盖" : auto ? "监控中" : "已暂停覆盖") : "已停止";

  $("startButton").textContent = status.running ? "应用设置并重启识别" : "开始监控";
  $("stopButton").disabled = !status.running;
  $("analyzeNowButton").disabled = !status.running;
  const align = status.result?.diagnostics?.alignment;
  const alignText = align
    ? ` · 对齐 ${align.method}${align.content_fraction != null ? ` ${Math.round(align.content_fraction * 100)}%` : ""}${align.scale_disagreement > 0.08 ? " (比例异常)" : ""}`
    : "";
  $("monitorStats").textContent = status.running || status.frames
    ? `捕获 ${status.frames} 帧 · 分析 ${status.analyses} 次 · 最近 ${status.last_change || "—"} · 耗时 ${status.last_cost_ms}ms · ${status.window_title || "—"}${status.capture_mode_used ? ` [${status.capture_mode_used}]` : ""}${alignText}`
    : "尚未开始";

  const errorBox = $("monitorError");
  if (status.last_error) {
    errorBox.hidden = false;
    errorBox.textContent = `捕获提示：${status.last_error}`;
  } else {
    errorBox.hidden = true;
  }

  const list = $("monitorLog");
  list.replaceChildren();
  const entries = status.log || [];
  if (!entries.length) {
    const li = document.createElement("li");
    li.textContent = "暂无";
    list.appendChild(li);
  } else {
    entries.forEach((entry) => {
      const li = document.createElement("li");
      li.className = `kind-${entry.kind || "info"}`;
      li.textContent = `${entry.time}  ${entry.text}`;
      list.appendChild(li);
    });
  }

  if (status.card_counter) renderCardCounter(status.card_counter);

  const changed = status.seq !== state.monitorSeq;
  state.monitorSeq = status.seq;
  if (changed && status.frame_url) {
    const src = state.showOverlay ? "/api/monitor/overlay" : status.frame_url;
    const join = src.includes("?") ? "&" : "?";
    $("preview").src = `${src}${join}t=${Date.now()}`;
    $("preview").hidden = false;
    $("emptyState").hidden = true;
    $("liveTag").hidden = !status.running;
  }
  if (!status.running) $("liveTag").hidden = true;

  if (changed && status.result) {
    if (status.running && (!auto || editing)) {
      state.pendingResult = status.result;   // 编辑/暂停期间暂存，恢复后补上
    } else {
      state.pendingResult = null;
      applyResult(status.result);
    }
  } else if (state.pendingResult && status.running && auto && !editing) {
    applyResult(state.pendingResult);
    state.pendingResult = null;
  }
}

/* ---------------- 本地模型短点评（异步、可选） ---------------- */

function renderComment(status) {
  if (!status) return;
  state.llmCommentEnabled = Boolean(status.enabled);
  $("llmCommentToggle").checked = Boolean(status.enabled);
  $("llmCommentModel").disabled = !status.enabled;
  if (document.activeElement !== $("llmCommentModel") && status.model) {
    $("llmCommentModel").value = status.model;
  }
  const box = $("llmComment");
  box.hidden = !status.enabled;
  $("llmCommentRefresh").hidden = !status.enabled || !state.current;
  if (!status.enabled) return;

  const badge = $("llmCommentBadge");
  const text = $("llmCommentText");
  const meta = $("llmCommentMeta");
  if (status.comment?.text) {
    badge.className = "badge live";
    badge.textContent = "已生成";
    text.className = "";
    text.textContent = `“${status.comment.text}”`;
    meta.textContent = `由 ${status.comment.model || status.model} 生成 · 仅供参考，以规则建议为准`;
  } else if (status.pending) {
    badge.className = "badge paused";
    badge.textContent = "生成中";
    text.className = "muted";
    text.textContent = "本地模型正在补充策略点评…不影响上方规则建议。";
    meta.textContent = "";
  } else if (status.error) {
    badge.className = "badge paused";
    badge.textContent = "已回退规则";
    text.className = "muted";
    text.textContent = status.error;
    meta.textContent = "";
  } else {
    badge.className = "badge idle";
    badge.textContent = "等待局面";
    text.className = "muted";
    text.textContent = "识别到新的局面后自动生成一句点评。";
    meta.textContent = "";
  }
}

async function pushCommentConfig() {
  const payload = {
    enabled: $("llmCommentToggle").checked,
    model: $("llmCommentModel").value.trim() || "qwen2.5:3b-instruct",
  };
  try {
    renderComment(await postJSON("/api/llm-comment/config", payload));
  } catch (error) {
    $("monitorError").hidden = false;
    $("monitorError").textContent = `短点评设置失败：${error.message}`;
  }
}

$("llmCommentToggle").addEventListener("change", pushCommentConfig);
$("llmCommentModel").addEventListener("change", pushCommentConfig);
$("llmCommentRefresh").addEventListener("click", async () => {
  try {
    renderComment(await postJSON("/api/llm-comment/refresh", {}));
  } catch (error) {
    $("monitorError").hidden = false;
    $("monitorError").textContent = `短点评生成失败：${error.message}`;
  }
});

async function pollStatus() {
  try {
    // 带上已知序号：监控结果没变时服务端不再重复下发完整识别结果，轮询更轻。
    const [status, comment] = await Promise.all([
      getJSON(`/api/monitor/status?since=${state.monitorSeq}`),
      getJSON("/api/llm-comment"),
    ]);
    renderMonitor(status);
    renderComment(comment);
  } catch (error) {
    $("monitorBadge").className = "badge idle";
    $("monitorBadge").textContent = "服务未响应";
  } finally {
    schedulePoll();
  }
}

function schedulePoll() {
  clearTimeout(state.pollTimer);
  // 监控运行时 0.8s 一次；停止时放慢到 2.5s，避免空闲页面持续高频轮询。
  state.pollTimer = setTimeout(pollStatus, state.monitorRunning ? 800 : 2500);
}

async function startMonitor() {
  $("monitorError").hidden = true;
  try {
    renderMonitor(await postJSON("/api/monitor/start", { config: monitorConfig() }));
    schedulePoll();
  } catch (error) {
    $("monitorError").hidden = false;
    $("monitorError").textContent = error.message;
  }
}

async function stopMonitor(silent = false) {
  try {
    renderMonitor(await postJSON("/api/monitor/stop", {}));
  } catch (error) {
    if (!silent) {
      $("monitorError").hidden = false;
      $("monitorError").textContent = error.message;
    }
  }
}

async function pushConfig() {
  if (!state.monitorRunning) return;
  try {
    renderMonitor(await postJSON("/api/monitor/config", { config: monitorConfig() }));
  } catch (error) {
    $("monitorError").hidden = false;
    $("monitorError").textContent = error.message;
  }
}

$("overlayToggle").addEventListener("click", () => {
  state.showOverlay = !state.showOverlay;
  $("overlayToggle").textContent = state.showOverlay ? "隐藏识别框" : "显示识别框";
  if (state.showOverlay) {
    $("preview").src = `/api/monitor/overlay?t=${Date.now()}`;
    $("preview").hidden = false;
    $("emptyState").hidden = true;
  } else {
    getJSON("/api/monitor/status").then((status) => {
      if (status.frame_url) $("preview").src = `${status.frame_url}&t=${Date.now()}`;
    });
  }
});
$("refreshWindows").addEventListener("click", loadWindows);
$("startButton").addEventListener("click", startMonitor);
$("stopButton").addEventListener("click", () => stopMonitor());
$("analyzeNowButton").addEventListener("click", async () => {
  try {
    renderMonitor(await postJSON("/api/monitor/analyze-now", {}));
  } catch (error) {
    $("monitorError").hidden = false;
    $("monitorError").textContent = error.message;
  }
});
["captureMode", "captureArea", "captureFit", "intervalSelect", "sensitivitySelect", "windowSelect"].forEach((id) => {
  $(id).addEventListener("change", pushConfig);
});

async function loadSamples() {
  // samples/ 不入库（便携包才带示例图）：源码目录里没有示例图时隐藏按钮，避免点了报错。
  try {
    const data = await getJSON("/api/samples");
    const available = new Set(data.samples || []);
    let any = false;
    document.querySelectorAll("[data-sample]").forEach((button) => {
      const ok = available.has(Number(button.dataset.sample));
      button.hidden = !ok;
      if (ok) any = true;
    });
    const row = document.querySelector(".sample-row");
    if (row && !any) row.hidden = true;
  } catch (error) {
    // 示例图探测失败不影响其它功能
  }
}

loadWindows().then(pollStatus);
loadSamples();
getJSON("/api/llm-comment").then(renderComment).catch(() => {});

/* ---------------- 截图导入校准 ---------------- */

function calLabels(details, ranks) {
  return (ranks || []).map((rank, index) => {
    const detail = details?.[index];
    if (!detail) return rank === "SJ" ? "小王" : rank === "BJ" ? "大王" : rank;
    if (detail.rank === "SJ" || detail.rank === "BJ") return detail.rank;
    return detail.suit && detail.suit !== "?" ? detail.rank + detail.suit : detail.rank;
  });
}

const calText = (value) => Array.isArray(value) ? (value.join(" ") || "无") : (value ?? "—");

function calRecognizedText(result) {
  const s = result?.state;
  if (!s) return "—";
  const played = ["left", "self", "right"].map((seat) =>
    `${seatName[seat]}出牌 ${calLabels(s.played_detail?.[seat], s.played?.[seat]).join(" ") || "无"}`);
  return [
    `手牌 ${calLabels(s.hand_detail, s.hand).join(" ") || "无"}`,
    `顶部 ${s.top_hidden ? "背面" : calLabels(s.top_detail, s.top_cards).join(" ") || "无"}`,
    ...played,
    `牌数 左${s.counts?.left ?? "?"} / 右${s.counts?.right ?? "?"} / 我${s.counts?.self ?? "?"}`,
  ].join("　|　");
}

async function loadCalStatus() {
  try {
    const data = await getJSON("/api/calibrate/status");
    const badge = $("calStatus");
    badge.textContent = data.annotations
      ? `已有 ${data.annotations} 张用户校准 · 模板 ${data.templates} 个`
      : `模板 ${data.templates} 个 · 尚无用户校准`;
    badge.className = "badge " + (data.annotations ? "live" : "idle");
  } catch (error) {
    $("calStatus").textContent = "校准状态不可用";
  }
}

function showCalImage(dataUrl) {
  state.calData = dataUrl;
  $("calPreview").src = dataUrl;
  $("calPreview").hidden = false;
  $("calEmpty").hidden = true;
  $("calResult").hidden = true;
}

async function analyzeCalImage(dataUrl) {
  try {
    const result = await postJSON("/api/analyze", { image: dataUrl });
    state.calRecognized = result;
    $("calRecognized").textContent = calRecognizedText(result);
  } catch (error) {
    state.calRecognized = null;
    $("calRecognized").textContent = `识别失败：${error.message}`;
  }
}

async function handleCalFile(file) {
  if (!file) return;
  if (!file.type.startsWith("image/")) {
    alert("请选择图片文件。");
    return;
  }
  const reader = new FileReader();
  reader.onload = async () => {
    showCalImage(reader.result);
    $("calMessage").textContent = "正在自动识别，可据此改成正确牌面…";
    await analyzeCalImage(reader.result);
    $("calMessage").textContent = "请核对并填写正确牌面，然后提交校准。";
  };
  reader.readAsDataURL(file);
}

function calTruth() {
  return {
    hand: $("calHand").value,
    top: $("calTop").value,
    played_left: $("calPlayedLeft").value,
    played_self: $("calPlayedSelf").value,
    played_right: $("calPlayedRight").value,
    count_left: $("calCountLeft").value,
    count_self: $("calCountSelf").value,
    count_right: $("calCountRight").value,
    landlord: $("calLandlord").value,
    stage: $("calStage").value,
    target_seat: $("calTarget").value,
    top_hidden: $("calTopHidden").checked,
    note: $("calNote").value,
  };
}

function calRow(label, value) {
  const row = document.createElement("div");
  row.className = "cal-row";
  const name = document.createElement("span");
  name.textContent = label;
  const content = document.createElement("b");
  content.textContent = value;
  row.append(name, content);
  return row;
}

function renderCalResult(data) {
  const box = $("calResult");
  box.replaceChildren();
  box.hidden = false;
  const summary = data.summary || {};
  const title = document.createElement("h3");
  title.textContent = `校准完成 · ${summary.name || ""}`;
  box.appendChild(title);
  box.appendChild(calRow("新增模板", `${summary.templates_added ?? 0} 个（其中数字 ${summary.digit_templates_added ?? 0} 个）`));
  box.appendChild(calRow("模板库 / 校准集", `${summary.total_templates ?? 0} 个模板 · ${summary.total_annotations ?? 0} 张标注`));
  box.appendChild(calRow("画面对齐", `${summary.alignment?.method || "—"} · 内容占比 ${summary.alignment?.content_fraction ?? "—"}`));

  const before = data.before || {};
  const after = data.after || {};
  box.appendChild(calRow("校准前手牌", calText(before.hand)));
  box.appendChild(calRow("校准后手牌", calText(after.hand)));
  box.appendChild(calRow("校准后顶部", calText(after.top)));
  ["left", "self", "right"].forEach((seat) =>
    box.appendChild(calRow(`校准后${seatName[seat]}出牌`, calText(after.played?.[seat]))));
  box.appendChild(calRow("校准后剩余牌数", `左 ${after.counts?.left ?? "?"} / 右 ${after.counts?.right ?? "?"} / 我 ${after.counts?.self ?? "?"}`));

  const comparison = data.comparison || {};
  const status = document.createElement("p");
  status.textContent = comparison.exact
    ? "✓ 校准后识别结果与填写的正确牌面完全一致。"
    : `△ 仍有 ${comparison.differences?.length || 0} 处差异，可再提交一次或检查识别框是否套准。`;
  box.appendChild(status);
  const warnings = [
    ...(comparison.differences || []).map((item) => `${item.region}：正确 ${calText(item.truth)}，识别 ${calText(item.after)}`),
    ...(summary.warnings || []),
    ...(summary.notes || []).map((text) => `说明：${text}`),
  ];
  if (warnings.length) {
    const list = document.createElement("ul");
    warnings.forEach((text) => {
      const li = document.createElement("li");
      li.textContent = text;
      list.appendChild(li);
    });
    box.appendChild(list);
  }
  box.classList.toggle("warn", !comparison.exact || Boolean(summary.warnings?.length));
}

$("calFileInput").addEventListener("change", (event) => handleCalFile(event.target.files[0]));
["dragenter", "dragover"].forEach((name) => $("calDrop").addEventListener(name, (event) => {
  event.preventDefault();
  $("calDrop").classList.add("dragging");
}));
["dragleave", "drop"].forEach((name) => $("calDrop").addEventListener(name, (event) => {
  event.preventDefault();
  $("calDrop").classList.remove("dragging");
}));
$("calDrop").addEventListener("drop", (event) => handleCalFile(event.dataTransfer.files[0]));

$("calUseCurrent").addEventListener("click", async () => {
  if (!state.lastFileData) {
    alert("请先在上方「画面预览」导入截图，再使用当前预览画面。");
    return;
  }
  showCalImage(state.lastFileData);
  $("calMessage").textContent = "正在自动识别…";
  await analyzeCalImage(state.lastFileData);
  $("calMessage").textContent = "已带入当前预览画面。";
});

$("calPrefill").addEventListener("click", () => {
  const s = state.calRecognized?.state || state.current;
  if (!s) {
    alert("请先导入校准截图并完成自动识别。");
    return;
  }
  $("calHand").value = calLabels(s.hand_detail, s.hand).join(" ");
  $("calTop").value = s.top_hidden ? "" : calLabels(s.top_detail, s.top_cards).join(" ");
  ["left", "self", "right"].forEach((seat) => {
    const cap = seat.charAt(0).toUpperCase() + seat.slice(1);
    $("calPlayed" + cap).value = calLabels(s.played_detail?.[seat], s.played?.[seat]).join(" ");
    $("calCount" + cap).value = s.counts?.[seat] ?? "";
  });
  $("calLandlord").value = s.landlord || "unknown";
  $("calStage").value = s.stage || "play";
  $("calTarget").value = s.target_seat || "none";
  $("calTopHidden").checked = Boolean(s.top_hidden);
  $("calMessage").textContent = "已按识别结果预填，请改成画面上的正确牌面后提交。";
});

$("calSubmit").addEventListener("click", async () => {
  if (!state.calData) {
    alert("请先导入需要校准的截图。");
    return;
  }
  $("calSubmit").disabled = true;
  $("calMessage").textContent = "正在按正确牌面裁切模板并重建识别器…";
  try {
    const data = await postJSON("/api/calibrate/import", { image: state.calData, truth: calTruth() });
    renderCalResult(data);
    state.calRecognized = data.result;
    $("calRecognized").textContent = calRecognizedText(data.result);
    applyResult(data.result);
    await loadCalStatus();
    $("calMessage").textContent = "校准已生效，可用「显示识别框」核对取样位置。";
  } catch (error) {
    $("calMessage").textContent = `校准失败：${error.message}`;
    alert(error.message);
  } finally {
    $("calSubmit").disabled = false;
  }
});

loadCalStatus();
