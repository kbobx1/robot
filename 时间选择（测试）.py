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