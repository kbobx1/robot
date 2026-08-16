# -*- coding: utf-8 -*-
"""
最终版.py —— 图书馆抢座（命令行入口）

用法：
    python 最终版.py

配置：复制 .env.example 为 .env，填写 LIBRARY_USERNAME / LIBRARY_PASSWORD
     （可选键：LIBRARY_ROOM、PREFERRED_START_TIME、SEAT_POLL_MIN/MAX、
      CAPTCHA_MAX_RETRY、HEADLESS 等，见 .env.example 注释）

核心逻辑在 grabber.py（命令行与网页版共用）。
"""
from grabber import SeatGrabber, SeatGrabberConfig


def main():
    config = SeatGrabberConfig.from_env()
    grabber = SeatGrabber(config)  # 未传 log_callback，日志默认打印到控制台
    grabber.run()


if __name__ == "__main__":
    main()
