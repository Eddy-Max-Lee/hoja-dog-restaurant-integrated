import json
import os
import hashlib
import psycopg2
from psycopg2 import sql
from psycopg2.extras import Json, RealDictCursor

from db_values import optional_float
from env_loader import required_secret
from hoja_place_core.repository import PlaceRepository
from hoja_place_core.service import PlaceImportService


_NOTEBOOK_REGISTRY_SQL = """
CREATE TABLE IF NOT EXISTS hoja_notebooks (
    notebook_id TEXT PRIMARY KEY,
    notebook_name TEXT,
    notebook_type TEXT NOT NULL,
    owner_user_id TEXT,
    owner_group_id TEXT,
    source_table_name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""


def ensure_notebook_registry_table(connection):
    """Create the Recorder-owned notebook registry required by place core."""
    with connection.cursor() as cursor:
        cursor.execute(_NOTEBOOK_REGISTRY_SQL)
    connection.commit()


def _existing_candidate_enricher(candidate, _source):
    """Recorder already performed provider enrichment before persistence."""
    if candidate is None:
        raise ValueError("Recorder normalized imports require a place candidate")
    return candidate, 0


def create_place_import_service(connection, enricher=None):
    """Build the shared import service without opening a connection at import time."""
    return PlaceImportService(
        PlaceRepository(connection),
        enricher or _existing_candidate_enricher,
    )


def _normalized_text(value):
    return str(value or "").strip()


def _is_unknown_value(value):
    text = _normalized_text(value).lower()
    return text in {"", "unknown", "不知道", "未提供", "none", "null"}


def _build_location_id(shop_name, address, gmap_link=""):
    base = "|".join(
        [
            _normalized_text(shop_name).lower(),
            _normalized_text(address).lower(),
            _normalized_text(gmap_link).lower(),
        ]
    )
    return hashlib.md5(base.encode("utf-8")).hexdigest()


def payload_location_id(data):
    """Return the legacy row id that ``insert_data_into_db`` stores for a Recorder payload."""
    return data.get("location_id") or _build_location_id(
        data.get("店家名稱", ""),
        data.get("店家地址", ""),
        data.get("gmap_link", "Unknown"),
    )

class DatabaseManager:
    def __init__(self, user_id):
        self.conn = psycopg2.connect(
            dbname=os.getenv("POSTGRES_DB", "hoja"),
            user=os.getenv("POSTGRES_USER", "postgres"),
            password=required_secret("POSTGRES_PASSWORD"),
            host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
            port=int(os.getenv("POSTGRES_PORT", "5432")),
        )
        self.user_id = user_id

    def check_and_create_table(self):
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL("CREATE TABLE IF NOT EXISTS {} ("
                        "location_id TEXT, "
                        "shop_name TEXT, address TEXT, conclusion TEXT, "
                        "recomm_dish TEXT, contact TEXT, latitude TEXT, "
                        "longtitude TEXT, post_url TEXT, post_author TEXT, "
                        "preview_image_url TEXT, preview_image_path TEXT, "
                        "gmap_link TEXT, google_rating DOUBLE PRECISION, google_review TEXT, user_review TEXT, "
                        "google_good_review TEXT, google_bad_review TEXT, "
                        "booking_url TEXT, promo_summary TEXT, google_rating_count INTEGER, "
                        "opening_hours_text TEXT, opening_hours_raw JSONB, opening_hours_structured JSONB, "
                        "detail_json JSONB, parking_cache_json JSONB, parking_cache_updated_at TIMESTAMPTZ);").format(
                    sql.Identifier(self.user_id))
            )
            cur.execute(
                sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS location_id TEXT;").format(
                    sql.Identifier(self.user_id)
                )
            )
            cur.execute(
                sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS gmap_link TEXT;").format(
                    sql.Identifier(self.user_id)
                )
            )
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS preview_image_url TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS preview_image_path TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS google_rating DOUBLE PRECISION;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS google_review TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS user_review TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS google_good_review TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS google_bad_review TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS booking_url TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS promo_summary TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS google_rating_count INTEGER;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS opening_hours_text TEXT;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS opening_hours_raw JSONB;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS opening_hours_structured JSONB;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS detail_json JSONB;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS parking_cache_json JSONB;").format(sql.Identifier(self.user_id)))
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS parking_cache_updated_at TIMESTAMPTZ;").format(sql.Identifier(self.user_id)))
            cur.execute(
                sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (location_id);").format(
                    sql.Identifier(f"idx_{self.user_id}_location_id"),
                    sql.Identifier(self.user_id),
                )
            )
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {}
                    SET location_id = md5(
                        lower(COALESCE(BTRIM(shop_name), '')) || '|' ||
                        lower(COALESCE(BTRIM(address), '')) || '|' ||
                        lower(COALESCE(BTRIM(gmap_link), ''))
                    )
                    WHERE COALESCE(BTRIM(location_id), '') = ''
                    """
                ).format(sql.Identifier(self.user_id))
            )
            self.conn.commit()

        

    def insert_data_into_db(self, json_str):
        #modify_json_str = json_str.replace("```json", "").replace("```", "").replace("\'", "\"")
        print("insert_data_into_db-0:" + str(json_str))
        #data = json.loads(str(modify_json_str))

        if isinstance(json_str, str):
            print("summarize_restaurant_info+++ 1")

            #data = json.loads(json_data.strip().decode('utf-8', "replace").encode("utf-8", "ignore"))
            data = json.loads(json_str)

            #data = json_data
        else:
            print("summarize_restaurant_info+++ 2")
            data = json_str

       # data = json_str
        print("insert_data_into_db-1")

        shop_name = data["店家名稱"]
        address = data["店家地址"]
        conclusion = data.get("評語", '')
        recomm_dish = data.get("推薦餐點", '不知道')
        contact =  data.get("預約方式", '不知道')

        latitude =  data.get("地圖經度", 'Unknown')
        longtitude =  data.get("地圖緯度", 'Unknown')
        post_url =  data.get("貼文連結", '')
        post_author =  data.get("貼文作者", 'unknown_user')
        preview_image_url = str(data.get("preview_image_url") or "").strip()
        preview_image_path = str(data.get("preview_image_path") or "").strip()
        if preview_image_path and "/" in preview_image_path:
            preview_image_path = preview_image_path.rsplit("/", 1)[-1].strip()
        gmap_link = data.get("gmap_link", "Unknown")
        raw_google_rating = data.get("Google星等")
        google_rating = optional_float(raw_google_rating, minimum=0.0, maximum=5.0)
        if google_rating is None and str(raw_google_rating or "").strip().lower() not in {
            "", "unknown", "未知", "不知道", "none", "null"
        }:
            print(f"invalid google rating normalized to null: {str(raw_google_rating)[:32]}")
        google_review = data.get("Google評價", "不知道")
        user_review = data.get("你的評價", conclusion)
        google_good_review = data.get("google_good_review", data.get("Google好評總結", "不知道"))
        google_bad_review = data.get("google_bad_review", data.get("Google差評總結", "不知道"))
        booking_url = data.get("booking_url", data.get("訂位網站", ""))
        promo_summary = data.get("promo_summary", data.get("優惠活動", ""))
        google_rating_count = data.get("google_rating_count")
        opening_hours_text = data.get("營業時間", data.get("opening_hours_text", "不知道"))
        opening_hours_raw = data.get("營業時間原始資料", data.get("opening_hours_raw"))
        opening_hours_structured = data.get("營業時間結構化資料", data.get("opening_hours_structured"))
        location_id = payload_location_id(data)
        detail_json = data.get("detail_json")
        if not isinstance(detail_json, dict):
            detail_json = {}
        detail_json = {
            **detail_json,
            "source_trace": data.get("source_trace") or detail_json.get("source_trace") or {},
            "opening_hours_raw": opening_hours_raw,
            "opening_hours_structured": opening_hours_structured,
        }



        print("insert_data_into_db-2")
        print(shop_name)


        with self.conn.cursor() as cur:
            print("insert_data_into_db-3")
            cur.execute(
                sql.SQL(
                    "INSERT INTO {} (location_id, shop_name, address, conclusion, recomm_dish, contact, latitude, longtitude, post_url, post_author, preview_image_url, preview_image_path, gmap_link, google_rating, google_review, user_review, google_good_review, google_bad_review, booking_url, promo_summary, google_rating_count, opening_hours_text, opening_hours_raw, opening_hours_structured, detail_json) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                ).format(
                    sql.Identifier(self.user_id)),
                (
                    location_id, shop_name, address, conclusion, recomm_dish, contact, latitude, longtitude, post_url, post_author,
                    preview_image_url or None, preview_image_path or None,
                    gmap_link, google_rating, google_review, user_review, google_good_review, google_bad_review,
                    booking_url, promo_summary,
                    int(google_rating_count) if google_rating_count not in (None, "") else None,
                    opening_hours_text,
                    Json(opening_hours_raw) if opening_hours_raw is not None else None,
                    Json(opening_hours_structured) if opening_hours_structured is not None else None,
                    Json(detail_json),
                )
            )
            print("insert_data_into_db-4")

            self.conn.commit()
            print("insert_data_into_db-5")

        print("insert_data_into_db---")

    def has_location_id(self, location_id):
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL("SELECT 1 FROM {} WHERE COALESCE(BTRIM(location_id), '') = %s LIMIT 1").format(
                    sql.Identifier(self.user_id)
                ),
                (str(location_id or "").strip(),),
            )
            return cur.fetchone() is not None

    def update_parking_cache(self, location_id, parking_cache_json):
        with self.conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    """
                    UPDATE {}
                    SET parking_cache_json = %s::jsonb,
                        parking_cache_updated_at = NOW()
                    WHERE COALESCE(BTRIM(location_id), '') = %s
                    """
                ).format(sql.Identifier(self.user_id)),
                (json.dumps(parking_cache_json or [], ensure_ascii=False), str(location_id or "").strip()),
            )
            updated_rows = cur.rowcount
            self.conn.commit()
            return updated_rows


    def print_all_table_names(self):
        # Create a cursor object
        cur = self.conn.cursor()

        # Execute a query to retrieve all table names in the current database
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")

        # Fetch all the results
        tables = cur.fetchall()

        # Print the name of each table
        for table in tables:
            print(table[0])

        # Close the cursor
        cur.close()

    def find_closest_shops(self, lat, lng):

        
        # SQL查詢，利用地理空間查詢計算距離並排序
        # 請確保你的表名和列名與此查詢相匹配
        table_name = self.user_id
        query = f"""
        SELECT shop_name, address, conclusion, recomm_dish, contact, latitude, longtitude, gmap_link
        FROM "{table_name}"
        WHERE latitude != 'Unknown' AND longtitude != 'Unknown'
        ORDER BY (
            (CAST(latitude AS FLOAT) - %s)^2 + 
            (CAST(longtitude AS FLOAT) - %s)^2
        ) ASC
        LIMIT 3
        """
        
        try:
            # 連接到數據庫
            cursor = self.conn.cursor(cursor_factory=RealDictCursor)
            
            # 執行SQL查詢
            cursor.execute(query, (lat, lng))
            
            # 獲取查詢結果
            results = cursor.fetchall()
            
            return results
        except Exception as e:
            print(f"Database connection failed due to {e}")
        finally:
                cursor.close()

        def find_shops_by_address(self, search_string):
            # SQL查询，使用LIKE操作符进行模糊匹配
            # 请确保你的表名和列名与此查询相匹配
            table_name = self.user_id
            query = f"""
            SELECT shop_name, address, conclusion, recomm_dish, contact, latitude, longitude, post_url
            FROM "{table_name}"
            WHERE address LIKE %s
            """
            
            # 构造包含通配符的搜索字符串
            search_pattern = f"%{search_string}%"
            
            try:
                # 连接到数据库
                cursor = self.conn.cursor()
                
                # 执行SQL查询
                cursor.execute(query, (search_pattern,))
                
                # 获取查询结果
                results = cursor.fetchall()
                
                return results
            except Exception as e:
                print(f"Database connection failed due to {e}")
            finally:
                if cursor is not None:
                    cursor.close()



        
    def close(self):
        self.conn.close()





# def describe_shops(shops):
#     descriptions = []  # 用於存儲所有商店的描述
#     for shop in shops:
#         # 對每個商店的資訊進行格式化
#         description = f"\"{shop['shop_name']}\"位於{shop['address']}。" \
#                       f"總結：{shop['conclusion']} \n" \
#                       f"推薦菜品包括：{shop['recomm_dish']}。" \
#                       f"訂位電話：{shop['contact']}。\n\n"
#         descriptions.append(description)
    
#     # 將所有描述合併成一段文字，每個描述之間用空行隔開
#     return '\n\n'.join(descriptions)

# # Example usage
# user_id = "U00000000000000000000000000000000"  # replace with actual user_id 
# db_manager = DatabaseManager(user_id)

# results = db_manager.find_closest_shops(lat=25.033964, lng=121.564468)
# print(results)
# #db_manager.close()

# # db_manager.check_and_create_table()

# # your_json_str = " \n{\"店家名稱\": \"江陵阿嬤강릉할매韓鍋料理吃到飽-西門店\", \"店家地址\": \"台北市萬華區西寧南路123號4樓(唐吉訶德樓上)\", \"評語\": \"韓鍋料理吃到飽，口味豐富，推薦黑糖花生豆腐花、涼拌芝麻糊蓮藕、馬鈴薯起司煎餅。\", \"推薦餐點\": [\"嫩豆腐鍋(湯底有經典、泡菜、麻辣、蔬菜4種可挑選)\", \"海鮮\", \"牛\", \"豬\", \"綜合菇菇嫩豆腐鍋(五辛素)\", \"黑糖花生豆腐花\", \"涼拌芝麻糊蓮藕\", \"馬鈴薯起司煎餅\"], \"預約方式\": \"電話：02-23310501\"}"


# # your_json_str = '```json\
# # {\
# #   "店家名稱": "宜大雞肉串",\
# #   "店家地址": "宜蘭縣宜蘭市民族路157號",\
# #   "評語": "雞肉串10元一串，味道好又便宜，酥脆的麵衣搭配鹹甜入味的雞肉，是宜蘭人推薦的美食。店家位於宜蘭市，營業時間為13:30-22:30。",\
# #   "推薦餐點": [\
# #     "雞肉串"\
# #   ],\
# #   \"預約方式\": \"0979-359-038\"\
# # }\
# # ```'


# # your_json_str = your_json_str.replace("```json", "").replace("```", "")
# # # Replace your_json_str with your actual JSON string
# # db_manager.insert_data_into_db(your_json_str)  
# db_manager.print_all_table_names()
# db_manager.close()

# description_text=describe_shops(results)
# print(description_text)

#public."U00000000000000000000000000000000"
























# USERID = ""

# # Connect to your PostgreSQL database
# conn = psycopg2.connect(
#     dbname="hoja", 
#     user="postgres", 
#     password="hoja", #io
#     host="127.0.0.1"
# )

# def insert_data_into_db(json_str):
#     global USERID
#     # 解析JSON字串
#     data = json.loads(json_str)

#     # 提取所需的資料
#     shop_name = data["店家名稱"]
#     address = data["店家地址"]
#     conclusion = data["評語"]
#     recomm_dish = ', '.join(data["推薦餐點"])  # 將列表轉換為逗號分隔的字串
#     contact = data["預約方式"]

#     # 連接到PostgreSQL資料庫
#     conn = psycopg2.connect(
#         dbname="your_dbname", 
#         user="your_username", 
#         password="your_password", 
#         host="your_host"
#     )

#     # 創建cursor
#     cur = conn.cursor()

#     # 檢查表是否存在並創建（若需要）
#     table_name = "your_table_name"
#     cur.execute(
#         sql.SQL("CREATE TABLE IF NOT EXISTS {} ("
#                 "shop_name TEXT, address TEXT, conclusion TEXT, "
#                 "recomm_dish TEXT, contact TEXT, reserve_0 TEXT, "
#                 "reserve_1 TEXT, reserve_2 TEXT, reserve_3 TEXT);").format(
#             sql.Identifier(table_name))
#     )

#     # 插入資料
#     cur.execute(
#         sql.SQL("INSERT INTO {} (shop_name, address, conclusion, recomm_dish, contact) VALUES (%s, %s, %s, %s, %s)").format(
#             sql.Identifier(table_name)), 
#         (shop_name, address, conclusion, recomm_dish, contact)
#     )

#     # 提交並關閉連接
#     conn.commit()
#     cur.close()
#     conn.close()


# def check_and_create_table(user_id):
#     global conn
#     print("check_and_create_table+++++")
#     USERID = user_id


#     # Create a cursor to execute commands
#     cur = conn.cursor()

#     # Check if the table exists
#     cur.execute(
#         "SELECT EXISTS ("
#         "SELECT FROM pg_tables WHERE schemaname = 'public' AND tablename = %s);", 
#         (user_id,)
#     )

#     exists = cur.fetchone()[0]

#     # If the table does not exist, create it
#     if not exists:
#         cur.execute(
#             sql.SQL("CREATE TABLE {} (id SERIAL PRIMARY KEY, message TEXT);").format(
#                 sql.Identifier(user_id)
#             )
#         )
#         print(f"Table {user_id} created.")
#     else:
#         print(f"Table {user_id} already exists.")

#     # Commit the transaction and close the connection
#     conn.commit()
#     cur.close()
#     conn.close()




#check_and_create_table("Eddy02")
