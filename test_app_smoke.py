# -*- coding: utf-8 -*-
"""
无浏览器冒烟测试：验证 app.py 的 API 行为（不启动真实浏览器）。

运行：python test_app_smoke.py
通过标准：全部 [PASS]
"""
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import app as app_module  # noqa: E402

# 配置写入重定向到临时 .env，避免污染真实配置
tmpdir = tempfile.mkdtemp()
app_module.ENV_PATH = Path(tmpdir) / ".env"

client = app_module.app.test_client()
failures = []


def check(name, cond, extra=""):
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name} {extra}")
    if not cond:
        failures.append(name)


# ---------- 1. 首页 ----------
r = client.get("/")
check("GET / 返回 index.html", r.status_code == 200 and "图书馆抢座机器人".encode("utf-8") in r.data)

# ---------- 2. 配置读取（密码不回显） ----------
r = client.get("/api/config")
cfg = r.get_json()
check("GET /api/config 200", r.status_code == 200)
check("配置含 room 字段", "room" in cfg)
check("配置含 password_masked", cfg.get("password_masked") is not None)
check("配置不含明文密码字段", "password" not in cfg)

# ---------- 3. 配置保存（写入临时 .env；掩码密码应被忽略） ----------
payload = dict(cfg)
payload["room"] = "测试厅"
payload["password"] = "******"
r = client.post("/api/config", json=payload)
check("POST /api/config 200", r.status_code == 200, f"body={r.get_json()}")
check(".env 已创建", app_module.ENV_PATH.exists())
txt = app_module.ENV_PATH.read_text(encoding="utf-8")
check(".env 含 LIBRARY_ROOM=测试厅", "LIBRARY_ROOM=测试厅" in txt)
check(".env 不含掩码密码", "LIBRARY_PASSWORD=******" not in txt)

# ---------- 4. 用假 Grabber 替换，避免启动真实浏览器 ----------
class FakeGrabber:
    def __init__(self, config, log_callback=None):
        self.config = config
        self.state = "idle"
        self.stage = ""
        self.poll_count = 0
        self.captcha_try = 0
        self.last_error = ""
        self.started_at = None
        self._stop = threading.Event()

    def run(self):
        self.state = "running"
        self.started_at = time.time()
        self.stage = "polling"
        n = 0
        while not self._stop.is_set() and n < 100:
            time.sleep(0.1)
            n += 1
        self.state = "stopped"

    def request_stop(self):
        self._stop.set()


app_module.SeatGrabber = FakeGrabber

# ---------- 5. 启动任务 ----------
r = client.post("/api/start")
check("POST /api/start 200", r.status_code == 200, f"body={r.get_json()}")
time.sleep(0.5)
st = client.get("/api/status").get_json()
check("启动后状态 running", st["state"] == "running", f"state={st['state']}")

# ---------- 6. 重复启动 → 409 ----------
r = client.post("/api/start")
check("重复启动返回 409", r.status_code == 409, f"status={r.status_code}")

# ---------- 7. SSE 日志流有数据（用真实 waitress 服务器验证） ----------
import socket
import urllib.request

s = socket.socket()
s.bind(("127.0.0.1", 0))
sse_port = s.getsockname()[1]
s.close()

from waitress import serve  # noqa: E402

def run_server():
    serve(app_module.app, host="127.0.0.1", port=sse_port, threads=4)

server_thread = threading.Thread(target=run_server, daemon=True)
server_thread.start()
time.sleep(1.0)
try:
    req = urllib.request.urlopen(f"http://127.0.0.1:{sse_port}/api/logs", timeout=5)
    line = req.readline().decode("utf-8", "replace")
    check("SSE 输出日志行", line.startswith("data:"), f"首行={line[:60]!r}")
    req.close()
except Exception as e:
    check("SSE 输出日志行", False, f"异常={e}")

# ---------- 8. 停止任务 ----------
r = client.post("/api/stop")
check("POST /api/stop 200", r.status_code == 200)
time.sleep(1.5)
st = client.get("/api/status").get_json()
check("停止后状态 stopped", st["state"] == "stopped", f"state={st['state']}")

# ---------- 9. 停止后可再次启动 ----------
r = client.post("/api/start")
check("停止后可再次启动 200", r.status_code == 200)
time.sleep(0.3)
client.post("/api/stop")
time.sleep(1.5)

# ---------- 10. 无任务时 stop → 400 ----------
r = client.post("/api/stop")
check("无任务时 stop 返回 400", r.status_code == 400, f"status={r.status_code}")

print()
if failures:
    print(f"失败项：{failures}")
    sys.exit(1)
print("全部通过 ✔")
