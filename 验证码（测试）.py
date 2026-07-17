# 开发时间:2026/6/19 04:00
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.service import Service
from selenium.webdriver.edge.options import Options
import ddddocr
import time

# 启动浏览器
opt = Options()
driver = webdriver.Edge(
    service=Service("msedgedriver.exe"),
    options=opt
)

# 先打开已经会出现验证码的页面
driver.get("https://iclib.xju.edu.cn/#/ic/home")

input("请手动操作到验证码出现后，按回车继续...")

# 找到验证码图片
captcha_img = driver.find_element(
    By.XPATH,
    '//img[contains(@src,"/ic-web/captcha")]'
)

# 保存截图
captcha_img.screenshot("captcha.png")

# OCR识别
ocr = ddddocr.DdddOcr(show_ad=False)

with open("captcha.png", "rb") as f:
    result = ocr.classification(f.read())

print("识别结果：", result)

input("按回车结束...")