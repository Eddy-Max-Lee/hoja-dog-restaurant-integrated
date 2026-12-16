import re
import textwrap

import google.generativeai as genai

from IPython.display import Markdown

import agicto_provider
from env_loader import load_env

import os
import json

def to_markdown(text):
  text = text.replace('•', '  *')
  return Markdown(textwrap.indent(text, '> ', predicate=lambda _: True))



  

class GeminiManager:
    def __init__(self):
        load_env()
        self.api_key = os.getenv("GOOGLE_API_KEY")
        self.model = "gemini-1.5-flash"
        self.model_candidates = [
            "gemini-1.5-flash",
            "gemini-1.5-pro",
            "gemini-2.0-flash",
            "gemini-2.5-flash",
            "gemini-pro",
        ]
        self.prompt_v4 = "你是一個從文章中分析並擷取特定資訊的機器人，以上可能是一段餐廳的宣傳文宣，\
                        若否，回應\"這篇貼文跟美食無關，本狗勾要強烈譴責!!!\"\
                        若是，請在閱讀完後，回傳一個JSON格式給我，並從文章中解析出JSON中需要包含的資訊。\
                        以下將敘述JSON中應該包含的項目(key)，以及您要填入的值的描述:\
                        {\
                        \"店家名稱\": ,\
                        \"店家地址\": \"(請排除門牌之外的細節資訊，例如\"號\"之後的資訊就是沒必要的)\",\
                        \"評語\": \"(整篇文章的總結，重點方在文中提到的優惠活動、店家或商品的評價，文章中想強調的特色，不要再提到地址，控制在50字內。用美食家的語氣。)\",\
                        \"推薦餐點\":請分析文章，找出其中提到的餐點、飲料名稱，逐條列舉，整理成一段30字內的敘述,\
                        \"預約方式\": 回覆文章中有提到電話號碼(沒有就回應\"本狗勾分析不出來\")\
                        }\
                        }\
                        備註:\
                        若有某些項目無法判斷，請告訴我\"文本中沒有有用的資訊\"\
                        若整篇文章與美食或餐廳無關，請告訴我\"這篇貼文跟美食無關，本狗勾要強烈譴責!!!\"\
                        地址一定要完整，包含縣市、街道、幾號，有缺就說不知道位置"
        self.prompt_v5 = """你是一個從社群貼文中分析並擷取餐廳資訊的機器人，請首先判斷上面文章是否為餐廳或小吃的宣傳文宣，\
                        若否，回應"這篇貼文跟美食無關"\
                        若是，請在閱讀完後，回傳一個標準JSON格式給我，並從文章中解析出JSON中需要包含的資訊。\
                        以下將敘述JSON中應該包含的項目(key)，以及您要填入的值的描述:\
                        {\
                        "店家名稱": (請從文章中找出這篇貼文介紹的餐廳的名字),\
                        "店家地址": "(請排除門牌之外的細節資訊，例如郵遞區號就是沒必要的。若文章中沒有包含地址，請你根據店家名稱與你本身的資料庫填上地址)",\
                        "評語": "(整篇文章的總結，重點方在文中提到的優惠活動、店家或商品的評價，文章中想強調的特色，不要再提到地址，控制在50字內。用美食家的語氣。)",\
                        "推薦餐點":請分析文章，找出其中提到的餐點、飲料名稱，逐條列舉，整理成一段30字內的敘述。若你知道這家店的google評價，也請補充。\
                        "預約方式": 回覆文章中有提到電話號碼(沒有就回應"不知道")\
                        "Google評價":(此項目請根據你本身的資料集回應)關於上文提到的餐廳/小吃攤，請問google評價如何? 若沒有資料，請填入"不知道"\
                        }\
                        }\
                        備註:\
                        若有某些項目無法判斷，請填入"不知道"\
                        若你認為這篇文章包含不只一家餐廳的介紹，請幫我將所有餐廳資訊都整理成JSON，幾間餐廳就給我幾個連續的JSON資料\
                        地址一定要完整，包含縣市、街道、幾號，有缺就填入"不知道"\
                        safetyRatings設為LOW，不要阻擋任何訊息。 """

                        
    def __filter_str(self, desstr, restr=''):
        # Preserve source languages, combining marks, punctuation and whitespace.
        # Keep the legacy signature for callers; no language whitelist applies.
        return desstr

     # 刪除井號(hastag)
    def __rm_text_after_hastag(self, input_str):
        hash_position = input_str.find("#")
        # 如果找到了"#"字符
        if hash_position != -1:
            # 返回"#"之前的所有文字
            return input_str[:hash_position]
        else:
            # 如果沒找到，返回原始字符串
            return input_str


    def __remove_interference_punctuation_4_llm_response(self, input_text):
        # 嘗試解析JSON部分
        try:

            modify_text = input_text.replace("```JSON", "").replace("```json", "").replace("```", "").replace("\'", "\"").replace("\n", "").replace(" ", "")
            print("modify_text->>>")
            print(modify_text)
            print("\n<<<<modify_text")

            # gpt_reply_json = json.loads(modify_text)
            # print("gpt_reply_json>>>>" + gpt_reply_json)

            print("stream2ReplyAndJson2 ---")
            return modify_text
        except json.JSONDecodeError:
            # 如果JSON解析失敗，返回錯誤信息
            print("json.JSONDecodeError")
            gpt_reply_json = {"error": "Invalid JSON format"}
            return "解析狗語失敗!", ""
            

    def __summarize_restaurant_info(self, json_data):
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
        reservation_method = data.get("預約方式")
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
        summary += f"5.預約方式:{reservation_method}\n"
        print("summarize_restaurant_info---")
        return summary

    def __resolve_model_name(self):
        try:
            available = []
            for m in genai.list_models():
                if "generateContent" in getattr(m, "supported_generation_methods", []):
                    available.append(m.name.replace("models/", ""))
            for candidate in self.model_candidates:
                if candidate in available:
                    return candidate
            if available:
                return available[0]
        except Exception as err:
            print(f"resolve model failed: {err}")
        return self.model

    def __extract_text(self, response):
        if hasattr(response, "text") and response.text:
            return str(response.text)
        if hasattr(response, "parts") and response.parts:
            part = response.parts[0]
            if hasattr(part, "text"):
                return str(part.text)
        return ""

    def __handle_llm_text(self, llm_response_text, fallback_msg):
        llm_response_denoise_json = {}
        if not llm_response_text:
            return fallback_msg, {}
        if "這篇貼文跟美食無關" in llm_response_text:
            return llm_response_text, {}

        llm_response_denoise = self.__remove_interference_punctuation_4_llm_response(llm_response_text)
        print("llm_response_denoise: " + str(llm_response_denoise))
        if isinstance(llm_response_denoise, str):
            try:
                llm_response_denoise_json = json.loads(llm_response_denoise)
                print("JSON解析成功")
            except json.JSONDecodeError:
                print("解析錯誤：提供的字符串不是有效的JSON格式。")
                return "不好意思，本狗勾看不懂LLM說的話...", {}

        human_read_summarized = self.__summarize_restaurant_info(llm_response_denoise_json)
        print("human_read_summarized: " + str(human_read_summarized))
        return human_read_summarized, llm_response_denoise_json

    # Public
    def getGemmniReply(self, text_to_check):
        fallback_msg = "不好意思，本狗勾目前有點忙，請稍後再試一次。"

        filtered_text = self.__filter_str(str(text_to_check))
        prompt = "社群貼文內容-->" + filtered_text + self.prompt_v5

        agicto_text = agicto_provider.try_chat_text(
            messages=[{"role": "user", "content": prompt}],
            endpoint="gemini_manager_summary",
        )
        if agicto_text:
            return self.__handle_llm_text(agicto_text, fallback_msg)

        if not self.api_key:
            return "GOOGLE_API_KEY 未設定。", {}

        genai.configure(api_key=self.api_key)
        print("getGemmniReply() +++1>>>{text_to_check}")
        try:
            print("getGemmniReply() +++1.5>>>{text_to_check}")

            selected_model = self.__resolve_model_name()
            print(f"getGemmniReply() using model: {selected_model}")
            model = genai.GenerativeModel(selected_model)
            llm_response = model.generate_content(prompt)
            llm_response_text = self.__extract_text(llm_response)
            print("getGemmniReply(): +++4.4: " + llm_response_text)

            return self.__handle_llm_text(llm_response_text, fallback_msg)
        except Exception as err:
            print(f"Error code: {err}")
            return fallback_msg, {}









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


# manager = GeminiManager()
# prepare_to_reply, gpt_reply_json = GeminiManager.getGemmniReply(manager, text_to_check)
# #summarize_restaurant_info(gpt_reply_json)
# # print("str(gpt_reply):\n" + str(gpt_reply))

# # prepare_to_reply, gpt_reply_json = OpenaiManager.stream2ReplyAndJson(str(gpt_reply))

# print("prepare_to_reply:\n" + str(prepare_to_reply))

# print("\nGPT Reply JSON:", gpt_reply_json)
# #print("\nGPT Reply summary:", summarize_restaurant_info(gpt_reply_json))
