/* 图书馆抢座机器人 —— 前端逻辑（原生 JS，无构建步骤） */
"use strict";

const $ = (id) => document.getElementById(id);

const els = {
  badge: $("state-badge"),
  stage: $("stage-text"),
  poll: $("poll-text"),
  uptime: $("uptime-text"),
  btnStart: $("btn-start"),
  btnStop: $("btn-stop"),
  btnSave: $("btn-save"),
  btnPause: $("btn-pause"),
  btnClear: $("btn-clear"),
  logPanel: $("log-panel"),
  toast: $("toast"),
  hint: $("control-hint"),
};

const cfgIds = {
  username: "cfg-username",
  password: "cfg-password",
  room: "cfg-room",
  startTime: "cfg-start-time",
  pollMin: "cfg-poll-min",
  pollMax: "cfg-poll-max",
  captchaRetry: "cfg-captcha-retry",
  loginTimeout: "cfg-login-timeout",
  headless: "cfg-headless",
};

let paused = false;
let startedAt = null;
let toastTimer = null;

/* ---------- 工具 ---------- */
function toast(msg, isError = false) {
  els.toast.textContent = msg;
  els.toast.classList.toggle("error", isError);
  els.toast.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => els.toast.classList.add("hidden"), 3200);
}

async function postJSON(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const data = await res.json().catch(() => ({}));
  return { ok: res.ok, status: res.status, data };
}

/* ---------- 日志 ---------- */
function appendLog(entry) {
  const line = document.createElement("div");
  line.className = "log-line " + (entry.level || "info");
  const t = document.createElement("span");
  t.className = "t";
  t.textContent = entry.time || "";
  const m = document.createElement("span");
  m.className = "m";
  m.textContent = entry.msg || "";
  line.appendChild(t);
  line.appendChild(m);
  els.logPanel.appendChild(line);
  while (els.logPanel.children.length > 500) {
    els.logPanel.removeChild(els.logPanel.firstChild);
  }
  if (!paused) {
    els.logPanel.scrollTop = els.logPanel.scrollHeight;
  }
}

function clearLog() {
  els.logPanel.innerHTML = '<div class="log-empty">日志已清空（SSE 会继续推送新日志）</div>';
}

/* ---------- 状态 ---------- */
function updateStatus(st) {
  const stateMap = {
    idle: ["空闲", "badge-idle"],
    running: ["抢座中", "badge-running"],
    success: ["预约成功 🎉", "badge-success"],
    stopped: ["已停止", "badge-stopped"],
    error: ["出错", "badge-error"],
  };
  const [label, cls] = stateMap[st.state] || [st.state || "空闲", "badge-idle"];
  els.badge.textContent = label;
  els.badge.className = "badge " + cls;

  const stageMap = {
    "": "—",
    logging_in: "登录中",
    entering_room: "进入场馆",
    polling: "轮询空座中",
    filling: "填写预约",
    submitting: "验证码/提交中",
  };
  els.stage.textContent = stageMap[st.stage] || st.stage || "—";
  els.poll.textContent = st.poll_count || 0;

  const running = st.state === "running";
  els.btnStart.disabled = running;
  els.btnStop.disabled = !running;
  els.hint.textContent = running
    ? "任务运行中，请勿关闭此页面；可点击「停止」安全退出。"
    : "配置好下方参数后点击「开始抢座」。抢座时浏览器会在这台电脑上打开，请勿关闭。";

  if (st.started_at) startedAt = st.started_at;
  if (st.state !== "running") startedAt = null;
  updateUptime();
}

function updateUptime() {
  if (!startedAt) {
    els.uptime.textContent = "—";
    return;
  }
  const sec = Math.max(0, Math.floor(Date.now() / 1000 - startedAt));
  const h = String(Math.floor(sec / 3600)).padStart(2, "0");
  const m = String(Math.floor((sec % 3600) / 60)).padStart(2, "0");
  const s = String(sec % 60).padStart(2, "0");
  els.uptime.textContent = `${h}:${m}:${s}`;
}

/* ---------- 配置表单 ---------- */
function fillForm(cfg) {
  $(cfgIds.username).value = cfg.username || "";
  $(cfgIds.password).value = cfg.password_masked ? "******" : "";
  $(cfgIds.room).value = cfg.room || "红湖厅";
  $(cfgIds.startTime).value = cfg.preferred_start_time || "17:20";
  $(cfgIds.pollMin).value = cfg.poll_min ?? 15;
  $(cfgIds.pollMax).value = cfg.poll_max ?? 18;
  $(cfgIds.captchaRetry).value = cfg.captcha_max_retry ?? 3;
  $(cfgIds.loginTimeout).value = cfg.login_timeout ?? 20;
  $(cfgIds.headless).checked = !!cfg.headless;
}

function readForm() {
  return {
    username: $(cfgIds.username).value.trim(),
    password: $(cfgIds.password).value, // 可能为掩码或新密码
    room: $(cfgIds.room).value.trim(),
    preferred_start_time: $(cfgIds.startTime).value.trim(),
    poll_min: parseFloat($(cfgIds.pollMin).value),
    poll_max: parseFloat($(cfgIds.pollMax).value),
    captcha_max_retry: parseInt($(cfgIds.captchaRetry).value, 10),
    login_timeout: parseInt($(cfgIds.loginTimeout).value, 10),
    headless: $(cfgIds.headless).checked,
  };
}

/* ---------- 初始化 ---------- */
async function init() {
  // 读取配置填充表单
  try {
    const res = await fetch("/api/config");
    const cfg = await res.json();
    fillForm(cfg);
  } catch (e) {
    toast("读取配置失败：" + e.message, true);
  }

  // SSE 日志流
  const es = new EventSource("/api/logs");
  es.onmessage = (ev) => {
    try {
      appendLog(JSON.parse(ev.data));
    } catch (e) { /* 忽略非 JSON 心跳 */ }
  };
  es.onerror = () => {
    // EventSource 会自动重连
    appendLog({ time: "", level: "warning", msg: "日志连接中断，正在重连..." });
  };

  // 状态轮询
  setInterval(async () => {
    try {
      const res = await fetch("/api/status");
      updateStatus(await res.json());
    } catch (e) { /* 网络抖动忽略 */ }
  }, 2000);
  updateUptime();
  setInterval(updateUptime, 1000);
}

/* ---------- 事件 ---------- */
els.btnStart.addEventListener("click", async () => {
  els.btnStart.disabled = true;
  const { ok, status, data } = await postJSON("/api/start");
  if (!ok) {
    toast((data && data.error) || `启动失败（HTTP ${status}）`, true);
    els.btnStart.disabled = false;
  } else {
    toast("任务已启动");
  }
});

els.btnStop.addEventListener("click", async () => {
  const { ok, data } = await postJSON("/api/stop");
  if (!ok) {
    toast((data && data.error) || "停止失败", true);
  } else {
    toast("已发送停止请求");
  }
});

els.btnSave.addEventListener("click", async () => {
  const payload = readForm();
  // 掩码原样提交时后端会忽略，不覆盖已保存的密码
  const { ok, data } = await postJSON("/api/config", payload);
  if (ok) {
    toast("配置已保存");
  } else {
    toast((data && data.error) || "保存失败", true);
  }
});

els.btnPause.addEventListener("click", () => {
  paused = !paused;
  els.btnPause.textContent = paused ? "▶ 恢复滚动" : "⏸ 暂停滚动";
  if (!paused) {
    els.logPanel.scrollTop = els.logPanel.scrollHeight;
  }
});

els.btnClear.addEventListener("click", clearLog);

init();
