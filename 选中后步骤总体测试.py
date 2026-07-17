# 开发时间:2026/6/19 04:37
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.service import Service
from selenium.webdriver.edge.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
import ddddocr
import random
import time

# 浏览器
opt = Options()
opt.add_experimental_option('detach', True)

driver = webdriver.Edge(
    service=Service("msedgedriver.exe"),
    options=opt
)

wait = WebDriverWait(driver, 20)

ocr = ddddocr.DdddOcr(show_ad=False)

driver.get("https://iclib.xju.edu.cn/#/ic/home")

input("请手动登录，并点击座位直到出现【申请预约】窗口，然后按回车...")


# ==========================
# 选择开始时间
# ==========================
while True:
    try:
        time_inputs = wait.until(EC.presence_of_all_elements_located((By.XPATH, '//input[@placeholder="请选择"]')))
        print("日期：", time_inputs[0].get_attribute("value"))
        driver.execute_script("arguments[0].click();",time_inputs[1])

        time.sleep(0.5)

        dropdowns = driver.find_elements(By.XPATH,'//div[contains(@class,"el-select-dropdown")]')
        items = dropdowns[6].find_elements(By.XPATH,'.//li[contains(@class,"el-select-dropdown__item")]')

        # 优先找14:20
        target_found = False

        for item in items:
            # 跳过禁用项
            if "disabled" in item.get_attribute("class"):
                continue
            if item.text.strip() == "14:20":
                driver.execute_script("arguments[0].click();",item)
                print("开始时间已设置为14:20")
                target_found = True
                break

        # 如果14:20不存在，则选择最早可选时间
        if not target_found:
            for item in items:
                if "disabled" in item.get_attribute("class"):
                    continue
                earliest_time = item.text.strip()
                driver.execute_script("arguments[0].click();",item)
                print(f"14:20不可选，已自动选择最早可选时间：{earliest_time}")
                break

        # ==========================
        # 选择结束时间
        # ==========================

        driver.execute_script("arguments[0].click();",time_inputs[2])
        time.sleep(0.5)
        dropdowns = driver.find_elements(By.XPATH,'//div[contains(@class,"el-select-dropdown")]')
        items = dropdowns[7].find_elements(By.XPATH,'.//li[contains(@class,"el-select-dropdown__item")]')

        for item in items:
            if item.text.strip() == "23:00":
                driver.execute_script("arguments[0].click();",item)
                print("结束时间已设置为23:00")
                break

        # ==========================
        # 检查时间
        # ==========================

        print("\n当前选择：")
        for i, item in enumerate(time_inputs):
            print(i,"value =",item.get_attribute("value"))

        # ==========================
        # 获取验证码
        # ==========================

        captcha_img = wait.until(EC.presence_of_element_located((By.XPATH,'//img[contains(@src,"/ic-web/captcha")]')))
        captcha_img.screenshot("captcha.png")
        with open("captcha.png", "rb") as f:captcha_code = ocr.classification(f.read())
        print("OCR识别结果：", captcha_code)

        # ==========================
        # 填写验证码
        # ==========================

        inputs = driver.find_elements( By.XPATH,'//input[@type="text"]')
        inputs[5].clear()
        inputs[5].send_keys(captcha_code)

        # ==========================
        # 提交
        # ==========================

        submit_btn = wait.until(EC.element_to_be_clickable((By.XPATH,'//button[.//span[text()="提交"]]')))
        submit_btn.click()
        print("已点击提交")
        # 等待页面响应
        time.sleep(2)
        # 检查结果
        try:
            error_msg = WebDriverWait(driver, 3).until(EC.presence_of_element_located((By.XPATH,'//p[@class="el-message__content" and contains(text(),"验证码错误")]')))
            print("验证码错误")
            time.sleep(10)
            driver.refresh()
            continue

        except TimeoutException:
            print("未检测到验证码错误")
            break

    except Exception as e:
        print("流程异常：", e)
        time.sleep(10)
        driver.refresh()
        continue