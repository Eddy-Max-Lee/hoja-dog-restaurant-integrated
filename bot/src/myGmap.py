from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait
from selenium.webdriver.common.by import By
from selenium import webdriver
from bs4 import BeautifulSoup
import time

from lxml import etree

import googlemaps
import os
from env_loader import load_env



class GmapManager:
    def __init__(self):
        load_env()
        self.api_key = os.getenv("GOOGLE_MAPS_API_KEY")
      

    def _getLocNameByUrl(self, url):    
        location_name = "Unknown"

        opt = webdriver.ChromeOptions()
        opt.add_argument("--no-sandbox")
        opt.add_argument("--disable-dev-shm-usage")

        opt.add_argument('--headless')

        browser = webdriver.Chrome(options=opt)


        browser.get(url)
        #time.sleep(1)


        html_content = browser.page_source


        browser.quit()


        soup = BeautifulSoup(html_content, 'html.parser')


        target_name_class = "DUwDvf lfPIob" 
        location_name_paragraph = soup.find_all(class_=target_name_class)




        #if paragraph:
        for i in location_name_paragraph:
            print(i.text.strip())
            location_name = i.text.strip()

        return str(location_name)
    
    def getGmapUrlByShopName(self, loc_url):
        pass

    def getLocDetailByUrl(self, loc_url):

        loc_name = self._getLocNameByUrl(loc_url)

        #loc_name = '嘎哩奔 熟成咖哩 | 日式漢堡排 (僅現場候位)'
        print("=====")
        print(loc_name)
        print("=====")



        # 初始化Google Maps客户端
        if not self.api_key:
            raise RuntimeError("GOOGLE_MAPS_API_KEY is missing")
        gmaps = googlemaps.Client(key=self.api_key)

        location = "台灣"
        
        # 搜索餐厅
        places_result = gmaps.places(loc_name, language="zh-TW")

        # Search for the restaurant

        place_text = "川畝園"

        # Set language parameter to 'zh-CN' for Chinese (Simplified)
        #results = client.places_nearby(location=location, place_text=place_text, language="zh-CN")

        print(places_result)

        # 获取第一个搜索结果的地点ID
        place_id = places_result['results'][0]['place_id']

        # 使用地点ID获取餐厅详细信息
        place_details = gmaps.place(place_id=place_id)

        # 打印餐厅的名称和评分
        print(place_details['result']['name'])
        print(place_details['result']['rating'])

        # 如果你想获取评论，可以这样做：
        for review in place_details['result'].get('reviews', []):
            print(review['author_name'])
            print(review['rating'])
            print(review['text'])

        address = place_details['result']['formatted_address']

        print(f"address: {address}")


        # 获取经纬度
        location = place_details['result']['geometry']['location']
        latitude = location['lat']
        longitude = location['lng']
        print(f"Latitude: {latitude}, Longitude: {longitude}")

        # 构造Google Maps链接
        maps_link = f"https://www.google.com/maps/search/?api=1&query={latitude},{longitude}"
        print(f"Google Maps Link: {maps_link}")
            
 
#manager = GmapManager()
#manager.getLocDetailByUrl('https://maps.app.goo.gl/NuqagzmqknfwaonM7?g_st=il')





        # # 解析 HTML
        # tree = etree.HTML(html_content)

        # # 使用 XPath 表达式提取内容
        # xpath_expression = '''//*[@id="mount_0_0_gX"]/div/div/div[2]/div/div/div[1]/div[1]/div[2]/section/main/div/div[1]/div/div[2]/div/div[1]/div/div[2]/div/div[1]/div[1]/div/span/span/div/a/div/div/span'''
        # result = tree.xpath(xpath_expression)

        # # 输出结果
        # if result:
        #     for element in result:
        #         print(element.text)
        # else:
        #     print("result not found")
            


#//*[@id="mount_0_0_gX"]/div/div/div[2]/div/div/div[1]/div[1]/div[2]/section/main/div/div[1]/div/div[2]/div/div[1]/div/div[2]/div/div[1]/div[1]/div/span/span/div/a/div/div/span

#<a class="x1i10hfl xjqpnuy xa49m3k xqeqjp1 x2hbi6w xdl72j9 x2lah0s xe8uvvx xdj266r x11i5rnm xat24cr x1mh8g0r x2lwn1j xeuugli x1hl2dhg xggy1nq x1ja2u2z x1t137rt x1q0g3np x1lku1pv x1a2a7pz x6s0dn4 xjyslct x1ejq31n xd10rxx x1sy0etr x17r0tee x9f619 x1ypdohk x1f6kntn xwhw2v2 xl56j7k x17ydfre x2b8uid xlyipyv x87ps6o x14atkfc xcdnw81 x1i0vuye xjbqb8w xm3z3ea x1x8b98j x131883w x16mih1h x972fbf xcfux6l x1qhh985 xm0m39n xt0psk2 xt7dq6l xexx8yu x4uap5 x18d9i69 xkhd6sd x1n2onr6 x1n5bzlp xqnirrm xj34u2y x568u83" href="/foodiee_diaryy/" role="link" tabindex="0">foodiee_diaryy</a>

#<a class="x1i10hfl xjqpnuy xa49m3k xqeqjp1 x2hbi6w xdl72j9 x2lah0s xe8uvvx xdj266r x11i5rnm xat24cr x1mh8g0r x2lwn1j xeuugli x1hl2dhg xggy1nq x1ja2u2z x1t137rt x1q0g3np x1lku1pv x1a2a7pz x6s0dn4 xjyslct x1ejq31n xd10rxx x1sy0etr x17r0tee x9f619 x1ypdohk x1f6kntn xwhw2v2 xl56j7k x17ydfre x2b8uid xlyipyv x87ps6o x14atkfc xcdnw81 x1i0vuye xjbqb8w xm3z3ea x1x8b98j x131883w x16mih1h x972fbf xcfux6l x1qhh985 xm0m39n xt0psk2 xt7dq6l xexx8yu x4uap5 x18d9i69 xkhd6sd x1n2onr6 x1n5bzlp xqnirrm xj34u2y x568u83" href="/jin_food26/" role="link" tabindex="0">jin_food26</a>
