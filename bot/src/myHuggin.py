import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import psycopg2
from psycopg2 import sql

import agicto_provider
from env_loader import load_env, required_secret


class HugginManager:
    def __init__(self):
        load_env()
        self.api_key = os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACEHUB_API_TOKEN")
        self.backup_api_key = os.getenv("HF_TOKEN_BACKUP") or os.getenv("HUGGINGFACEHUB_API_TOKEN_BACKUP")
        self.base_url = os.getenv("HF_BASE_URL", "https://router.huggingface.co/v1")
        self.model = os.getenv("HF_MODEL", "Qwen/Qwen2.5-72B-Instruct")
        self.model = self._get_global_config("hf_model") or self.model
        self.openai_api_key = self._get_global_config("openai_api_key") or os.getenv("OPENAI_API_KEY", "")
        self.gemini_api_key = self._get_global_config("gemini_api_key") or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY", "")
        self.gemini_model = "gemini-2.5-flash"
        gemini_cli_enabled_raw = self._get_global_config("gemini_cli_enabled") or os.getenv("GEMINI_CLI_ENABLED", "1")
        self.gemini_cli_enabled = str(gemini_cli_enabled_raw).strip().lower() not in {"0", "false", "no", "off"}
        self.gemini_cli_model = str(self._get_global_config("gemini_cli_model") or os.getenv("GEMINI_CLI_MODEL", "gemini-3-flash-preview")).strip() or "gemini-3-flash-preview"
        self.gemini_cli_timeout = max(5, int(os.getenv("GEMINI_CLI_TIMEOUT_SECONDS", "90")))
        try:
            self.ai_request_timeout = max(3.0, min(15.0, float(os.getenv("AI_REQUEST_TIMEOUT_SECONDS", "7"))))
        except (TypeError, ValueError):
            self.ai_request_timeout = 7.0
        self.high_tier_guide = self._load_high_tier_guide()

        self.prompt_v5 = self._build_restaurant_summary_prompt("")

    def _build_restaurant_summary_prompt(self, input_text, limit=120):
        text = str(input_text or "")
        return (
            "你是一個從社群貼文中分析並擷取餐廳資訊的機器人。"
            "以下內容已經通過美食/餐廳相關性判定，請在閱讀完後回傳一個標準JSON格式。"
            "以下將敘述 JSON 中應該包含的項目(key)，以及要填入的值的描述："
            "{"
            "\"店家名稱\": (請從文章中找出這篇貼文介紹的餐廳名字),"
            "\"店家地址\": \"(請排除門牌之外的細節資訊，例如郵遞區號；若文章中沒有包含地址，請填入不知道)\","
            "\"評語\": \"(請只根據原始貼文內容整理。使用繁體中文，口語但收斂，像很會整理重點、真的懂吃的美食朋友。不要使用「汪」或過度角色扮演口癖。若文中有優惠活動、折扣、買一送一、限時方案等資訊，請優先講優惠活動。要明確描述口味、餐廳特色、具體品項中的至少兩項，並點出具體品項。不要寫成空泛稱讚，不要再提到地址。需控制在"
            + str(int(limit))
            + "字內，若超過請自行改寫精煉，不可用截斷，不可用「綜合評語：」「總結：」開頭。)\","
            "\"推薦餐點\": \"請分析文章，找出其中提到的餐點、飲料名稱，整理成一段30字內的敘述\","
            "\"預約方式\": \"回覆文章中有提到電話號碼(沒有就回應不知道)\","
            "\"Google評價\": \"若沒有資料，請填入不知道\""
            "}"
            "備註："
            "若有某些項目無法判斷，請填入\"不知道\"。"
            "地址一定要完整，包含縣市、街道、幾號，有缺就填入\"不知道\"。"
            "請只輸出JSON，不要輸出其他任何文字。"
            + ("\n社群貼文內容-->" + text if text else "")
        )

    def _build_food_relevance_prompt(self, text_to_check, platform_name="", include_places=False):
        platform = str(platform_name or "").strip() or "未知來源"
        text = str(text_to_check or "")
        places_rule = (
            "介紹具體可前往的飯店、民宿、景點、酒吧、旅遊行程地點，"
            "或旅遊時會特地造訪的特色商店（如角色專賣店、伴手禮店、市集、選物店），也算 food_related=true；"
            "貼文中的📍地標標籤（可能是日文、韓文等外文店名）就是具體地點的強烈證據。"
            if include_places
            else ""
        )
        return (
            "請判斷以下內容整體語意是否屬於美食/餐廳/飲料店/咖啡廳/小吃/食記/菜單/訂位相關內容。"
            "要看整體語意，不要只看零星詞彙。"
            "像餐廳介紹、探店心得、菜單資訊、店家地址電話、營業資訊、訂位資訊、餐點描述，都算 food_related=true。"
            + places_rule +
            "像裝修、水電、3C、監視器、拉網路線、房仲、清潔、搬家、法律、醫療、求職、課程、一般企業服務介紹，即使有評價或店家字樣，也算 food_related=false。"
            "只輸出 JSON 物件，格式為 "
            "{\"is_food_related\":true/false,\"reason\":\"20字內繁體中文理由\",\"confidence\":0到1之間的小數}。"
            "若無法判斷，請保守輸出 false，並在 reason 說明是非餐飲內容或資訊不足。"
            f"\n來源平台：{platform}\n內容：\n{text}"
        )

    @staticmethod
    def _candidate_extract_prompt(max_count, include_places=False):
        # Travel posts bundle a hotel, sights and bars; the restaurant-only wording drops them.
        subject = "地點（餐廳、咖啡廳、酒吧、飯店民宿、景點、特色商店）" if include_places else "餐廳"
        return (
            f"請從以下內容找出提到的{subject}清單。"
            "只輸出JSON物件，格式為 {\"restaurants\":[{\"name\":\"...\",\"address\":\"...\",\"comment\":\"...\",\"dishes\":\"...\"}]}。"
            "📍 地標標籤後面的文字是店家或地點的正式名稱（不是地址），請原封不動放進 name，"
            "保留日文、韓文等原文，不可翻譯，也不可改用「拉麵店」「專賣店」這類泛稱；"
            "address 只能填真正的地址，沒有就填空字串。"
            "如果只有一家就輸出一筆；若無法判斷輸出空陣列。"
            f"{subject}名稱不可重複，最多輸出" + str(max_count) + "家。"
        )

    def _normalize_food_content_result(self, payload):
        if not isinstance(payload, dict):
            return {"is_food_related": False, "reason": "模型未回傳有效結果", "confidence": 0.0}
        is_food_related = bool(payload.get("is_food_related", False))
        reason = str(payload.get("reason", "")).strip() or ("判定為美食相關" if is_food_related else "判定為非美食內容")
        try:
            confidence = float(payload.get("confidence", 0) or 0)
        except Exception:
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))
        return {
            "is_food_related": is_food_related,
            "reason": reason,
            "confidence": confidence,
        }

    def _build_tanchigou_review_rewrite_prompt(self, ig_comment, good_review, bad_review, limit=120):
        return (
            "請把以下資訊改寫成一句貪吃狗風格的餐廳短評。"
            "使用繁體中文，口語但收斂，像很會整理重點、真的懂吃的美食朋友。"
            "不要使用「汪」或可愛口癖，不要寫成英文或中英混雜。"
            "若有優惠活動請優先提到。"
            "要明確講出優惠、特色、口味、具體品項中的至少兩項。"
            "不要寫成空泛稱讚，不要重複地址，不要提到 Google 星等或評分數字。"
            f"限制：最多{limit}字；不可條列；不可使用『綜合評語：』『總結：』開頭。"
            f"\nIG重點：{ig_comment}\nGoogle好評：{good_review}\nGoogle差評：{bad_review}\n只輸出一句評論文字，不要其他說明。"
        )

    def _load_high_tier_guide(self):
        try:
            guide_path = Path(__file__).with_name("tanchigou_high_tier_guide.md")
            return guide_path.read_text(encoding="utf-8").strip()
        except Exception as err:
            print(f"load high tier guide failed: {err}")
            return ""

    def _db_conn(self):
        return psycopg2.connect(
            dbname=os.getenv("POSTGRES_DB", "hoja"),
            user=os.getenv("POSTGRES_USER", "postgres"),
            password=required_secret("POSTGRES_PASSWORD"),
            host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
            port=int(os.getenv("POSTGRES_PORT", "5432")),
        )

    def _ensure_usage_table(self):
        conn = self._db_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS hoja_api_usage (
                        id BIGSERIAL PRIMARY KEY,
                        provider TEXT,
                        model TEXT,
                        endpoint TEXT,
                        prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        completion_tokens INTEGER NOT NULL DEFAULT 0,
                        total_tokens INTEGER NOT NULL DEFAULT 0,
                        line_user_id TEXT,
                        meta_json TEXT,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS hoja_global_config (
                        config_key TEXT PRIMARY KEY,
                        config_value TEXT,
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
            conn.commit()
        finally:
            conn.close()

    def _get_global_config(self, key):
        try:
            self._ensure_usage_table()
            conn = self._db_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT config_value FROM hoja_global_config WHERE config_key = %s", (str(key),))
                    row = cur.fetchone()
                    return str(row[0]).strip() if row and row[0] is not None else ""
            finally:
                conn.close()
        except Exception as err:
            print(f"get global config failed: {err}")
            return ""

    def _get_high_tier_min_level(self) -> int:
        try:
            return max(0, int((self._get_global_config("advanced_hoja_min_level") or "0").strip() or "0"))
        except Exception:
            return 0

    def _get_hoja_level(self, line_user_id: str) -> int:
        user_id = str(line_user_id or "").strip()
        if not re.fullmatch(r"U[a-fA-F0-9]{32}", user_id):
            return 0
        conn = None
        try:
            conn = self._db_conn()
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT source_table_name
                    FROM hoja_notebooks
                    WHERE notebook_type = 'personal' AND owner_user_id = %s
                    """,
                    (user_id,),
                )
                notebook_rows = cur.fetchall() or []

            food = 0
            with conn.cursor() as cur:
                for row in notebook_rows:
                    table_name = str((row or [None])[0] or "").strip()
                    if not table_name:
                        continue
                    try:
                        cur.execute(
                            sql.SQL("SELECT COUNT(*) FROM {} WHERE COALESCE(NULLIF(BTRIM(post_url), ''), NULL) IS NOT NULL").format(
                                sql.Identifier(table_name)
                            )
                        )
                        food += int(cur.fetchone()[0] or 0)
                    except Exception:
                        continue
            return max(1, min(5, 1 + (food // 10)))
        except Exception as err:
            print(f"get hoja level failed: {err}")
            return 0
        finally:
            if conn is not None:
                conn.close()

    def is_high_tier_enabled(self, line_user_id: str) -> bool:
        min_level = self._get_high_tier_min_level()
        if min_level <= 0:
            return True
        return self._get_hoja_level(line_user_id) >= min_level

    def get_hoja_level(self, line_user_id: str) -> int:
        return self._get_hoja_level(line_user_id)

    def _log_usage(self, endpoint, usage_obj, line_user_id="", meta=None, provider=None, model=None):
        try:
            self._ensure_usage_table()
            prompt_tokens = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
            completion_tokens = int(getattr(usage_obj, "completion_tokens", 0) or 0)
            total_tokens = int(getattr(usage_obj, "total_tokens", prompt_tokens + completion_tokens) or 0)
            conn = self._db_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO hoja_api_usage (
                            provider, model, endpoint,
                            prompt_tokens, completion_tokens, total_tokens,
                            line_user_id, meta_json
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                        """,
                        (
                            str(provider or "huggingface"),
                            str(model if model is not None else self.model),
                            str(endpoint or "chat"),
                            prompt_tokens,
                            completion_tokens,
                            total_tokens,
                            str(line_user_id or ""),
                            json.dumps(meta or {}, ensure_ascii=False),
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        except Exception as err:
            print(f"log usage failed: {err}")

    def __filter_str(self, desstr, restr=""):
        # Preserve source languages, combining marks, punctuation and whitespace.
        # Keep the legacy signature for callers; no language whitelist applies.
        return desstr

    def _strip_rating_mentions(self, text):
        value = str(text or "").strip()
        if not value:
            return ""
        cleaned = value
        patterns = [
            r"Google\s*(平均)?\s*\d+(?:\.\d+)?\s*星",
            r"Google\s*星等[：: ]*\d+(?:\.\d+)?",
            r"Google\s*\d+(?:\.\d+)?\s*星",
            r"\d+(?:\.\d+)?\s*顆?星",
        ]
        for pattern in patterns:
            cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"[；;，,、]\s*[；;，,、]+", "；", cleaned)
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        cleaned = re.sub(r"^[；;，,、\s]+", "", cleaned)
        cleaned = re.sub(r"[；;，,、\s]+$", "", cleaned)
        return cleaned.strip()

    def __extract_json_block(self, text):
        if not text:
            return ""
        s = text.strip().replace("```json", "").replace("```JSON", "").replace("```", "")
        start = s.find("{")
        end = s.rfind("}")
        if start != -1 and end != -1 and end > start:
            return s[start : end + 1]
        return s

    def __summarize_restaurant_info(self, data):
        name = data.get("店家名稱", "不知道")
        address = data.get("店家地址", "不知道")
        review = data.get("評語", "不知道")
        recommended_dishes = data.get("推薦餐點", "不知道")
        reservation_method = data.get("預約方式", "不知道")

        summary = f"1.店家名稱: {name}\n"
        summary += f"2.店家地址: {address}\n"
        summary += f"3.評語: {review}\n"
        summary += "4.推薦餐點:\n"
        summary += f"- {recommended_dishes}\n"
        summary += f"5.預約方式:{reservation_method}\n"
        return summary

    def _build_client_and_model(self, requested_model=None):
        return self._build_client_and_model_with_key(requested_model=requested_model, api_key=self.api_key)

    def _agicto_chat_json(
        self,
        endpoint,
        messages,
        temperature=None,
        max_tokens=None,
        line_user_id="",
        meta=None,
        timeout=None,
    ):
        """AGICTO-first JSON call.

        Returns the parsed dict on success, or None so the caller continues
        down its pre-existing provider chain (Gemini CLI / HF / OpenAI / Gemini).
        """
        completion = agicto_provider.try_chat_completion(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            json_response=True,
            endpoint=endpoint,
            timeout=timeout,
        )
        if completion is None:
            return None

        content = agicto_provider.extract_content(completion)
        if not content:
            agicto_provider.log_failure(endpoint, reason="empty_content")
            return None
        try:
            payload = json.loads(self.__extract_json_block(content))
        except Exception as err:
            agicto_provider.log_failure(endpoint, exc=err, reason="invalid_json")
            return None
        if not isinstance(payload, dict):
            agicto_provider.log_failure(endpoint, reason="invalid_payload")
            return None

        self._log_usage(
            endpoint,
            getattr(completion, "usage", None),
            line_user_id,
            meta,
            provider=agicto_provider.PROVIDER_NAME,
            model=agicto_provider.chat_model(),
        )
        return payload

    def _normalize_restaurant_rows(self, payload, max_count):
        rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
        out = []
        seen = set()
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name", "")).strip()
            if not name or name in seen:
                continue
            seen.add(name)
            out.append(
                {
                    "name": name,
                    "address": str(row.get("address", "不知道")).strip() or "不知道",
                    "comment": str(row.get("comment", "文章整理")).strip() or "文章整理",
                    "dishes": str(row.get("dishes", "不知道")).strip() or "不知道",
                }
            )
            if len(out) >= max_count:
                break
        return out

    def _normalize_food_dialogue_payload(self, payload, max_count):
        data = payload if isinstance(payload, dict) else {}
        keywords = data.get("search_keywords") or []
        if not isinstance(keywords, list):
            keywords = []
        return {
            "intent": str(data.get("intent", "unknown") or "unknown").strip() or "unknown",
            "is_food_related": bool(data.get("is_food_related")),
            "name_like": bool(data.get("name_like")),
            "restaurants": self._normalize_restaurant_rows(data, max_count),
            "search_keywords": [str(x).strip() for x in keywords if str(x).strip()][:5],
            "reply": str(data.get("reply", "")).strip(),
        }

    def _parse_google_arbitration(self, content, allowed_ids):
        try:
            decision = json.loads(self.__extract_json_block(str(content or "")))
        except Exception:
            return {"decision": "invalid", "reason": "invalid_json"}
        if not isinstance(decision, dict):
            return {"decision": "invalid", "reason": "invalid_payload"}

        kind = str(decision.get("decision") or "").strip().lower()
        candidate_id = str(decision.get("candidate_id") or "").strip()
        if kind not in {"candidate", "none"}:
            return {"decision": "invalid", "reason": "invalid_decision"}
        if kind == "candidate" and candidate_id not in allowed_ids:
            return {"decision": "invalid", "reason": "unknown_candidate_id"}
        try:
            confidence = float(decision.get("confidence"))
        except (TypeError, ValueError):
            return {"decision": "invalid", "reason": "invalid_confidence"}
        if not 0.0 <= confidence <= 1.0:
            return {"decision": "invalid", "reason": "invalid_confidence"}
        raw_codes = decision.get("reason_codes")
        if not isinstance(raw_codes, list) or len(raw_codes) > 8:
            return {"decision": "invalid", "reason": "invalid_reason_codes"}
        return {
            "decision": kind,
            "candidate_id": candidate_id if kind == "candidate" else None,
            "confidence": confidence,
            "reason_codes": [str(value)[:64] for value in raw_codes],
            "reason": str(decision.get("reason") or "")[:500],
        }

    def arbitrate_google_candidates(self, payload, line_user_id="", timeout_seconds=10):
        payload = payload if isinstance(payload, dict) else {}
        instagram = payload.get("instagram") if isinstance(payload.get("instagram"), dict) else {}
        candidates = []
        for row in list(payload.get("candidates") or [])[:5]:
            if not isinstance(row, dict):
                continue
            candidates.append(
                {
                    "candidate_id": str(row.get("candidate_id") or "")[:20],
                    "name": str(row.get("name") or "")[:200],
                    "formatted_address": str(row.get("formatted_address") or "")[:300],
                    "types": [str(value)[:80] for value in list(row.get("types") or [])[:10]],
                    "primary_type": str(row.get("primary_type") or "")[:80],
                    "rating": row.get("rating"),
                    "rating_count": row.get("rating_count"),
                    "score": row.get("score"),
                    "score_components": row.get("score_components") or {},
                    "name_evidence": row.get("name_evidence") or {},
                }
            )
        allowed_ids = {row["candidate_id"] for row in candidates if row["candidate_id"]}
        bounded = {
            "instagram": {
                "url": str(instagram.get("url") or "")[:500],
                "author": str(instagram.get("author") or "")[:100],
                "caption": str(instagram.get("caption") or "")[:4000],
                "shop_name": str(instagram.get("shop_name") or "")[:200],
                "address": str(instagram.get("address") or "")[:300],
                "dishes": str(instagram.get("dishes") or "")[:500],
            },
            "candidates": candidates,
        }
        system_prompt = (
            "你負責判斷貼文最可能對應哪一個 Google 地點，包含餐廳、商店、住宿與景點。"
            "店家可能改名、增加分店名或英文名，也可能附設於飯店、車站、政府機關等場所；"
            "請綜合店名、地址、門牌、距離、類型與評分，不要因名稱不完全相同就排除。"
            "只能選輸入中提供的 candidate_id，或在確定每一家都不是時回傳 none。"
            "只輸出 JSON："
            '{"decision":"candidate|none","candidate_id":"C1或null",'
            '"confidence":0到1,"reason_codes":["短代碼"],"reason":"500字內繁體中文"}'
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(bounded, ensure_ascii=False)},
        ]
        try:
            timeout = max(3.0, min(float(timeout_seconds), 12.0))
        except (TypeError, ValueError):
            timeout = 10.0

        agicto_completion = agicto_provider.try_chat_completion(
            messages=messages,
            temperature=0,
            max_tokens=350,
            json_response=True,
            endpoint="google_match_arbitration",
            timeout=timeout,
        )
        if agicto_completion is not None:
            agicto_result = self._parse_google_arbitration(
                agicto_provider.extract_content(agicto_completion),
                allowed_ids,
            )
            # A valid "none" is a business answer, not a provider failure.
            if agicto_result.get("decision") in {"candidate", "none"}:
                self._log_usage(
                    "google_match_arbitration",
                    getattr(agicto_completion, "usage", None),
                    line_user_id=line_user_id,
                    meta={"candidate_count": len(candidates), "decision": agicto_result.get("decision")},
                    provider=agicto_provider.PROVIDER_NAME,
                    model=agicto_provider.chat_model(),
                )
                return agicto_result
            agicto_provider.log_failure(
                "google_match_arbitration",
                reason=str(agicto_result.get("reason") or "invalid_decision"),
            )

        requested_model = str(os.getenv("GOOGLE_MATCH_LLM_MODEL") or self.model or "").strip()
        key_source = str(os.getenv("GOOGLE_MATCH_LLM_API_KEY_SOURCE", "primary")).strip().lower()
        backup_key = str(getattr(self, "backup_api_key", "") or "").strip()
        if key_source == "backup" and backup_key:
            client, model_name = self._build_client_and_model_with_key(
                requested_model=requested_model,
                api_key=backup_key,
            )
        else:
            client, model_name = self._build_client_and_model(requested_model=requested_model)
        completion = client.with_options(timeout=timeout).chat.completions.create(
            model=model_name,
            messages=messages,
            response_format={"type": "json_object"},
            temperature=0,
            max_tokens=350,
        )
        content = str(completion.choices[0].message.content or "").strip()
        result = self._parse_google_arbitration(content, allowed_ids)
        if result.get("decision") == "invalid":
            return result
        self._log_usage(
            "google_match_arbitration",
            getattr(completion, "usage", None),
            line_user_id=line_user_id,
            meta={"candidate_count": len(candidates), "decision": result.get("decision")},
        )
        return result

    def _new_openai_client(self, base_url, api_key):
        from openai import OpenAI

        return OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=float(getattr(self, "ai_request_timeout", 7.0)),
            max_retries=0,
        )

    def _build_client_and_model_with_key(self, requested_model=None, api_key=None):
        model_name = str(requested_model or self.model or "").strip()
        if model_name == "codex":
            if not self.openai_api_key:
                raise RuntimeError("openai_api_key missing for codex model")
            client = self._new_openai_client(os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), self.openai_api_key)
            return client, "gpt-5.3-codex"
        if model_name.startswith("openai:"):
            if not self.openai_api_key:
                raise RuntimeError("openai_api_key missing for openai model")
            client = self._new_openai_client(os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), self.openai_api_key)
            return client, model_name.split(":", 1)[1].strip()
        return self._new_openai_client(self.base_url, api_key or self.api_key), model_name

    def _is_hf_402_error(self, err):
        msg = str(err or "")
        lowered = msg.lower()
        return "error code: 402" in lowered or "payment required" in lowered or "depleted your monthly included credits" in lowered

    def _gemini_generate_text(self, prompt: str) -> str:
        if not self.gemini_api_key:
            raise RuntimeError("gemini_api_key missing")
        import google.generativeai as genai

        genai.configure(api_key=self.gemini_api_key)
        model = genai.GenerativeModel(self.gemini_model)
        response = model.generate_content(
            prompt,
            request_options={"timeout": float(getattr(self, "ai_request_timeout", 7.0))},
        )
        text = getattr(response, "text", None)
        if text:
            return str(text).strip()
        for candidate in getattr(response, "candidates", []) or []:
            content = getattr(candidate, "content", None)
            parts = getattr(content, "parts", None) or []
            for part in parts:
                part_text = getattr(part, "text", "")
                if part_text:
                    return str(part_text).strip()
        return ""

    def _gemini_generate_json(self, prompt: str) -> dict:
        text = self._gemini_generate_text(prompt)
        payload = json.loads(self.__extract_json_block(text))
        return payload if isinstance(payload, dict) else {}

    def _gemini_cli_is_available(self) -> bool:
        if not bool(getattr(self, "gemini_cli_enabled", True)):
            return False
        return bool(shutil.which("gemini"))

    def _log_cli_usage(self, endpoint: str, line_user_id: str = "", meta=None):
        try:
            self._ensure_usage_table()
            conn = self._db_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO hoja_api_usage (
                            provider, model, endpoint,
                            prompt_tokens, completion_tokens, total_tokens,
                            line_user_id, meta_json
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                        """,
                        (
                            "gemini_cli",
                            str(getattr(self, "gemini_cli_model", "") or ""),
                            str(endpoint or "chat"),
                            0,
                            0,
                            0,
                            str(line_user_id or ""),
                            json.dumps(meta or {}, ensure_ascii=False),
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        except Exception as err:
            print(f"log cli usage failed: {err}")

    def _extract_gemini_cli_text(self, payload: dict) -> str:
        if not isinstance(payload, dict):
            return ""
        response = payload.get("response")
        if isinstance(response, str):
            return response.strip()
        if isinstance(response, dict):
            text = response.get("text")
            if isinstance(text, str):
                return text.strip()
        return ""

    def _gemini_cli_generate_text(self, prompt: str, line_user_id: str = "", endpoint: str = "gemini_cli") -> str:
        if not self._gemini_cli_is_available():
            raise RuntimeError("gemini cli unavailable")

        completed = subprocess.run(
            [
                "gemini",
                "-m",
                str(getattr(self, "gemini_cli_model", "gemini-3-flash-preview")),
                "-p",
                str(prompt),
                "--output-format",
                "json",
            ],
            capture_output=True,
            text=True,
            env={**os.environ, "TERM": os.environ.get("TERM", "xterm-256color") or "xterm-256color"},
            timeout=int(getattr(self, "gemini_cli_timeout", 90)),
            check=False,
        )
        if completed.returncode != 0:
            stderr = str(completed.stderr or "").strip()
            stdout = str(completed.stdout or "").strip()
            raise RuntimeError(f"gemini cli failed: {stderr or stdout or completed.returncode}")

        raw = str(completed.stdout or "").strip()
        if not raw:
            raise RuntimeError("gemini cli returned empty output")

        payload = json.loads(raw)
        text = self._extract_gemini_cli_text(payload)
        if not text:
            raise RuntimeError("gemini cli response missing text")

        self._log_cli_usage(
            endpoint,
            line_user_id=line_user_id,
            meta={
                "model": str(getattr(self, "gemini_cli_model", "gemini-3-flash-preview")),
                "session_id": str(payload.get("session_id") or "").strip(),
            },
        )
        return text

    def _gemini_cli_generate_json(self, prompt: str, line_user_id: str = "", endpoint: str = "gemini_cli") -> dict:
        text = self._gemini_cli_generate_text(prompt, line_user_id=line_user_id, endpoint=endpoint)
        payload = json.loads(self.__extract_json_block(text))
        return payload if isinstance(payload, dict) else {}

    def _create_completion_with_model_fallback(self, client, **kwargs):
        preferred = str(kwargs.get("model") or self.model or "").strip()
        env_default = str(os.getenv("HF_MODEL", "Qwen/Qwen2.5-72B-Instruct")).strip()
        fallback_chain = [
            preferred,
            env_default,
            "Qwen/Qwen2.5-72B-Instruct",
            "Qwen/Qwen3-4B-Instruct-2507",
            "Qwen/Qwen2.5-Coder-7B-Instruct",
        ]

        tried = set()
        last_err = None
        for model in fallback_chain:
            m = str(model or "").strip()
            if not m or m in tried:
                continue
            tried.add(m)
            try:
                kwargs["model"] = m
                result = client.chat.completions.create(**kwargs)
                if m != preferred:
                    print(f"HF model fallback: {preferred} -> {m}")
                self.model = m
                return result
            except Exception as err:
                last_err = err
                msg = str(err)
                if "model_not_supported" in msg or "is not supported by any provider" in msg:
                    continue
                raise

        if last_err:
            raise last_err
        raise RuntimeError("HF completion failed without specific error")

    def classify_food_content(self, text_to_check, platform_name="", line_user_id="", include_places=False):
        requested_model = str(self.model or "").strip()
        needs_openai = requested_model == "codex" or requested_model.startswith("openai:")
        prompt = self._build_food_relevance_prompt(
            self.__filter_str(str(text_to_check)),
            platform_name=platform_name,
            include_places=include_places,
        )

        agicto_payload = self._agicto_chat_json(
            "food_relevance",
            [
                {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=220,
            line_user_id=line_user_id,
            meta={"platform_name": platform_name},
        )
        if agicto_payload is not None:
            return self._normalize_food_content_result(agicto_payload)

        if needs_openai and not self.openai_api_key:
            return {"is_food_related": False, "reason": "OpenAI API key 未設定", "confidence": 0.0}
        if (not needs_openai) and (not (self.api_key or self.backup_api_key)):
            return {"is_food_related": False, "reason": "HF_TOKEN 未設定", "confidence": 0.0}

        try:
            if self._gemini_cli_is_available():
                try:
                    payload = self._gemini_cli_generate_json(
                        "你是嚴格遵守JSON輸出的助手。\n" + prompt,
                        line_user_id=line_user_id,
                        endpoint="food_relevance_gemini_cli_primary",
                    )
                    return self._normalize_food_content_result(payload)
                except Exception as cli_err:
                    print(f"Gemini CLI primary food relevance failed: {cli_err}")

            client, model_name = self._build_client_and_model(self.model)
            completion = self._create_completion_with_model_fallback(
                client,
                model=model_name,
                messages=[
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=220,
                response_format={"type": "json_object"},
            )
            self._log_usage("food_relevance", getattr(completion, "usage", None), line_user_id, {"platform_name": platform_name})
            content = (completion.choices[0].message.content or "").strip()
            return self._normalize_food_content_result(json.loads(self.__extract_json_block(content)))
        except Exception as err:
            print(f"food relevance classify failed: {err}")
            return {
                "is_food_related": True,
                "reason": "分類服務暫時不可用，繼續解析",
                "confidence": 0.0,
                "classification_error": True,
            }

    def generate_restaurant_labels(self, restaurant_data, line_user_id=""):
        data = restaurant_data if isinstance(restaurant_data, dict) else {}
        prompt_data = {
            "貼文總結": str(data.get("評語") or data.get("conclusion") or "").strip(),
            "推薦餐點": str(data.get("推薦餐點") or "").strip(),
            "Google星等": data.get("Google星等") or data.get("google_rating") or "",
            "Google評論數": data.get("google_rating_count") or data.get("rating_count") or "",
            "Google Gemini總結": str(data.get("google_gemini_summary") or data.get("Google評價") or "").strip(),
            "優惠": str(data.get("promo_summary") or data.get("優惠活動") or "").strip(),
            "營業資訊": str(data.get("營業時間") or data.get("opening_hours_text") or "").strip(),
        }
        prompt = (
            "請根據餐廳資料挑選最有辨識力的繁體中文標籤，只輸出JSON物件："
            '{"labels":["emoji 標籤"]}。'
            "最多5個，可以少於5個，不要為了湊滿而猜測、重複或改寫同義標籤。"
            "每個標籤應簡短並以一個相關emoji開頭。"
            "優先級如下："
            "S級：食物／味道（😋 好吃、🌶️ 重口味、🥩 肉控、👑 招牌必吃）、"
            "價格／CP值（💰 平價、💸 偏貴、✨ CP值高、👛 $200內）、"
            "社會證明（⭐ 高評分、🔥 人氣店、👥 常排隊）；"
            "A級：場合（👥 聚餐、💑 約會、👨‍👩‍👧 親子、👤 一人友善）、"
            "便利性（🚇 捷運近、🅿️ 好停車、⚡ 出餐快）；"
            "B級：服務（🙋 服務好、⚠️ 服務不穩）、"
            "環境（🤫 安靜、🏮 有氣氛、✨ 乾淨、📸 好拍）、"
            "優惠（🔥 買一送一、🎁 優惠）。"
            "只有資料明確支持時才能選；也可以新增一個清單外但有直接證據的短標籤。"
            "若沒有可靠資訊，輸出空陣列。\n餐廳資料："
            + json.dumps(prompt_data, ensure_ascii=False)
        )

        agicto_payload = self._agicto_chat_json(
            "restaurant_labels",
            [
                {"role": "system", "content": "你是嚴格遵守JSON輸出的餐廳標籤分析助手。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=260,
            line_user_id=line_user_id,
            meta={"input_len": len(prompt)},
        )
        if agicto_payload is not None:
            return self._normalize_label_payload(agicto_payload)

        requested_model = str(getattr(self, "model", "") or "").strip()
        needs_openai = requested_model == "codex" or requested_model.startswith("openai:")
        has_primary_key = bool(getattr(self, "openai_api_key", "")) if needs_openai else bool(
            getattr(self, "api_key", "") or getattr(self, "backup_api_key", "")
        )
        try:
            if not has_primary_key:
                raise RuntimeError("primary label provider key missing")
            client, model_name = self._build_client_and_model(requested_model)
            completion = self._create_completion_with_model_fallback(
                client,
                model=model_name,
                messages=[
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的餐廳標籤分析助手。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=260,
                response_format={"type": "json_object"},
            )
            self._log_usage(
                "restaurant_labels",
                getattr(completion, "usage", None),
                line_user_id,
                {"input_len": len(prompt)},
            )
            content = (completion.choices[0].message.content or "").strip()
            payload = json.loads(self.__extract_json_block(content))
        except Exception as err:
            print(f"restaurant label generation failed: {err}")
            if not getattr(self, "gemini_api_key", ""):
                return []
            try:
                payload = self._gemini_generate_json(
                    "你是嚴格遵守JSON輸出的餐廳標籤分析助手。\n" + prompt
                )
                self._log_usage(
                    "restaurant_labels_gemini_fallback",
                    None,
                    line_user_id,
                    {"input_len": len(prompt), "model": getattr(self, "gemini_model", "")},
                )
            except Exception as fallback_err:
                print(f"restaurant label Gemini fallback failed: {fallback_err}")
                return []

        return self._normalize_label_payload(payload)

    def _normalize_label_payload(self, payload):
        labels = payload.get("labels", []) if isinstance(payload, dict) else []
        if isinstance(labels, str):
            labels = re.split(r"[|｜、,，\n]+", labels)
        return [str(label).strip() for label in labels if str(label).strip()] if isinstance(labels, list) else []

    def getHugginReply(self, text_to_check, line_user_id="", platform_name="", skip_relevance_gate=False):
        fallback_msg = "不好意思，本狗勾目前有點忙，請稍後再試一次。"

        requested_model = str(self.model or "").strip()
        needs_openai = requested_model == "codex" or requested_model.startswith("openai:")

        try:
            text_to_check = self.__filter_str(str(text_to_check))
            if not skip_relevance_gate:
                relevance = self.classify_food_content(
                    text_to_check,
                    platform_name=platform_name,
                    line_user_id=line_user_id,
                )
                if not relevance.get("is_food_related", False):
                    return "這篇貼文跟美食無關!!!本狗勾要強烈譴責這樣的糟糕行為!!!", {}

            agicto_payload = self._agicto_chat_json(
                "summary",
                [
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                    {"role": "user", "content": self._build_restaurant_summary_prompt(text_to_check)},
                ],
                temperature=0.2,
                max_tokens=700,
                line_user_id=line_user_id,
                meta={"input_len": len(text_to_check)},
            )
            if agicto_payload is not None:
                if "這篇貼文跟美食無關" in json.dumps(agicto_payload, ensure_ascii=False):
                    return "這篇貼文跟美食無關!!!本狗勾要強烈譴責這樣的糟糕行為!!!", {}
                return self.__summarize_restaurant_info(agicto_payload), agicto_payload

            if needs_openai and not self.openai_api_key:
                return "OpenAI API key 未設定，請先在 admin 配置 openai_api_key。", {}
            if (not needs_openai) and (not (self.api_key or self.backup_api_key)):
                return "HF_TOKEN 未設定，請先設定 Hugging Face token。", {}

            if self._gemini_cli_is_available():
                try:
                    payload = self._gemini_cli_generate_json(
                        "你是嚴格遵守JSON輸出的助手。\n"
                        + self._build_restaurant_summary_prompt(text_to_check),
                        line_user_id=line_user_id,
                        endpoint="summary_gemini_cli_primary",
                    )
                    if payload:
                        if "這篇貼文跟美食無關" in json.dumps(payload, ensure_ascii=False):
                            return "這篇貼文跟美食無關!!!本狗勾要強烈譴責這樣的糟糕行為!!!", {}
                        return self.__summarize_restaurant_info(payload), payload
                except Exception as cli_err:
                    print(f"Gemini CLI primary summary failed: {cli_err}")
            client, model_name = self._build_client_and_model(self.model)

            completion = self._create_completion_with_model_fallback(
                client,
                model=model_name,
                messages=[
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                    {"role": "user", "content": self._build_restaurant_summary_prompt(text_to_check)},
                ],
                temperature=0.2,
                max_tokens=700,
                response_format={"type": "json_object"},
            )
            self._log_usage("summary", getattr(completion, "usage", None), line_user_id, {"input_len": len(text_to_check)})

            content = (completion.choices[0].message.content or "").strip()
            if not content:
                return fallback_msg, {}

            if "這篇貼文跟美食無關" in content:
                return "這篇貼文跟美食無關!!!本狗勾要強烈譴責這樣的糟糕行為!!!", {}

            json_payload = self.__extract_json_block(content)
            data = json.loads(json_payload)
            return self.__summarize_restaurant_info(data), data
        except json.JSONDecodeError:
            return "不好意思，本狗勾看不懂LLM說的話...", {}
        except Exception as err:
            print(f"HF Error: {err}")
            if (not needs_openai) and self.backup_api_key and self.backup_api_key != self.api_key and self._is_hf_402_error(err):
                try:
                    client, model_name = self._build_client_and_model_with_key(self.model, self.backup_api_key)
                    completion = self._create_completion_with_model_fallback(
                        client,
                        model=model_name,
                        messages=[
                            {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                            {"role": "user", "content": self._build_restaurant_summary_prompt(text_to_check)},
                        ],
                        temperature=0.2,
                        max_tokens=700,
                        response_format={"type": "json_object"},
                    )
                    self._log_usage("summary_hf_backup", getattr(completion, "usage", None), line_user_id, {"input_len": len(text_to_check)})
                    content = (completion.choices[0].message.content or "").strip()
                    if not content:
                        return fallback_msg, {}
                    if "這篇貼文跟美食無關" in content:
                        return "這篇貼文跟美食無關!!!本狗勾要強烈譴責這樣的糟糕行為!!!", {}
                    data = json.loads(self.__extract_json_block(content))
                    print("HF 402 detected, switched to backup token")
                    return self.__summarize_restaurant_info(data), data
                except Exception as err2:
                    print(f"HF backup token retry failed: {err2}")
            if self.gemini_api_key and self._is_hf_402_error(err):
                try:
                    payload = self._gemini_generate_json(
                        "你是嚴格遵守JSON輸出的助手。\n"
                        + self._build_restaurant_summary_prompt(text_to_check)
                    )
                    if not payload:
                        return fallback_msg, {}
                    self._log_usage("summary_gemini_fallback", None, line_user_id, {"input_len": len(text_to_check), "model": self.gemini_model})
                    if "這篇貼文跟美食無關" in json.dumps(payload, ensure_ascii=False):
                        return "這篇貼文跟美食無關!!!本狗勾要強烈譴責這樣的糟糕行為!!!", {}
                    return self.__summarize_restaurant_info(payload), payload
                except Exception as err2:
                    print(f"HF->Gemini fallback failed: {err2}")
            if self.openai_api_key and self._is_hf_402_error(err):
                try:
                    client = self._new_openai_client(os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), self.openai_api_key)
                    completion = client.chat.completions.create(
                        model="gpt-5.3-codex",
                        messages=[
                            {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                            {"role": "user", "content": self._build_restaurant_summary_prompt(text_to_check)},
                        ],
                        temperature=0.2,
                        max_tokens=700,
                        response_format={"type": "json_object"},
                    )
                    self._log_usage("summary_codex_fallback", getattr(completion, "usage", None), line_user_id, {"input_len": len(text_to_check)})
                    content = (completion.choices[0].message.content or "").strip()
                    data = json.loads(self.__extract_json_block(content))
                    return self.__summarize_restaurant_info(data), data
                except Exception as err2:
                    print(f"HF->Codex fallback failed: {err2}")
            return fallback_msg, {}

    def rewrite_critic_review(self, ig_comment, rating, good_review, bad_review, limit=120):
        requested_model = str(self.model or "").strip()
        needs_openai = requested_model == "codex" or requested_model.startswith("openai:")
        if needs_openai and not self.openai_api_key:
            return ""

    def analyze_food_dialogue(self, text_to_check, max_count=8, line_user_id=""):
        requested_model = str(self.model or "").strip()
        needs_openai = requested_model == "codex" or requested_model.startswith("openai:")
        empty_result = {"intent": "unknown", "is_food_related": False, "name_like": False, "restaurants": [], "reply": "", "search_keywords": []}
        try:
            text_to_check = self.__filter_str(str(text_to_check))
            guide = self.high_tier_guide or ""
            prompt = (
                "請把下面這段使用者訊息視為一段與貪吃狗的對話。"
                "你要同時做四件事："
                "1. 判斷這段話的意圖；"
                "2. 判斷這段話是否和餐廳/美食/店名/食記有關；"
                "3. 如果有關，抽出可能提到的餐廳；"
                "4. 產生一段給使用者的回應。"
                "請只輸出JSON物件，格式為："
                "{\"intent\":\"restaurant_intro|recommendation|usage|bug_report|chat|unknown\","
                "\"is_food_related\":true/false,"
                "\"name_like\":true/false,"
                "\"restaurants\":[{\"name\":\"...\",\"address\":\"...\",\"comment\":\"...\",\"dishes\":\"...\"}],"
                "\"search_keywords\":[\"...\"],"
                "\"reply\":\"...\"}。"
                f"restaurants 最多 {int(max_count)} 家；若無法判斷則輸出空陣列。"
                "intent 必須從這幾個值中擇一輸出：restaurant_intro、recommendation、usage、bug_report、chat、unknown。"
                "如果 intent 是 recommendation，search_keywords 請整理出 1 到 5 個適合拿去目前食記搜尋的關鍵字，例如地區、餐種、需求；若不是 recommendation 可輸出空陣列。"
                "reply 必須是貪吃狗可愛口吻，並引導使用者更正確地使用貪吃狗。"
                "若內容像店名，name_like 請設為 true。"
                "只要是問吃什麼、找推薦、某地區有什麼好吃的，都屬於 recommendation。"
                "只要是介紹餐廳、貼餐廳資訊、提到餐廳名字，都偏向 restaurant_intro。"
                "\n\n以下是貪吃狗口吻與使用指南：\n"
                + guide
                + "\n\n使用者訊息：\n"
                + text_to_check
            )
            agicto_payload = self._agicto_chat_json(
                "food_dialogue",
                [
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
                max_tokens=1000,
                line_user_id=line_user_id,
                meta={"max_count": max_count},
            )
            if agicto_payload is not None:
                return self._normalize_food_dialogue_payload(agicto_payload, max_count)

            if needs_openai and not self.openai_api_key:
                return dict(empty_result)
            if (not needs_openai) and (not (self.api_key or self.backup_api_key)):
                return dict(empty_result)

            if self._gemini_cli_is_available():
                try:
                    payload = self._gemini_cli_generate_json(
                        prompt,
                        line_user_id=line_user_id,
                        endpoint="food_dialogue_gemini_cli_primary",
                    )
                    if not isinstance(payload, dict):
                        payload = {}
                    rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
                    out = []
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name", "")).strip()
                        if not name or name in seen:
                            continue
                        seen.add(name)
                        out.append(
                            {
                                "name": name,
                                "address": str(row.get("address", "不知道")).strip() or "不知道",
                                "comment": str(row.get("comment", "文章整理")).strip() or "文章整理",
                                "dishes": str(row.get("dishes", "不知道")).strip() or "不知道",
                            }
                        )
                        if len(out) >= max_count:
                            break
                    return {
                        "intent": str(payload.get("intent", "unknown") or "unknown").strip() or "unknown",
                        "is_food_related": bool(payload.get("is_food_related")),
                        "name_like": bool(payload.get("name_like")),
                        "restaurants": out,
                        "search_keywords": [str(x).strip() for x in (payload.get("search_keywords") or []) if str(x).strip()][:5],
                        "reply": str(payload.get("reply", "")).strip(),
                    }
                except Exception as cli_err:
                    print(f"Gemini CLI primary food dialogue failed: {cli_err}")
            client, model_name = self._build_client_and_model(self.model)
            completion = self._create_completion_with_model_fallback(
                client,
                model=model_name,
                messages=[
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
                max_tokens=1000,
                response_format={"type": "json_object"},
            )
            self._log_usage("food_dialogue", getattr(completion, "usage", None), line_user_id, {"max_count": max_count})
            content = (completion.choices[0].message.content or "").strip()
            payload = json.loads(self.__extract_json_block(content))
            if not isinstance(payload, dict):
                payload = {}
            rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
            out = []
            seen = set()
            for row in rows:
                if not isinstance(row, dict):
                    continue
                name = str(row.get("name", "")).strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                out.append(
                    {
                        "name": name,
                        "address": str(row.get("address", "不知道")).strip() or "不知道",
                        "comment": str(row.get("comment", "文章整理")).strip() or "文章整理",
                        "dishes": str(row.get("dishes", "不知道")).strip() or "不知道",
                    }
                )
                if len(out) >= max_count:
                    break
            return {
                "intent": str(payload.get("intent", "unknown") or "unknown").strip() or "unknown",
                "is_food_related": bool(payload.get("is_food_related")),
                "name_like": bool(payload.get("name_like")),
                "restaurants": out,
                "search_keywords": [str(x).strip() for x in (payload.get("search_keywords") or []) if str(x).strip()][:5],
                "reply": str(payload.get("reply", "")).strip(),
            }
        except Exception as err:
            print(f"food dialogue analyze error: {err}")
            if (not needs_openai) and self.backup_api_key and self.backup_api_key != self.api_key and self._is_hf_402_error(err):
                try:
                    text_to_check = self.__filter_str(str(text_to_check))
                    client, model_name = self._build_client_and_model_with_key(self.model, self.backup_api_key)
                    guide = self.high_tier_guide or ""
                    prompt = (
                        "請把下面這段使用者訊息視為一段與貪吃狗的對話。"
                        "你要同時做四件事："
                        "1. 判斷這段話的意圖；"
                        "2. 判斷這段話是否和餐廳/美食/店名/食記有關；"
                        "3. 如果有關，抽出可能提到的餐廳；"
                        "4. 產生一段給使用者的回應。"
                        "請只輸出JSON物件，格式為："
                        "{\"intent\":\"restaurant_intro|recommendation|usage|bug_report|chat|unknown\","
                        "\"is_food_related\":true/false,"
                        "\"name_like\":true/false,"
                        "\"restaurants\":[{\"name\":\"...\",\"address\":\"...\",\"comment\":\"...\",\"dishes\":\"...\"}],"
                        "\"search_keywords\":[\"...\"],"
                        "\"reply\":\"...\"}。"
                        f"restaurants 最多 {int(max_count)} 家；若無法判斷則輸出空陣列。"
                        "intent 必須從這幾個值中擇一輸出：restaurant_intro、recommendation、usage、bug_report、chat、unknown。"
                        "如果 intent 是 recommendation，search_keywords 請整理出 1 到 5 個適合拿去目前食記搜尋的關鍵字，例如地區、餐種、需求；若不是 recommendation 可輸出空陣列。"
                        "reply 必須是貪吃狗可愛口吻，並引導使用者更正確地使用貪吃狗。"
                        "若內容像店名，name_like 請設為 true。"
                        "只要是問吃什麼、找推薦、某地區有什麼好吃的，都屬於 recommendation。"
                        "只要是介紹餐廳、貼餐廳資訊、提到餐廳名字，都偏向 restaurant_intro。"
                        "\n\n以下是貪吃狗口吻與使用指南：\n"
                        + guide
                        + "\n\n使用者訊息：\n"
                        + text_to_check
                    )
                    completion = self._create_completion_with_model_fallback(
                        client,
                        model=model_name,
                        messages=[
                            {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                            {"role": "user", "content": prompt},
                        ],
                        temperature=0.3,
                        max_tokens=1000,
                        response_format={"type": "json_object"},
                    )
                    self._log_usage("food_dialogue_hf_backup", getattr(completion, "usage", None), line_user_id, {"max_count": max_count})
                    content = (completion.choices[0].message.content or "").strip()
                    payload = json.loads(self.__extract_json_block(content))
                    rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
                    out = []
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name", "")).strip()
                        if not name or name in seen:
                            continue
                        seen.add(name)
                        out.append(
                            {
                                "name": name,
                                "address": str(row.get("address", "不知道")).strip() or "不知道",
                                "comment": str(row.get("comment", "文章整理")).strip() or "文章整理",
                                "dishes": str(row.get("dishes", "不知道")).strip() or "不知道",
                            }
                        )
                        if len(out) >= max_count:
                            break
                    print("HF 402 detected, switched to backup token for food dialogue")
                    return {
                        "intent": str(payload.get("intent", "unknown") or "unknown").strip() or "unknown",
                        "is_food_related": bool(payload.get("is_food_related")),
                        "name_like": bool(payload.get("name_like")),
                        "restaurants": out,
                        "search_keywords": [str(x).strip() for x in (payload.get("search_keywords") or []) if str(x).strip()][:5],
                        "reply": str(payload.get("reply", "")).strip(),
                    }
                except Exception as err2:
                    print(f"food dialogue HF backup retry failed: {err2}")
            if self.gemini_api_key and self._is_hf_402_error(err):
                try:
                    text_to_check = self.__filter_str(str(text_to_check))
                    guide = self.high_tier_guide or ""
                    prompt = (
                        "你是嚴格遵守JSON輸出的助手。"
                        "請把下面這段使用者訊息視為一段與貪吃狗的對話。"
                        "你要同時做四件事："
                        "1. 判斷這段話的意圖；"
                        "2. 判斷這段話是否和餐廳/美食/店名/食記有關；"
                        "3. 如果有關，抽出可能提到的餐廳；"
                        "4. 產生一段給使用者的回應。"
                        "請只輸出JSON物件，格式為："
                        "{\"intent\":\"restaurant_intro|recommendation|usage|bug_report|chat|unknown\","
                        "\"is_food_related\":true/false,"
                        "\"name_like\":true/false,"
                        "\"restaurants\":[{\"name\":\"...\",\"address\":\"...\",\"comment\":\"...\",\"dishes\":\"...\"}],"
                        "\"search_keywords\":[\"...\"],"
                        "\"reply\":\"...\"}。"
                        f"restaurants 最多 {int(max_count)} 家；若無法判斷則輸出空陣列。"
                        "intent 必須從這幾個值中擇一輸出：restaurant_intro、recommendation、usage、bug_report、chat、unknown。"
                        "如果 intent 是 recommendation，search_keywords 請整理出 1 到 5 個適合拿去目前食記搜尋的關鍵字，例如地區、餐種、需求；若不是 recommendation 可輸出空陣列。"
                        "reply 必須是貪吃狗可愛口吻，並引導使用者更正確地使用貪吃狗。"
                        "若內容像店名，name_like 請設為 true。"
                        "只要是問吃什麼、找推薦、某地區有什麼好吃的，都屬於 recommendation。"
                        "只要是介紹餐廳、貼餐廳資訊、提到餐廳名字，都偏向 restaurant_intro。"
                        "\n\n以下是貪吃狗口吻與使用指南：\n"
                        + guide
                        + "\n\n使用者訊息：\n"
                        + text_to_check
                    )
                    payload = self._gemini_generate_json(prompt)
                    rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
                    out = []
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name", "")).strip()
                        if not name or name in seen:
                            continue
                        seen.add(name)
                        out.append(
                            {
                                "name": name,
                                "address": str(row.get("address", "不知道")).strip() or "不知道",
                                "comment": str(row.get("comment", "文章整理")).strip() or "文章整理",
                                "dishes": str(row.get("dishes", "不知道")).strip() or "不知道",
                            }
                        )
                        if len(out) >= max_count:
                            break
                    self._log_usage("food_dialogue_gemini_fallback", None, line_user_id, {"max_count": max_count, "model": self.gemini_model})
                    return {
                        "intent": str(payload.get("intent", "unknown") or "unknown").strip() or "unknown",
                        "is_food_related": bool(payload.get("is_food_related")),
                        "name_like": bool(payload.get("name_like")),
                        "restaurants": out,
                        "search_keywords": [str(x).strip() for x in (payload.get("search_keywords") or []) if str(x).strip()][:5],
                        "reply": str(payload.get("reply", "")).strip(),
                    }
                except Exception as err2:
                    print(f"HF->Gemini food dialogue fallback failed: {err2}")
            if self.openai_api_key and self._is_hf_402_error(err):
                try:
                    text_to_check = self.__filter_str(str(text_to_check))
                    client = self._new_openai_client(os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), self.openai_api_key)
                    guide = self.high_tier_guide or ""
                    prompt = (
                        "請把下面這段使用者訊息視為一段與貪吃狗的對話。"
                        "你要同時做四件事："
                        "1. 判斷這段話的意圖；"
                        "2. 判斷這段話是否和餐廳/美食/店名/食記有關；"
                        "3. 如果有關，抽出可能提到的餐廳；"
                        "4. 產生一段給使用者的回應。"
                        "請只輸出JSON物件，格式為："
                        "{\"intent\":\"restaurant_intro|recommendation|usage|bug_report|chat|unknown\","
                        "\"is_food_related\":true/false,"
                        "\"name_like\":true/false,"
                        "\"restaurants\":[{\"name\":\"...\",\"address\":\"...\",\"comment\":\"...\",\"dishes\":\"...\"}],"
                        "\"search_keywords\":[\"...\"],"
                        "\"reply\":\"...\"}。"
                        f"restaurants 最多 {int(max_count)} 家；若無法判斷則輸出空陣列。"
                        "intent 必須從這幾個值中擇一輸出：restaurant_intro、recommendation、usage、bug_report、chat、unknown。"
                        "如果 intent 是 recommendation，search_keywords 請整理出 1 到 5 個適合拿去目前食記搜尋的關鍵字，例如地區、餐種、需求；若不是 recommendation 可輸出空陣列。"
                        "reply 必須是貪吃狗可愛口吻，並引導使用者更正確地使用貪吃狗。"
                        "若內容像店名，name_like 請設為 true。"
                        "只要是問吃什麼、找推薦、某地區有什麼好吃的，都屬於 recommendation。"
                        "只要是介紹餐廳、貼餐廳資訊、提到餐廳名字，都偏向 restaurant_intro。"
                        "\n\n以下是貪吃狗口吻與使用指南：\n"
                        + guide
                        + "\n\n使用者訊息：\n"
                        + text_to_check
                    )
                    completion = client.chat.completions.create(
                        model="gpt-5.3-codex",
                        messages=[
                            {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                            {"role": "user", "content": prompt},
                        ],
                        temperature=0.3,
                        max_tokens=1000,
                        response_format={"type": "json_object"},
                    )
                    self._log_usage("food_dialogue_codex_fallback", getattr(completion, "usage", None), line_user_id, {"max_count": max_count})
                    content = (completion.choices[0].message.content or "").strip()
                    payload = json.loads(self.__extract_json_block(content))
                    rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
                    out = []
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name", "")).strip()
                        if not name or name in seen:
                            continue
                        seen.add(name)
                        out.append(
                            {
                                "name": name,
                                "address": str(row.get("address", "不知道")).strip() or "不知道",
                                "comment": str(row.get("comment", "文章整理")).strip() or "文章整理",
                                "dishes": str(row.get("dishes", "不知道")).strip() or "不知道",
                            }
                        )
                        if len(out) >= max_count:
                            break
                    return {
                        "intent": str(payload.get("intent", "unknown") or "unknown").strip() or "unknown",
                        "is_food_related": bool(payload.get("is_food_related")),
                        "name_like": bool(payload.get("name_like")),
                        "restaurants": out,
                        "search_keywords": [str(x).strip() for x in (payload.get("search_keywords") or []) if str(x).strip()][:5],
                        "reply": str(payload.get("reply", "")).strip(),
                    }
                except Exception as err2:
                    print(f"HF->Codex food dialogue fallback failed: {err2}")
            return {"intent": "unknown", "is_food_related": False, "name_like": False, "restaurants": [], "reply": "", "search_keywords": []}
        if (not needs_openai) and (not (self.api_key or self.backup_api_key)):
            return ""
        try:
            client, model_name = self._build_client_and_model(self.model)
            user_prompt = self._build_tanchigou_review_rewrite_prompt(
                ig_comment=ig_comment,
                good_review=good_review,
                bad_review=bad_review,
                limit=limit,
            )
            completion = self._create_completion_with_model_fallback(
                client,
                model=model_name,
                messages=[
                    {"role": "system", "content": "你是資深美食評論編輯，擅長精煉自然口吻。\n" + (self.high_tier_guide or "")},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.4,
                max_tokens=200,
            )
            self._log_usage("rewrite", getattr(completion, "usage", None), "", {"limit": limit})
            text = (completion.choices[0].message.content or "").strip().replace("\n", " ")
            return self._strip_rating_mentions(text)
        except Exception as err:
            print(f"HF rewrite error: {err}")
            if (not needs_openai) and self.backup_api_key and self.backup_api_key != self.api_key and self._is_hf_402_error(err):
                try:
                    client, model_name = self._build_client_and_model_with_key(self.model, self.backup_api_key)
                    completion = self._create_completion_with_model_fallback(
                        client,
                        model=model_name,
                        messages=[
                            {"role": "system", "content": "你是資深美食評論編輯，擅長精煉自然口吻。\n" + (self.high_tier_guide or "")},
                            {"role": "user", "content": user_prompt},
                        ],
                        temperature=0.4,
                        max_tokens=200,
                    )
                    self._log_usage("rewrite_hf_backup", getattr(completion, "usage", None), "", {"limit": limit})
                    return (completion.choices[0].message.content or "").strip().replace("\n", " ")
                except Exception as err2:
                    print(f"HF backup rewrite failed: {err2}")
            if self.gemini_api_key and self._is_hf_402_error(err):
                try:
                    prompt = (
                        "你是資深美食評論編輯，擅長精煉自然口吻。\n"
                        + (self.high_tier_guide or "")
                        + "\n"
                        + self._build_tanchigou_review_rewrite_prompt(
                            ig_comment=ig_comment,
                            good_review=good_review,
                            bad_review=bad_review,
                            limit=limit,
                        )
                    )
                    text = self._strip_rating_mentions(self._gemini_generate_text(prompt).replace("\n", " ").strip())
                    self._log_usage("rewrite_gemini_fallback", None, "", {"limit": limit, "model": self.gemini_model})
                    return text
                except Exception as err2:
                    print(f"HF->Gemini rewrite fallback failed: {err2}")
            return ""

    def extract_restaurant_candidates(self, text_to_check, max_count=8, line_user_id="", include_places=False):
        requested_model = str(self.model or "").strip()
        needs_openai = requested_model == "codex" or requested_model.startswith("openai:")
        try:
            text_to_check = self.__filter_str(str(text_to_check))
            prompt = self._candidate_extract_prompt(max_count, include_places)
            agicto_payload = self._agicto_chat_json(
                "candidate_extract",
                [
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                    {"role": "user", "content": prompt + "\n內容:\n" + text_to_check},
                ],
                temperature=0.1,
                max_tokens=900,
                line_user_id=line_user_id,
                meta={"max_count": max_count},
            )
            if agicto_payload is not None:
                return self._normalize_restaurant_rows(agicto_payload, max_count)

            if needs_openai and not self.openai_api_key:
                return []
            if (not needs_openai) and (not (self.api_key or self.backup_api_key)):
                return []

            if self._gemini_cli_is_available():
                try:
                    payload = self._gemini_cli_generate_json(
                        "你是嚴格遵守JSON輸出的助手。" + prompt + "\n內容:\n" + text_to_check,
                        line_user_id=line_user_id,
                        endpoint="candidate_extract_gemini_cli_primary",
                    )
                    rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
                    out = []
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name", "")).strip()
                        if not name or name in seen:
                            continue
                        seen.add(name)
                        out.append(
                            {
                                "name": name,
                                "address": str(row.get("address", "不知道")).strip() or "不知道",
                                "comment": str(row.get("comment", "文章整理")).strip() or "文章整理",
                                "dishes": str(row.get("dishes", "不知道")).strip() or "不知道",
                            }
                        )
                        if len(out) >= max_count:
                            break
                    return out
                except Exception as cli_err:
                    print(f"Gemini CLI primary candidate extract failed: {cli_err}")
            client, model_name = self._build_client_and_model(self.model)
            completion = self._create_completion_with_model_fallback(
                client,
                model=model_name,
                messages=[
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                    {"role": "user", "content": prompt + "\n內容:\n" + text_to_check},
                ],
                temperature=0.1,
                max_tokens=900,
                response_format={"type": "json_object"},
            )
            self._log_usage("candidate_extract", getattr(completion, "usage", None), line_user_id, {"max_count": max_count})
            content = (completion.choices[0].message.content or "").strip()
            payload = json.loads(self.__extract_json_block(content))
            rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
            out = []
            seen = set()
            for row in rows:
                if not isinstance(row, dict):
                    continue
                name = str(row.get("name", "")).strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                out.append(
                    {
                        "name": name,
                        "address": str(row.get("address", "不知道")).strip() or "不知道",
                        "comment": str(row.get("comment", "文章整理")).strip() or "文章整理",
                        "dishes": str(row.get("dishes", "不知道")).strip() or "不知道",
                    }
                )
                if len(out) >= max_count:
                    break
            return out
        except Exception as err:
            print(f"HF multi-candidate extract error: {err}")
            if (not needs_openai) and self.backup_api_key and self.backup_api_key != self.api_key and self._is_hf_402_error(err):
                try:
                    client, model_name = self._build_client_and_model_with_key(self.model, self.backup_api_key)
                    prompt = self._candidate_extract_prompt(max_count, include_places)
                    completion = self._create_completion_with_model_fallback(
                        client,
                        model=model_name,
                        messages=[
                            {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                            {"role": "user", "content": prompt + "\n內容:\n" + text_to_check},
                        ],
                        temperature=0.1,
                        max_tokens=900,
                        response_format={"type": "json_object"},
                    )
                    self._log_usage("candidate_extract_hf_backup", getattr(completion, "usage", None), line_user_id, {"max_count": max_count})
                    content = (completion.choices[0].message.content or "").strip()
                    payload = json.loads(self.__extract_json_block(content))
                    rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
                    out = []
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name", "")).strip()
                        if not name or name in seen:
                            continue
                        seen.add(name)
                        out.append(
                            {
                                "name": name,
                                "address": str(row.get("address", "")).strip() or "不知道",
                                "comment": str(row.get("comment", "")).strip() or "文章整理",
                                "dishes": str(row.get("dishes", "")).strip() or "不知道",
                            }
                        )
                        if len(out) >= max_count:
                            break
                    print("HF 402 detected, switched to backup token")
                    return out
                except Exception as err2:
                    print(f"HF backup candidate retry failed: {err2}")
            if self.gemini_api_key and self._is_hf_402_error(err):
                try:
                    prompt = (
                        "你是嚴格遵守JSON輸出的助手。"
                        + self._candidate_extract_prompt(max_count, include_places)
                        + "\n內容:\n" + text_to_check
                    )
                    payload = self._gemini_generate_json(prompt)
                    rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
                    out = []
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name", "")).strip()
                        if not name or name in seen:
                            continue
                        seen.add(name)
                        out.append(
                            {
                                "name": name,
                                "address": str(row.get("address", "")).strip() or "不知道",
                                "comment": str(row.get("comment", "")).strip() or "文章整理",
                                "dishes": str(row.get("dishes", "")).strip() or "不知道",
                            }
                        )
                        if len(out) >= max_count:
                            break
                    self._log_usage("candidate_extract_gemini_fallback", None, line_user_id, {"max_count": max_count, "model": self.gemini_model})
                    return out
                except Exception as err2:
                    print(f"HF->Gemini candidate fallback failed: {err2}")
            if self.openai_api_key and self._is_hf_402_error(err):
                try:
                    client = self._new_openai_client(os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), self.openai_api_key)
                    prompt = self._candidate_extract_prompt(max_count, include_places)
                    completion = client.chat.completions.create(
                        model="gpt-5.3-codex",
                        messages=[
                            {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                            {"role": "user", "content": prompt + "\n內容:\n" + text_to_check},
                        ],
                        temperature=0.1,
                        max_tokens=900,
                        response_format={"type": "json_object"},
                    )
                    self._log_usage("candidate_extract_codex_fallback", getattr(completion, "usage", None), line_user_id, {"max_count": max_count})
                    content = (completion.choices[0].message.content or "").strip()
                    payload = json.loads(self.__extract_json_block(content))
                    rows = payload.get("restaurants", []) if isinstance(payload, dict) else []
                    out = []
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        name = str(row.get("name", "")).strip()
                        if not name or name in seen:
                            continue
                        seen.add(name)
                        out.append(
                            {
                                "name": name,
                                "address": str(row.get("address", "")).strip() or "不知道",
                                "comment": str(row.get("comment", "")).strip() or "文章整理",
                                "dishes": str(row.get("dishes", "")).strip() or "不知道",
                            }
                        )
                        if len(out) >= max_count:
                            break
                    return out
                except Exception as err2:
                    print(f"HF->Codex candidate fallback failed: {err2}")
            return []

    def classify_command_intent(self, text_to_check, candidate_actions, line_user_id=""):
        raw_text = str(text_to_check or "").strip()
        actions = [str(x or "").strip() for x in (candidate_actions or []) if str(x or "").strip()]
        if not raw_text or not actions:
            return {"action": "none", "confidence": 0.0}

        prompt = (
            "請判斷這句話是否是在對貪吃狗下指令。"
            "你只能從候選 action 中選一個最像的，或輸出 none。"
            "請只輸出 JSON："
            "{\"action\":\"...或none\",\"confidence\":0到1之間的小數,\"reason\":\"...\"}。\n"
            "候選 action 與含義如下：\n"
            "- show_help_flex: 想看用法、說明、help\n"
            "- open_current_food_journal: 想打開目前食記、開食記\n"
            "- create_new_food_journal: 想建立新食記\n"
            "- change_current_food_journal: 想切換、變更目前食記\n"
            "- create_vote_flex_from_current_journal: 想投票\n"
            "- activate_hoja: 想啟動 Hoja\n"
            "- mute_hoja: 想叫 Hoja 安靜、閉嘴\n"
            f"本次允許輸出的 action 只有：{', '.join(actions)} 或 none。\n"
            f"使用者訊息：{raw_text}"
        )

        def _normalize_payload(payload):
            if not isinstance(payload, dict):
                return {"action": "none", "confidence": 0.0}
            action = str(payload.get("action", "none") or "none").strip()
            if action not in actions:
                action = "none"
            try:
                confidence = float(payload.get("confidence", 0) or 0)
            except Exception:
                confidence = 0.0
            confidence = max(0.0, min(1.0, confidence))
            return {"action": action, "confidence": confidence}

        agicto_payload = self._agicto_chat_json(
            "command_intent",
            [
                {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=220,
            line_user_id=line_user_id,
            meta={"candidates": actions},
        )
        if agicto_payload is not None:
            return _normalize_payload(agicto_payload)

        requested_model = str(self.model or "").strip()
        needs_openai = requested_model == "codex" or requested_model.startswith("openai:")
        try:
            if needs_openai and not self.openai_api_key:
                return {"action": "none", "confidence": 0.0}
            if (not needs_openai) and (not (self.api_key or self.backup_api_key)):
                return {"action": "none", "confidence": 0.0}
            client, model_name = self._build_client_and_model(self.model)
            completion = self._create_completion_with_model_fallback(
                client,
                model=model_name,
                messages=[
                    {"role": "system", "content": "你是嚴格遵守JSON輸出的助手。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=220,
                response_format={"type": "json_object"},
            )
            self._log_usage("command_intent", getattr(completion, "usage", None), line_user_id, {"candidates": actions})
            content = (completion.choices[0].message.content or "").strip()
            return _normalize_payload(json.loads(self.__extract_json_block(content)))
        except Exception as err:
            print(f"command intent classify error: {err}")
            if self.gemini_api_key and self._is_hf_402_error(err):
                try:
                    payload = self._gemini_generate_json("你是嚴格遵守JSON輸出的助手。\n" + prompt)
                    self._log_usage("command_intent_gemini_fallback", None, line_user_id, {"candidates": actions, "model": self.gemini_model})
                    return _normalize_payload(payload)
                except Exception as err2:
                    print(f"command intent gemini fallback failed: {err2}")
            return {"action": "none", "confidence": 0.0}

    # keep old misspelled method name for drop-in compatibility
    def getGemmniReply(self, text_to_check, line_user_id="", platform_name="", skip_relevance_gate=False):
        return self.getHugginReply(
            text_to_check,
            line_user_id=line_user_id,
            platform_name=platform_name,
            skip_relevance_gate=skip_relevance_gate,
        )
