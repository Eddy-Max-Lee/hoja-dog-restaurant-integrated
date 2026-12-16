import os
from openai import OpenAI
from openai import AsyncOpenAI

import json

import agicto_provider


class OpenaiManager:
    def __init__(self):
        self.api_key = os.getenv("OPENAI_API_KEY", "")
        self.prompt_v1 = "你是一個從文章中分析並擷取特定資訊的機器人，以上一段店家的宣傳文宣，請在閱讀完後，回答我6個問題(嚴格按照以下格式、欄位名稱):\
        1.店家名稱:\
        2.店家地址:(請排除門牌之外的資訊)\
        3.評語:(整篇文章的總結，重點方在文中提到的優惠活動、店家或商品的評價，文章中想強調的特色，不要再提到地址，控制在50字內。用美食家的語氣。)\
        4.推薦餐點:(請分析文章，找出其中提到的餐點、飲料名稱，逐條列舉)\
        5.預約方式:(電話訂位資訊、網站之類的，逐條列舉)\
        6.HOJAJSON:(此欄請再將以上1~5欄轉寫成標準JSON格式(使用雙引號\"框住各字串)，並確保json格式正確可解析。逐條列舉的項目要分支子key。)\
        若有某些項目無法判斷，請告訴我\"文本中沒有有用的資訊\"\
        若整篇文章與美食或餐廳無關，請告訴我\"這篇貼文跟美食無關，本狗勾要強烈譴責!!!\"\
        地址一定要完整，包含縣市、街道、幾號，有缺就說不知道位置"

        self.prompt_v2 = "你是一個從文章中分析並擷取特定資訊的機器人，以上可能是一段餐廳的宣傳文宣，\
        若否，回應\"這篇貼文跟美食無關，本狗勾要強烈譴責!!!\"\
        若是，請在閱讀完後，回傳一個JSON格式給我，並從文章中解析出JSON中需要包含的資訊。\
        以下將敘述JSON中應該包含的項目(key)，以及您要填入的值的描述:\
        {\
        \"店家名稱\": ,\
        \"店家地址\": \"(請排除門牌之外的資訊)\",\
        \"評語\": \"(整篇文章的總結，重點方在文中提到的優惠活動、店家或商品的評價，文章中想強調的特色，不要再提到地址，控制在50字內。用美食家的語氣。)\",\
        \"推薦餐點\":請分析文章，找出其中提到的餐點、飲料名稱，逐條列舉，例如 [\
            \"餐點一\",\
            \"餐點二\",\
            \"餐點三\"\
        ],\
        \"預約方式\": (沒有就回應\"本狗勾分析不出來\")電話訂位資訊、網站之類的，請逐條列出，格式如 {\
            \"IG: @ANNDDF\",\
            \"電話:XXXXXXXXXX\",\
            \"其他:XXXXXXXXXX\",\
        }\
        }\
        備註:\
        若有某些項目無法判斷，請告訴我\"文本中沒有有用的資訊\"\
        若整篇文章與美食或餐廳無關，請告訴我\"這篇貼文跟美食無關，本狗勾要強烈譴責!!!\"\
        地址一定要完整，包含縣市、街道、幾號，有缺就說不知道位置"


        self.prompt_v3 = "你是一個從文章中分析並擷取特定資訊的機器人，以上可能是一段餐廳的宣傳文宣，\
        若否，回應\"這篇貼文跟美食無關，本狗勾要強烈譴責!!!\"\
        若是，請在閱讀完後，回傳一個JSON格式給我，並從文章中解析出JSON中需要包含的資訊。\
        以下將敘述JSON中應該包含的項目(key)，以及您要填入的值的描述:\
        {\
        \"店家名稱\": ,\
        \"店家地址\": \"(請排除門牌之外的資訊)\",\
        \"評語\": \"(整篇文章的總結，重點方在文中提到的優惠活動、店家或商品的評價，文章中想強調的特色，不要再提到地址，控制在50字內。用美食家的語氣。)\",\
        \"推薦餐點\":請分析文章，找出其中提到的餐點、飲料名稱，逐條列舉，整理成一段30字內的敘述,\
        \"預約方式\": (沒有就回應\"本狗勾分析不出來\")，整理成一段30字內的敘述,\
        }\
        }\
        備註:\
        若有某些項目無法判斷，請告訴我\"文本中沒有有用的資訊\"\
        若整篇文章與美食或餐廳無關，請告訴我\"這篇貼文跟美食無關，本狗勾要強烈譴責!!!\"\
        地址一定要完整，包含縣市、街道、幾號，有缺就說不知道位置"
    # os.environ["MAKE_SOMETHING_UP"] = 'some_string'
    # os.environ["PROMPT_V1"] = "你是一個從文章中分析並擷取特定資訊的機器人，以上一段店家的宣傳文宣，請在閱讀完後，回答我兩個問題(嚴格按照以下格式):\
    # 1.店家名稱:\
    # 2.店家地址:\
    # 3.評語:(整篇文章的總結，重點方在文中提到的優惠活動、店家或商品的評價，文章中想強調的特色，不要再提到地址，控制在50字內)\
    # 4.推薦餐點:(請分析文章，找出其中提到的餐點、飲料名稱，逐條列舉)\
    # 5.預約方式:(電話訂位資訊、網站之類的，逐條列舉)\
    # 6.HOJAJSON:(最後，請另外將以上資訊寫成JSON格式，同時回應給我。逐條列舉的項目要分支子key)\ 6.HOJAJSON:(此欄請另外再將以上資訊寫成標準JSON格式，同時回應給我，並確保json格式正確可解析。逐條列舉的項目要分支子key。)\
    # 若無法判斷，請告訴我\"文本中沒有有用的資訊\"\
    # 地址一定要完整，包含縣市、街道、幾號，有缺就說不知道位置"


        #     \"店家名稱\": \"小小麥鮨遇\",\
        # \"店家地址\": \"台中市北區學士路196巷9號\",\
        # \"評語\": \"$888無菜單料理，生魚片和握壽司可續，CP值很高，推薦試試看。\",\
        # \"推薦餐點\": [\"時令生魚片\", \"手握壽司捲\", \"炙燒天使紅蝦\", \"烤鮮魚下巴\", \"黑松露茶碗蒸\", \"月見和牛小丼\"],\
        # \"預約方式\": [\"電話\":\"0987654321\", \"粉專\": \"@komugi.a9\"]\
        # } )\
            #         \"電話\": \"(若有提及才列出此key)\"\
            # \"網站\": \"(若有提及才列出此key)\"\

    def summarize_restaurant_info(self, json_data):
        # Load JSON data if it's a string, otherwise assume it's already a dictionary
        print("summarize_restaurant_info+++ json_data= " + str(json_data))
        if isinstance(json_data, str):
            print("summarize_restaurant_info+++ 1")

            #data = json.loads(json_data.strip().decode('utf-8', "replace").encode("utf-8", "ignore"))
            data = json.loads(json_data)

            #data = json_data
        else:
            print("summarize_restaurant_info+++ 2")
            data = json_data

        # Extract information from JSON
        print("summarize_restaurant_info+++ 3")
        name = data.get("店家名稱")
        print("summarize_restaurant_info+++ 3.1 " + name)
        address = data.get("店家地址")
        review = data.get("評語")
        print("summarize_restaurant_info+++ 3.5")
        recommended_dishes = data.get("推薦餐點")
        print("summarize_restaurant_info+++ 3.6")
        reservation_method = data.get("預約方式", "未提供")
        # recommended_dishes = data.get("推薦餐點", [])
        # reservation_method = data.get("預約方式", {}).get("電話", "未提供")
        print("summarize_restaurant_info+++ 4")
        # Create a summary
        summary = f"1.店家名稱: {name}\n"
        summary += f"2.店家地址: {address}\n"
        summary += f"3.評語: {review}\n"
        summary += "4.推薦餐點:\n"
        #for dish in recommended_dishes:
        summary += f"- {recommended_dishes}\n"
        summary += "5.預約方式:\n"
        summary += f"- {reservation_method}\n"
        print("summarize_restaurant_info---")
        return summary

    def stream2ReplyAndJson2(self, input_text):
        # 嘗試解析JSON部分
        try:

            modify_text = input_text.replace("```json", "").replace("```", "").replace("\'", "\"").replace("\n", "").replace(" ", "")
            print("modify_text->>>")
            print(modify_text)
            print("\n<<<<modify_text")

            # gpt_reply_json = json.loads(modify_text)
            # print("gpt_reply_json>>>>" + gpt_reply_json)
            summary = self.summarize_restaurant_info(modify_text)
            print("stream2ReplyAndJson2 ---")
            return summary, modify_text
        except json.JSONDecodeError:
            # 如果JSON解析失敗，返回錯誤信息
            print("json.JSONDecodeError")
            gpt_reply_json = {"error": "Invalid JSON format"}
            return "解析狗語失敗!", ""
            

        

    def stream2ReplyAndJson(self, input_text):
        # 尋找"6. HOJAJSON:"標籤的索引
        json_start_index = input_text.find("HOJAJSON:")

        # 如果沒有找到標籤，返回整個文本和空的JSON
        if json_start_index == -1:
            print("json_start_index == -1")
            return input_text, {}

        # 分割文本
        prepare_to_reply = input_text[:json_start_index-3].strip()
        json_text = input_text[json_start_index:].strip()

        # 嘗試解析JSON部分
        try:
            # 移除"6. HOJAJSON:"標籤以獲得純JSON文本
            json_start_index = json_text.find("{")
            json_text = json_text[json_start_index:]

            modify_text = json_text.replace("```json", "").replace("```", "").replace("\'", "\"")
            print("modify_text->>>")
            print(modify_text)

            gpt_reply_json = json.loads(modify_text)
        except json.JSONDecodeError:
            # 如果JSON解析失敗，返回錯誤信息
            gpt_reply_json = {"error": "Invalid JSON format"}
            print("json.JSONDecodeError")

        return prepare_to_reply, gpt_reply_json

    def getChatgpt35Reply(self, text_to_check): # prompt_v1
        user_content = text_to_check + self.prompt_v3

        agicto_text = agicto_provider.try_chat_text(
            messages=[{"role": "user", "content": user_content}],
            endpoint="openai_manager_summary",
        )
        if agicto_text:
            return self.stream2ReplyAndJson2(agicto_text)

        if not self.api_key:
            return "OPENAI_API_KEY 未設定", {}

        client = OpenAI(
            api_key=self.api_key  # this is also the default, it can be omitted
        )

        stream = client.chat.completions.create(
            model="gpt-3.5-turbo-1106",
            messages=[{"role": "user", "content": user_content}],
            stream=True,
        )
        gpt_reply = ""
        for chunk in stream:
            if chunk.choices[0].delta.content is not None:
                print(chunk.choices[0].delta.content, end="")
                gpt_reply += str(chunk.choices[0].delta.content)       

        return self.stream2ReplyAndJson2(gpt_reply)







# # # 要检查的文本
# text_to_check = "全台首間！韓鍋料理吃到飽插旗台北西門啦😍多種嫩豆腐鍋、韓式料理任你吃到飽！不用飛韓國也能吃到道地美味🇰🇷\
# \
# 🌟 12/4-12/31期間「2人同行，1人8折」\
# \
# 【主食：嫩豆腐鍋】\
# 湯底有經典、泡菜、麻辣、蔬菜4種可以挑選，主食則有海鮮、牛、豬3種🔥甚至還有替素食朋友準備的「綜合菇菇嫩豆腐鍋(五辛素)」😍\
# 重點是！每一鍋份量都小小的、沒有澱粉類主食，方便大家能點多樣口味來嚐鮮😆\
# \
# 【熟食自助吧／涼拌小菜／甜點】\
# 自助吧根本就是縮小版的韓式餐廳😆韓式煎餅、經典韓國料理、韓式熟食、經典炸物、甜點、小菜一次滿足，通通都能任你吃😍\
# 除了一般常見的炸雞、拌飯外，這邊也能找到台灣少見的韓式料理🔥例如：肉包菜、涼拌芝麻糊蓮藕、黑糖花生豆腐花、白菜煎餅、韓式水果花菜⋯\
# \
# 【推薦必拿品項】\
# 💡 黑糖花生豆腐花：豆腐花口感介於豆花及嫩豆腐間，搭配滿滿黑糖+花生，香氣十足卻不甜膩！我自己當天吃超多份🤣\
# 💡 涼拌芝麻糊蓮藕：淡淡的芝麻堅果香，搭配脆口的蓮藕，清爽又開胃！\
# 💡 馬鈴薯起司煎餅：剛出爐的時候一定要拿！煎得微焦的馬鈴薯，搭配滿滿起司，香氣十足又療癒\
# ———————\
# 💰 成人$498元｜兒童(110~140cm)$250元/人\
# 🔹以上收費均需另加10%清潔費\
# 🔹用餐時間：90分鐘\
# (入場即開始計算,需全員到齊方可入場)\
# ———————\
# 🛒 @gangneungama_ximen\
# 🏠 江陵阿嬤강릉할매韓鍋料理吃到飽-西門店\
# 📍地址：台北市萬華區西寧南路123號4樓(唐吉訶德樓上)\
# ☎️ 電話：02-23310501\
# \
# ⏰ 營業時間：(全日供餐無休息)\
# 🔸週日至週四11:00~22:00(收客至20:30)\
# 🔸週五、週六11:00~22:30(收客至21:00)\
# ————————\
# #西門町 #韓式料理 #萬華美食 #韓國 #吃到飽 #西門美食 #韓國美食 #taipeifood #台北餐廳 #korea #taipei"


# manager = OpenaiManager()
# prepare_to_reply, gpt_reply_json = OpenaiManager.getChatgpt35Reply(manager, text_to_check)
# #summarize_restaurant_info(gpt_reply_json)
# # print("str(gpt_reply):\n" + str(gpt_reply))

# # prepare_to_reply, gpt_reply_json = OpenaiManager.stream2ReplyAndJson(str(gpt_reply))

# print("prepare_to_reply:\n" + str(prepare_to_reply))

# print("\nGPT Reply JSON:", gpt_reply_json)
# #print("\nGPT Reply summary:", summarize_restaurant_info(gpt_reply_json))





# # Example usage
# json_input = {
#     "店家名稱": "Hâo Labo法式小館",
#     "店家地址": "高雄市左營區重化街22號",
#     "評語": "新開幕的 Hâo Labo法式小館，位於左營區自由黃昏市場附近，提供精緻的法式料理。店家透過挑選當日新鮮的食材，以創意又豐富的套餐菜單讓顧客享用美食的同時感受飽足和滿足。",
#     "推薦餐點": [
#         "日本宮崎和牛",
#         "紐西蘭高地和羊",
#         "屏東六堆黑豬戰斧"
#     ],
#     "預約方式": {
#         "電話": "07-3501092"
#     }
# }
# RET_TXT = summarize_restaurant_info(json_input)
# print(RET_TXT)



# json_input ={
#   "店家名稱": "海潮食堂",
#   "店家地址": "香港觀塘成業街成業工業大廈",
#   "評語": "香港道地食堂，老闆和店員親切，鹹的甜的都很推薦，值得一試。",
#   "推薦餐點": "蔥花蛋、牛腩蘿蔔炆、煎米粉、魔鬼西多士/薄多士、煉乳和阿華田",
#   "預約方式": "本狗勾分析不出來"
# }

# str_input ="\
#         \"店家名稱\": \"海潮食堂\",\
#   \"店家地址\": \"香港觀塘成業街成業工業大廈\",\
#   \"評語\": \"香港道地食堂，老闆和店員親切，鹹的甜的都很推薦，值得一試。\",\
#   \"推薦餐點\": \"蔥花蛋、牛腩蘿蔔炆、煎米粉、魔鬼西多士/薄多士、煉乳和阿華田\",\
#   \"預約方式\": \"本狗勾分析不出來\"\
# }"

# str_input = "{\"店家名稱\":\"鬼金棒\",\"店家地址\":\"高雄市左營區至真路186號\",\"評語\":\"這家麵店的辣麻味噌拉麵非常辣，有看到客人只吃了一點點就受不了了，氣氛有點壓力，但麵還不錯。\",\"推薦餐點\":\"辣麻味噌拉麵\",\"預約方式\":\"本狗勾分析不出來\"}"

# manager = OpenaiManager()
# RET_TXT = manager.summarize_restaurant_info(str_input)
# print(RET_TXT)
