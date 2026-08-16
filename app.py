# -*- coding: utf-8 -*-
"""
app.py —— 图书馆抢座机器人网页版（Flask + SSE + 静态页面）

用法：
    python app.py
然后浏览器访问 http://127.0.0.1:5000 （局域网设备访问 http://<本机IP>:5000）

说明：
- 抢座任务在本机后台线程中运行（Edge 浏览器在这台电脑上打开）。
- 日志通过 SSE（/api/logs）实时推送到网页；状态由前端每 2 秒轮询 /api/status。
- 配置可保存到 .env（保存后下次启动也生效）。
- 默认监听 0.0.0.0:5000，可用环境变量 HOST / PORT 覆盖。
"""
import json
import os
import queue
import sys
import threading
import time
from collections import deque
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request, send_from_directory

from grabber import SeatGrabber, SeatGrabberConfig

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"

# ---------------- 日志环形缓冲 + SSE 订阅 ----------------
LOG_BUFFER = deque(maxlen=200)
LOG_LOCK = threading.Lock()
SUBSCRIBERS = set()
SUB_LOCK = threading.Lock()


def push_log(msg, level="info"):
    """把一条日志写入环形缓冲并推送给所有 SSE 订阅者。"""
    entry = {"time": time.strftime("%H:%M:%S"), "level": level, "msg": msg}
    with LOG_LOCK:
        LOG_BUFFER.append(entry)
        subs = list(SUBSCRIBERS)
    for q in subs:
        try:
            q.put_nowait(entry)
        except Exception:
            pass


def sse_stream():
    """SSE 生成器：先重放最近日志，再推送实时日志，每 15 秒发心跳。"""
    q = queue.Queue(maxsize=100)
    with SUB_LOCK:
        SUBSCRIBERS.add(q)
    try:
        with LOG_LOCK:
            replay = list(LOG_BUFFER)
        for entry in replay:
            yield f"data: {json.dumps(entry, ensure_ascii=False)}\n\n"
        while True:
            try:
                entry = q.get(timeout=15)
                yield f"data: {json.dumps(entry, ensure_ascii=False)}\n\n"
            except queue.Empty:
                yield ": ping\n\n"
    finally:
        with SUB_LOCK:
            SUBSCRIBERS.discard(q)


# ---------------- 配置持久化 ----------------
def write_env(pairs: dict):
    """把键值对写入 .env（保留原有注释与无关行，重复键原位替换）。"""
    lines = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    keys = set(pairs)
    kept = []
    for ln in lines:
        stripped = ln.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in keys:
                continue  # 旧值由新值替换
        kept.append(ln)
    for k, v in pairs.items():
        kept.append(f"{k}={v}")
    ENV_PATH.write_text("\n".join(kept) + "\n", encoding="utf-8")


# ---------------- 应用与全局状态 ----------------
app = Flask(__name__, static_folder="static", static_url_path="")

# 当前配置（内存态，启动时从 .env 读取；保存配置会同时写回 .env）
current_config = SeatGrabberConfig.from_env()

grabber_lock = threading.Lock()
grabber = None          # 当前运行的 SeatGrabber（None 表示空闲）
grabber_thread = None   # 对应的后台线程


def config_summary():
    c = current_config
    return {
        "url": c.url,
        "room": c.room,
        "username": c.username,
        "password_masked": bool(c.password),
        "preferred_start_time": c.preferred_start_time,
        "poll_min": c.poll_min,
        "poll_max": c.poll_max,
        "captcha_max_retry": c.captcha_max_retry,
        "login_timeout": c.login_timeout,
        "headless": c.headless,
    }


# ---------------- 页面 ----------------
@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ---------------- 配置 API ----------------
@app.route("/api/config", methods=["GET"])
def get_config():
    return jsonify(config_summary())


_STR_FIELDS = {
    "url": "LIBRARY_URL",
    "room": "LIBRARY_ROOM",
    "username": "LIBRARY_USERNAME",
    "preferred_start_time": "PREFERRED_START_TIME",
}
_NUM_FIELDS = {
    "poll_min": ("SEAT_POLL_MIN", float),
    "poll_max": ("SEAT_POLL_MAX", float),
    "captcha_max_retry": ("CAPTCHA_MAX_RETRY", int),
    "login_timeout": ("LOGIN_TIMEOUT", int),
}


@app.route("/api/config", methods=["POST"])
def set_config():
    global current_config
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "请求格式错误"}), 400

    c = current_config
    updates = {}

    for field, env_key in _STR_FIELDS.items():
        if field in data and data[field] is not None:
            v = str(data[field]).strip()
            if v:
                setattr(c, field, v)
                updates[env_key] = v
    for field, (env_key, cast) in _NUM_FIELDS.items():
        if field in data and data[field] is not None:
            try:
                v = cast(data[field])
                setattr(c, field, v)
                updates[env_key] = v
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": f"字段 {field} 格式错误"}), 400
    if "password" in data and data["password"]:
        pw = str(data["password"])
        if pw != "******":  # 前端回显的是掩码，原样提交则忽略
            c.password = pw
            updates["LIBRARY_PASSWORD"] = pw
    if "headless" in data and data["headless"] is not None:
        c.headless = bool(data["headless"])
        updates["HEADLESS"] = "true" if c.headless else "false"

    if updates:
        write_env(updates)
        push_log("配置已保存", "info")
    return jsonify({"ok": True})


# ---------------- 任务控制 API ----------------
@app.route("/api/start", methods=["POST"])
def start_task():
    global grabber, grabber_thread
    with grabber_lock:
        if grabber_thread is not None and grabber_thread.is_alive():
            return jsonify({"ok": False, "error": "任务运行中，请先停止"}), 409
        cfg = SeatGrabberConfig()
        for field in SeatGrabberConfig._FIELDS:
            setattr(cfg, field, getattr(current_config, field))
        g = SeatGrabber(cfg, log_callback=push_log)
        grabber = g
        t = threading.Thread(target=_run_guarded, args=(g,), daemon=True)
        grabber_thread = t
        t.start()
    push_log("任务已启动", "success")
    return jsonify({"ok": True})


def _run_guarded(g):
    try:
        g.run()
    except Exception as e:  # run() 内部已兜底，这里只是最后一道防线
        push_log(f"任务线程异常退出：{e}", "error")


@app.route("/api/stop", methods=["POST"])
def stop_task():
    with grabber_lock:
        g = grabber
        t = grabber_thread
    if g is None or t is None or not t.is_alive():
        return jsonify({"ok": False, "error": "没有运行中的任务"}), 400
    g.request_stop()
    return jsonify({"ok": True})


@app.route("/api/status")
def get_status():
    with grabber_lock:
        g = grabber
    base = {"config": config_summary()}
    if g is None:
        base.update({
            "state": "idle", "stage": "", "poll_count": 0, "captcha_try": 0,
            "started_at": None, "last_error": "",
        })
        return jsonify(base)
    base.update({
        "state": g.state,
        "stage": g.stage,
        "poll_count": g.poll_count,
        "captcha_try": g.captcha_try,
        "started_at": g.started_at,
        "last_error": g.last_error,
    })
    return jsonify(base)


# ---------------- 日志 SSE ----------------
@app.route("/api/logs")
def logs_stream():
    return Response(
        sse_stream(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------- 入口 ----------------
def main():
    # Windows 控制台 UTF-8 输出，避免中文乱码
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    load_dotenv()
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5000"))
    lan_ip = _lan_ip()

    print("=" * 58)
    print("  图书馆抢座机器人已启动")
    print("=" * 58)
    print(f"  本机网页地址   : http://127.0.0.1:{port}")
    print(f"  移动端/局域网 : http://{lan_ip}:{port}")
    print("=" * 58)
    print("  提示：")
    print("   1. 抢座时浏览器会在这台电脑上打开执行。")
    print("   2. 手机等设备连接同一 WiFi，可用上面的局域网地址访问。")
    print("   3. 关闭本窗口即可停止服务。")
    print("=" * 58)

    push_log(f"图书馆抢座机器人已启动：http://127.0.0.1:{port}（局域网 http://{lan_ip}:{port}）", "success")

    from waitress import serve
    serve(app, host=host, port=port, threads=16)


def _lan_ip():
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "本机IP"


if __name__ == "__main__":
    main()
