# 开发时间:2026/6/17 12:52
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options
from selenium.webdriver.edge.service import Service
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
import ddddocr
import random
import time

# 设置浏览器、启动浏览器
def open_edge():
    q1 = Options()
    q1.add_argument('--no-sandbox')
    q1.add_experimental_option('detach', True)
    a1 = webdriver.Edge(service=Service('msedgedriver.exe'), options=q1)
    return a1

# 初始化
ocr = ddddocr.DdddOcr(show_ad=False)
a1 = open_edge()
wait = WebDriverWait(a1, 20)

try:
    # 打开网址 + 登录
    a1.get('https://iclib.xju.edu.cn/#/ic/home')
    time.sleep(3)

    username = wait.until(EC.presence_of_element_located((By.ID, 'username')))
    password = a1.find_element(By.ID, 'password')
    button1 = a1.find_element(By.ID, 'login_submit')

    username.send_keys('20231208210')
    time.sleep(1)
    password.send_keys('ssym331155!')
    time.sleep(1)
    button1.click()
    time.sleep(1)

    # 点击进入场馆
    honghu = wait.until(EC.presence_of_element_located((By.XPATH, '//div[div[@class="title" and text()="红湖厅"]]')))
    time.sleep(2)
    a1.execute_script("arguments[0].click();", honghu)
    time.sleep(2)

    seat_clicked = False
    while True:
        try:
            wait.until(EC.presence_of_element_located((By.XPATH, '//div[@data-v-4a18570c]')))
            free_seats = a1.find_elements(By.XPATH, '//div[@data-v-4a18570c and contains(@class,"green")]')

            if len(free_seats) > 0:
                print(f"有座啦！！")
                target_seat = free_seats[0]
                seat_name = target_seat.get_attribute("title")
                a1.execute_script("arguments[0].click();", target_seat)
                print("已点击座位，进入预约流程")
                seat_clicked = True
                break
            else:
                print("还是没座")
                wait_sec1 = random.uniform(15, 18)
                time.sleep(wait_sec1)
                a1.refresh()
        except Exception as e:
            print("查座位异常：", e)
            time.sleep(5)
            a1.refresh()

    if seat_clicked:
        time.sleep(2)
        # 选择开始时间
        time_inputs = wait.until(EC.presence_of_all_elements_located((By.XPATH, '//input[@placeholder="请选择"]')))
        print("日期：", time_inputs[0].get_attribute("value"))
        a1.execute_script("arguments[0].click();", time_inputs[1])
        time.sleep(0.5)
        dropdowns = a1.find_elements(By.XPATH, '//div[contains(@class,"el-select-dropdown")]')
        items = dropdowns[6].find_elements(By.XPATH, './/li[contains(@class,"el-select-dropdown__item")]')
        target_found = False

        for item in items:
            if "disabled" in item.get_attribute("class"):
                continue
            if item.text.strip() == "14:20":
                a1.execute_script("arguments[0].click();", item)
                print("开始时间已设置为14:20")
                target_found = True
                break
        if not target_found:
            for item in items:
                if "disabled" in item.get_attribute("class"):
                    continue
                earliest_time = item.text.strip()
                a1.execute_script("arguments[0].click();", item)
                print(f"14:20不可选，已自动选择最早可选时间：{earliest_time}")
                break

        # 选择结束时间
        a1.execute_script("arguments[0].click();", time_inputs[2])
        time.sleep(0.5)
        dropdowns = a1.find_elements(By.XPATH, '//div[contains(@class,"el-select-dropdown")]')
        items = dropdowns[7].find_elements(By.XPATH, './/li[contains(@class,"el-select-dropdown__item")]')
        for item in items:
            if item.text.strip() == "23:00":
                a1.execute_script("arguments[0].click();", item)
                print("结束时间已设置为23:00")
                break

        # 打印当前选择时间
        print("\n当前选择：")
        for i, item in enumerate(time_inputs):
            print(i, "value =", item.get_attribute("value"))

        # 验证码识别 + 填写（增加重试）
        captcha_retry = 3
        while captcha_retry > 0:
            # 获取验证码图片
            captcha_img = wait.until(EC.presence_of_element_located(
                (By.XPATH, '//img[contains(@src,"/ic-web/captcha")]')
            ))
            captcha_img.screenshot("captcha.png")
            with open("captcha.png", "rb") as f:
                captcha_code = ocr.classification(f.read())
            print("OCR识别结果：", captcha_code)

            # 填写验证码
            inputs = a1.find_elements(By.XPATH, '//input[@type="text"]')
            inputs[5].clear()
            inputs[5].send_keys(captcha_code)
            time.sleep(1)

            # 提交预约
            submit_btn = wait.until(EC.element_to_be_clickable(
                (By.XPATH, '//button[.//span[text()="提交"]]')
            ))
            submit_btn.click()
            print("已点击提交")
            time.sleep(2)

            # 检测验证码错误
            try:
                wait.until(EC.presence_of_element_located(
                    (By.XPATH, '//p[@class="el-message__content" and contains(text(),"验证码错误")]')
                ))
                captcha_retry -= 1
                print(f"验证码错误，剩余重试次数：{captcha_retry}")
                time.sleep(2)
                # 刷新验证码（点击验证码图片刷新）
                captcha_img.click()
                time.sleep(1)
                continue
            except TimeoutException:
                print("预约提交成功，未检测到验证码错误！")
                break

except Exception as main_e:
    print("程序全局异常：", main_e)