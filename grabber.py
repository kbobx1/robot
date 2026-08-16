# -*- coding: utf-8 -*-
"""
grabber.py —— 图书馆抢座核心模块（命令行脚本与网页版共用）

- SeatGrabberConfig : 抢座配置（dataclass，自动从 .env 读取，带默认值）
- SELECTORS          : 全部页面定位表达式集中管理（页面改版时只需改这里）
- SeatGrabber        : 抢座任务类，run() 为完整流程
    * 每个阶段之间检查停止标志（协作式停止）
    * log_callback 把日志行推给调用方（网页层 / 控制台）
    * run() 最外层 try/except/finally：异常截图存证、finally 关闭浏览器

命令行用法（见 最终版.py）：
    python 最终版.py
网页版用法（见 app.py）：
    python app.py
"""
import enum
import os
import random
import threading
import time

import ddddocr
from dotenv import load_dotenv
from selenium import webdriver
from selenium.common.exceptions import NoSuchElementException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options
from selenium.webdriver.edge.service import Service
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.microsoft import EdgeChromiumDriverManager

# ============================
# 选择器集中管理
# ============================
# 注意：data-v-4a18570c 是 Vue 编译后的作用域哈希，前端重新构建后会变化，
# 页面改版后只需更新下面这两行（seat_map / free_seat）。
SELECTORS = {
    "login_username": (By.ID, "username"),
    "login_password": (By.ID, "password"),
    "login_submit": (By.ID, "login_submit"),
    "seat_map": (By.XPATH, '//div[@data-v-4a18570c]'),
    "free_seat": (By.XPATH, '//div[@data-v-4a18570c and contains(@class,"green")]'),
    "time_inputs": (By.XPATH, '//input[@placeholder="请选择"]'),
    "dropdown": (By.XPATH, '//div[contains(@class,"el-select-dropdown")]'),
    "dropdown_item": (By.XPATH, './/li[contains(@class,"el-select-dropdown__item")]'),
    "captcha_img": (By.XPATH, '//img[contains(@src,"/ic-web/captcha")]'),
    "submit_btn": (By.XPATH, '//button[.//span[text()="提交"]]'),
    "message": (By.CLASS_NAME, "el-message__content"),
}


def room_xpath(room: str) -> str:
    """按场馆标题生成点击目标（场馆名来自配置，避免写死）。"""
    return f'//div[div[@class="title" and text()="{room}"]]'


# ============================
# 配置
# ============================
class SeatGrabberConfig:
    """抢座配置。所有字段都有默认值；.env 中同名键可覆盖。"""

    _FIELDS = (
        "url", "room", "username", "password", "preferred_start_time",
        "poll_min", "poll_max", "captcha_max_retry", "login_timeout",
        "headless", "max_consecutive_errors",
    )

    def __init__(self, url="https://iclib.xju.edu.cn/#/ic/home", room="红湖厅",
                 username="", password="", preferred_start_time="17:20",
                 poll_min=15.0, poll_max=18.0, captcha_max_retry=3,
                 login_timeout=20, headless=False, max_consecutive_errors=8):
        self.url = url
        self.room = room
        self.username = username
        self.password = password
        self.preferred_start_time = preferred_start_time
        self.poll_min = poll_min
        self.poll_max = poll_max
        self.captcha_max_retry = captcha_max_retry
        self.login_timeout = login_timeout
        self.headless = headless
        self.max_consecutive_errors = max_consecutive_errors
        self.captcha_path = "captcha.png"  # 验证码截图保存路径

    @classmethod
    def from_env(cls) -> "SeatGrabberConfig":
        """从 .env 读取配置（缺失的键用默认值）。"""
        load_dotenv()

        def _s(name, default):
            v = os.getenv(name)
            return default if v in (None, "") else v

        def _f(name, default):
            try:
                return float(os.getenv(name, default))
            except (TypeError, ValueError):
                return default

        def _i(name, default):
            try:
                return int(os.getenv(name, default))
            except (TypeError, ValueError):
                return default

        def _b(name, default):
            v = os.getenv(name)
            if v is None:
                return default
            return v.strip().lower() in ("1", "true", "yes", "on")

        return cls(
            url=_s("LIBRARY_URL", "https://iclib.xju.edu.cn/#/ic/home"),
            room=_s("LIBRARY_ROOM", "红湖厅"),
            username=_s("LIBRARY_USERNAME", ""),
            password=_s("LIBRARY_PASSWORD", ""),
            preferred_start_time=_s("PREFERRED_START_TIME", "17:20"),
            poll_min=_f("SEAT_POLL_MIN", 15.0),
            poll_max=_f("SEAT_POLL_MAX", 18.0),
            captcha_max_retry=_i("CAPTCHA_MAX_RETRY", 3),
            login_timeout=_i("LOGIN_TIMEOUT", 20),
            headless=_b("HEADLESS", False),
            max_consecutive_errors=_i("MAX_CONSECUTIVE_ERRORS", 8),
        )


# ============================
# 提交结果枚举
# ============================
class SubmitResult(enum.Enum):
    SUCCESS = "success"            # 预约提交成功
    CAPTCHA_ERROR = "captcha_error"  # 验证码错误，可刷新重试
    BUSINESS_FAIL = "business_fail"  # 业务失败（已约满等），应放弃该座位
    UNKNOWN = "unknown"            # 无法判定（页面异常等）


class StopRequested(Exception):
    """协作式停止信号：在阶段边界抛出，用于跳出深层循环。"""


# ============================
# 抢座任务
# ============================
class SeatGrabber:
    """单次抢座任务。run() 阻塞执行，适合放在独立线程或主线程中。"""

    def __init__(self, config: SeatGrabberConfig, log_callback=None):
        self.config = config
        # log_callback(msg, level)，level: info/warning/error/success
        self._log_fn = log_callback or (lambda msg, level="info": print(msg))
        self._stop_event = threading.Event()
        self._ocr = None

        # 状态（供网页层轮询）
        self.state = "idle"          # idle/running/success/stopped/error
        self.stage = ""              # logging_in/entering_room/polling/filling/submitting
        self.poll_count = 0          # 累计轮询次数
        self.captcha_try = 0         # 当前预约的验证码尝试次数
        self.last_error = ""
        self.started_at = None

        self.wait = None
        self._driver = None

    # ---------- 基础 ----------
    def _log(self, msg, level="info"):
        self._log_fn(f"[{time.strftime('%H:%M:%S')}] {msg}", level)

    def request_stop(self):
        self._stop_event.set()
        self._log("收到停止请求，正在安全退出...", "warning")

    @property
    def stopped(self):
        return self._stop_event.is_set()

    def _check_stop(self):
        if self.stopped:
            raise StopRequested()

    def _get_ocr(self):
        # 延迟加载 ddddocr 模型（首次识别时才初始化，加快启动）
        if self._ocr is None:
            self._log("初始化验证码识别模型...", "info")
            self._ocr = ddddocr.DdddOcr(show_ad=False)
        return self._ocr

    # ---------- 浏览器 ----------
    def _open_edge(self):
        opts = Options()
        opts.add_argument("--no-sandbox")
        if self.config.headless:
            opts.add_argument("--headless=new")
        else:
            opts.add_experimental_option("detach", True)
        return webdriver.Edge(
            service=Service(EdgeChromiumDriverManager().install()),
            options=opts,
        )

    # ---------- 登录 / 场馆 ----------
    def _login(self, driver):
        self.stage = "logging_in"
        self._log(f"打开系统：{self.config.url}")
        driver.get(self.config.url)
        time.sleep(3)
        self._check_stop()

        username = self.wait.until(EC.presence_of_element_located(SELECTORS["login_username"]))
        password = driver.find_element(*SELECTORS["login_password"])
        submit = driver.find_element(*SELECTORS["login_submit"])

        if not self.config.username or not self.config.password:
            raise RuntimeError("未配置 LIBRARY_USERNAME / LIBRARY_PASSWORD（请在 .env 或网页配置中填写）")

        username.send_keys(self.config.username)
        time.sleep(1)
        password.send_keys(self.config.password)
        time.sleep(1)
        submit.click()
        time.sleep(2)
        self._check_stop()

        # 登录失败检测（尽力而为，检测不到也不阻塞流程）
        try:
            msgs = driver.find_elements(*SELECTORS["message"])
            for m in msgs:
                t = (m.text or "").strip()
                if t and ("密码" in t or "用户" in t or "登录" in t):
                    raise RuntimeError(f"登录失败：{t}")
        except RuntimeError:
            raise
        except Exception:
            pass
        self._log("登录成功", "success")

    def _enter_room(self, driver):
        self.stage = "entering_room"
        room_el = self.wait.until(EC.presence_of_element_located((By.XPATH, room_xpath(self.config.room))))
        time.sleep(2)
        self._check_stop()
        driver.execute_script("arguments[0].click();", room_el)
        self._log(f"已进入场馆：{self.config.room}")
        time.sleep(2)
        self._check_stop()

    # ---------- 抢座 ----------
    def _grab_seat(self, driver) -> bool:
        """轮询空座：找到绿色空座立即点击返回 True。"""
        self.stage = "polling"
        self._log("开始轮询空座...")
        while True:
            self._check_stop()
            try:
                self.wait.until(EC.presence_of_element_located((By.XPATH, '//div[@data-v-4a18570c]')))
                # 座位是异步渲染的，最多等 8 秒、每秒查一次，捕捉绿色空座
                free_seats = []
                for _ in range(8):
                    free_seats = driver.find_elements(By.XPATH, '//div[@data-v-4a18570c and contains(@class,"green")]')
                    if free_seats:
                        break
                    time.sleep(1)

                if len(free_seats) > 0:
                    target_seat = free_seats[0]
                    seat_name = target_seat.get_attribute("title")
                    self._log(f"有座啦！！发现空座：{seat_name}", "success")
                    driver.execute_script("arguments[0].click();", target_seat)
                    self._log("已点击座位，进入预约流程")
                    return True
                else:
                    self.poll_count += 1
                    if self.poll_count % 40 == 0:
                        self._log(f"还是没座，已轮询 {self.poll_count} 次", "info")
                    wait_sec = random.uniform(self.config.poll_min, self.config.poll_max)
                    time.sleep(wait_sec)
                    driver.refresh()
            except StopRequested:
                raise
            except Exception as e:
                self._log(f"查座位异常：{e}", "error")
                time.sleep(5)
                driver.refresh()

    def _recover_session(self, driver):
        """座位图连续缺失时的会话恢复：刷新，若回到登录页则重新登录。"""
        self._log("座位图连续缺失，尝试恢复会话", "warning")
        driver.refresh()
        time.sleep(3)
        try:
            driver.find_element(*SELECTORS["login_username"])
            self._log("检测到已回到登录页，重新登录", "warning")
            self._login(driver)
            self._enter_room(driver)
        except NoSuchElementException:
            self._log("仍在已登录状态，继续抢座", "info")
        except TimeoutException:
            self._log("恢复流程超时，继续尝试", "warning")

    # ---------- 预约 ----------
    def _reserve(self, driver) -> bool:
        """选时间 + 验证码 + 提交。返回 True 表示预约成功。"""
        self.stage = "filling"
        time.sleep(2)
        self._check_stop()
        self._select_start_time(driver)

        retry = self.config.captcha_max_retry
        while retry > 0 and not self.stopped:
            result = self._submit_once(driver)
            if result is SubmitResult.SUCCESS:
                return True
            if result is SubmitResult.CAPTCHA_ERROR:
                retry -= 1
                self._log(f"验证码错误，剩余重试：{retry}", "warning")
                self._refresh_captcha(driver)
                time.sleep(1)
                continue
            if result is SubmitResult.BUSINESS_FAIL:
                self._log("业务失败（如已约满），放弃本次座位", "warning")
                return False
            # UNKNOWN：页面异常类，也刷新验证码后重试
            retry -= 1
            self._log(f"提交结果未知，剩余重试：{retry}", "warning")
            self._refresh_captcha(driver)
            time.sleep(1)
        self._log("验证码重试次数已用完", "error")
        return False

    def _select_start_time(self, driver):
        time_inputs = self.wait.until(EC.presence_of_all_elements_located(SELECTORS["time_inputs"]))
        if len(time_inputs) < 2:
            raise RuntimeError(f"未找到时间选择框（找到 {len(time_inputs)} 个）")
        self._log(f"日期：{time_inputs[0].get_attribute('value')}")
        driver.execute_script("arguments[0].click();", time_inputs[1])
        time.sleep(0.5)
        self._check_stop()

        items = self._visible_dropdown_items(driver)
        if not items:
            raise RuntimeError("未找到可见的时间下拉框")

        # 首选时间
        for item in items:
            if "disabled" in (item.get_attribute("class") or ""):
                continue
            if item.text.strip() == self.config.preferred_start_time:
                driver.execute_script("arguments[0].click();", item)
                self._log(f"开始时间已设置为 {self.config.preferred_start_time}", "success")
                return
        # 回退：最早可选时间
        for item in items:
            if "disabled" in (item.get_attribute("class") or ""):
                continue
            earliest = item.text.strip()
            driver.execute_script("arguments[0].click();", item)
            self._log(f"{self.config.preferred_start_time} 不可选，已选最早可选时间：{earliest}", "warning")
            return
        raise RuntimeError("时间下拉框中没有可选时间")

    def _visible_dropdown_items(self, driver):
        """从所有下拉框中筛出当前可见的那个（替代原来硬编码的 dropdowns[6]）。"""
        dropdowns = driver.find_elements(*SELECTORS["dropdown"])
        for dd in dropdowns:
            try:
                if dd.is_displayed():
                    items = dd.find_elements(*SELECTORS["dropdown_item"])
                    if items:
                        return items
            except Exception:
                continue
        return []

    def _submit_once(self, driver) -> SubmitResult:
        """截图验证码 -> OCR -> 填写 -> 提交 -> 判定结果。"""
        self.stage = "submitting"
        self.captcha_try += 1
        try:
            captcha_img = self.wait.until(EC.presence_of_element_located(SELECTORS["captcha_img"]))
            captcha_img.screenshot(self.config.captcha_path)
            with open(self.config.captcha_path, "rb") as f:
                code = self._get_ocr().classification(f.read())
            self._log(f"验证码识别结果：{code}")
            if not code:
                self._log("验证码识别为空", "warning")
                return SubmitResult.UNKNOWN

            captcha_input = self._find_captcha_input(driver, captcha_img)
            if captcha_input is None:
                self._log("未找到验证码输入框", "warning")
                return SubmitResult.UNKNOWN
            captcha_input.clear()
            captcha_input.send_keys(code)
            time.sleep(1)

            submit_btn = self.wait.until(EC.element_to_be_clickable(SELECTORS["submit_btn"]))
            driver.execute_script("arguments[0].click();", submit_btn)
            self._log("已点击提交")
            time.sleep(2)

            # 等待结果出现（消息 toast 或成功弹窗），最多约 5 秒
            joined = ""
            for _ in range(5):
                time.sleep(1)
                joined = self._collect_result_text(driver)
                if joined:
                    break
            if joined:
                self._log("页面消息：" + joined)
            else:
                self._log("页面无消息提示")

            if "预约提交成功" in joined or "申请提交成功" in joined or "预约成功" in joined:
                self._log("预约提交成功！", "success")
                self._close_success_dialog(driver)
                return SubmitResult.SUCCESS
            if "验证码" in joined and ("错误" in joined or "不正确" in joined):
                return SubmitResult.CAPTCHA_ERROR
            if "已约满" in joined or "失败" in joined:
                return SubmitResult.BUSINESS_FAIL
            return SubmitResult.UNKNOWN
        except StopRequested:
            raise
        except Exception as e:
            self._log(f"验证码/提交流程异常：{e}", "error")
            return SubmitResult.UNKNOWN

    def _find_captcha_input(self, driver, captcha_img):
        """定位验证码输入框：优先找验证码图片附近的输入框，找不到回退到最后一个 text 输入框。"""
        inputs = driver.find_elements(By.XPATH, '//input[@type="text"]')
        if not inputs:
            return None
        try:
            container = captcha_img.find_element(
                By.XPATH,
                "./ancestor::div[contains(@class,'captcha') or contains(@class,'code')"
                " or contains(@class,'verify') or contains(@class,'check')]",
            )
            near = container.find_elements(By.XPATH, './/input[@type="text"]')
            if near:
                return near[-1]
        except NoSuchElementException:
            pass
        return inputs[-1]

    def _refresh_captcha(self, driver):
        """点击验证码图片强制刷新（避免反复识别同一张错图）。"""
        try:
            imgs = driver.find_elements(*SELECTORS["captcha_img"])
            if imgs:
                driver.execute_script("arguments[0].click();", imgs[-1])
                self._log("已点击验证码图片刷新", "info")
        except Exception:
            pass

    def _collect_result_text(self, driver) -> str:
        """收集提交结果文本：消息 toast（el-message）和弹窗（el-dialog）都算。"""
        texts = []
        # 页面顶部 transient 消息提示
        for m in driver.find_elements(*SELECTORS["message"]):
            t = (m.text or "").strip()
            if t:
                texts.append(t)
        # 弹窗内容（预约成功后的确认弹窗等）
        for d in driver.find_elements(By.XPATH, '//div[contains(@class,"el-dialog")]'):
            t = (d.text or "").strip()
            if t:
                texts.append(t)
        return " ".join(texts)

    def _close_success_dialog(self, driver):
        """预约成功弹窗出现后，点击【确认】关闭（失败也忽略，不影响成功判定）。"""
        try:
            btns = driver.find_elements(
                By.XPATH, '//div[contains(@class,"el-dialog")]//button[.//span[text()="确认"]]')
            if btns:
                driver.execute_script("arguments[0].click();", btns[0])
                self._log("已点击成功弹窗的【确认】", "info")
        except Exception:
            pass

    # ---------- 主流程 ----------
    def run(self):
        self.state = "running"
        self.started_at = time.time()
        self.last_error = ""
        driver = None
        try:
            self._log("启动浏览器...", "info")
            driver = self._open_edge()
            self._driver = driver
            self.wait = WebDriverWait(driver, self.config.login_timeout)

            self._login(driver)
            self._enter_room(driver)

            consecutive_errors = 0
            while True:
                if self.stopped:
                    self.state = "stopped"
                    self._log("任务已停止", "warning")
                    break
                try:
                    seat_clicked = self._grab_seat(driver)
                    if not seat_clicked:
                        continue
                    ok = self._reserve(driver)
                    if ok:
                        self.state = "success"
                        self._log("任务完成：预约成功！", "success")
                        return
                    consecutive_errors = 0
                    self._log("本次预约失败，重新抢座...", "warning")
                    driver.refresh()
                    time.sleep(2)
                except StopRequested:
                    self.state = "stopped"
                    self._log("停止请求已生效，任务退出", "warning")
                    break
                except Exception as e:
                    consecutive_errors += 1
                    self._log(f"抢座循环异常：{e}（连续第 {consecutive_errors} 次）", "error")
                    if consecutive_errors >= self.config.max_consecutive_errors:
                        raise
                    time.sleep(5)
                    driver.refresh()
        except KeyboardInterrupt:
            self._log("收到 Ctrl+C，任务退出", "warning")
            self.state = "stopped"
        except Exception as e:
            self.last_error = str(e)
            self.state = "error"
            self._log(f"任务全局异常：{e}", "error")
            self._screenshot_error(driver)
        finally:
            if driver is not None:
                try:
                    driver.quit()
                    self._log("浏览器已关闭", "info")
                except Exception:
                    pass
            if self.state == "running":
                self.state = "stopped"

    def _screenshot_error(self, driver):
        try:
            path = f"error_{time.strftime('%Y%m%d_%H%M%S')}.png"
            driver.save_screenshot(path)
            self._log(f"已保存错误截图：{path}", "error")
        except Exception:
            pass


# 供网页层读取字段清单
CONFIG_FIELDS = SeatGrabberConfig._FIELDS
