# 图书馆抢座机器人

新疆大学图书馆座位预约系统的自动抢座工具：自动登录 → 轮询空座 → 一键抢座 → 选时间 → OCR 识别验证码 → 提交预约。

## 两种运行方式

### 1. 命令行（原脚本方式）

```bash
python 最终版.py
```

### 2. 网页版（推荐）

```bash
python app.py
```

启动后浏览器访问 <http://127.0.0.1:5000>（局域网设备访问 `http://<本机IP>:5000`）。
网页上可配置参数、一键开始/停止、实时查看日志与状态。

> 注意：无论哪种方式，Edge 浏览器都会在这台电脑上打开执行抢座；局域网设备只能看状态和操作开关。

## 配置

复制 `.env.example` 为 `.env` 并填写学号/密码（网页版也可以在页面表单里配置并保存）。

| 键 | 默认值 | 说明 |
|---|---|---|
| `LIBRARY_USERNAME` | — | 学号（必填） |
| `LIBRARY_PASSWORD` | — | 密码（必填） |
| `LIBRARY_ROOM` | 红湖厅 | 抢座场馆 |
| `PREFERRED_START_TIME` | 17:20 | 首选开始时间，不可选时自动回退最早可选 |
| `SEAT_POLL_MIN/MAX` | 15/18 | 空座轮询间隔（秒，随机） |
| `CAPTCHA_MAX_RETRY` | 3 | 验证码最大重试次数 |
| `LOGIN_TIMEOUT` | 20 | 页面元素等待超时 |
| `HEADLESS` | false | 无头模式（不开浏览器窗口） |
| `HOST` / `PORT` | 0.0.0.0 / 5000 | 网页服务监听地址/端口 |

## 项目结构

```
app.py        Flask 网页服务（API + SSE 实时日志 + 静态页面）
grabber.py    核心抢座模块（命令行与网页版共用，SeatGrabber 类）
最终版.py      命令行入口（薄壳，调用 grabber）
static/       前端页面（index.html / app.js / style.css）
.env          登录凭证与配置（已被 git 忽略，勿提交）
```

## 页面改版怎么办

所有页面定位表达式集中在 `grabber.py` 顶部的 `SELECTORS` 中（其中
`data-v-4a18570c` 是 Vue 编译哈希，前端重新构建后会变化），页面改版时只需更新该字典。
