from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait
from bs4 import BeautifulSoup
import requests
import time
import re
import os
from pathlib import Path
from env_loader import required_secret
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse
import json
import psycopg2
from myGeo import GeoManager
import hashlib
import ipaddress
import socket
from urllib.parse import urljoin

try:
    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api._errors import IpBlocked, RequestBlocked
    from youtube_transcript_api.proxies import GenericProxyConfig
except ImportError:
    YouTubeTranscriptApi = None
    IpBlocked = None
    RequestBlocked = None
    GenericProxyConfig = None


class PostManager:
  #def __init__(self):
    IG_HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    COMMON_HEADERS = dict(IG_HEADERS)
    FB_HEADERS = {
        "User-Agent": "Mozilla/5.0",
        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    @staticmethod
    def _is_enabled(env_name, default="0"):
        return str(os.getenv(env_name, default)).strip().lower() in {"1", "true", "yes", "on"}

    @staticmethod
    def _db_conn():
        return psycopg2.connect(
            dbname=os.getenv("POSTGRES_DB", "hoja"),
            user=os.getenv("POSTGRES_USER", "postgres"),
            password=required_secret("POSTGRES_PASSWORD"),
            host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
            port=os.getenv("POSTGRES_PORT", "5432"),
        )

    @staticmethod
    def _get_global_config(key):
        try:
            conn = PostManager._db_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT config_value FROM hoja_global_config WHERE config_key = %s", (str(key),))
                    row = cur.fetchone()
                    return str(row[0]).strip() if row and row[0] is not None else ""
            finally:
                conn.close()
        except Exception as err:
            print(f"postcrawl get global config failed: {err}")
            return ""

    @staticmethod
    def _parse_cookie_header(raw_cookie):
        cookies = {}
        for part in str(raw_cookie or "").split(';'):
            if '=' not in part:
                continue
            k, v = part.split('=', 1)
            k = k.strip()
            v = v.strip()
            if not k:
                continue
            cookies[k] = v
        return cookies

    @staticmethod
    def _normalize_instagram_url(url):
        m = re.search(r"https?://(?:www\.)?instagram\.com/(reels?|p|tv)/([A-Za-z0-9_-]+)", url)
        if not m:
            return url, None
        post_type = m.group(1)
        if post_type == "reels":
            post_type = "reel"
        shortcode = m.group(2)
        return f"https://www.instagram.com/{post_type}/{shortcode}/", shortcode

    @staticmethod
    def _fetch_instagram_browser_html(url, cookies):
        opt = webdriver.ChromeOptions()
        opt.page_load_strategy = "eager"
        opt.add_argument("--no-sandbox")
        opt.add_argument("--disable-dev-shm-usage")
        opt.add_argument("--disable-gpu")
        opt.add_argument("--headless=new")
        opt.add_argument("--window-size=1400,1200")
        opt.add_argument("--lang=zh-TW")
        opt.add_argument(f"--user-agent={PostManager.IG_HEADERS['User-Agent']}")

        browser = None
        timeout = max(5, int(os.getenv("IG_BROWSER_TIMEOUT_SECONDS", "12")))
        try:
            browser = webdriver.Chrome(options=opt)
            browser.set_page_load_timeout(timeout)
            try:
                browser.get("https://www.instagram.com/")
            except TimeoutException:
                browser.execute_script("window.stop();")

            for name, value in (cookies or {}).items():
                try:
                    browser.add_cookie({
                        "name": str(name),
                        "value": str(value),
                        "domain": ".instagram.com",
                        "path": "/",
                    })
                except WebDriverException:
                    continue

            try:
                browser.get(url)
            except TimeoutException:
                browser.execute_script("window.stop();")

            def _post_content_ready(driver):
                metas = driver.find_elements(By.CSS_SELECTOR, 'meta[property="og:description"]')
                if any(len((meta.get_attribute("content") or "").strip()) >= 80 for meta in metas):
                    return True
                mains = driver.find_elements(By.CSS_SELECTOR, "main")
                return any(len((main.text or "").strip()) >= 80 for main in mains)

            WebDriverWait(browser, timeout).until(_post_content_ready)
            return browser.page_source
        except (TimeoutException, WebDriverException) as err:
            print(f"instagram browser fallback failed: {err}")
            return ""
        finally:
            if browser is not None:
                try:
                    browser.quit()
                except WebDriverException:
                    pass

    @staticmethod
    def _extract_from_json_data(data):
        if not isinstance(data, dict):
            return None, None

        username = (
            data.get("author_name")
            or data.get("username")
            or data.get("owner", {}).get("username")
            or data.get("graphql", {}).get("shortcode_media", {}).get("owner", {}).get("username")
        )
        caption = (
            data.get("title")
            or data.get("caption")
            or data.get("graphql", {}).get("shortcode_media", {}).get("edge_media_to_caption", {}).get("edges", [{}])[0].get("node", {}).get("text")
        )
        return username, caption

    @staticmethod
    def _extract_instagram_profile_username(url):
        try:
            parsed = urlparse(str(url or "").strip())
        except Exception:
            return None

        host = (parsed.netloc or "").lower()
        if "instagram.com" not in host:
            return None

        path = (parsed.path or "").strip('/')
        if not path:
            return None

        segments = [seg for seg in path.split('/') if seg]
        if len(segments) != 1:
            return None

        username = segments[0]
        reserved = {
            'p', 'reel', 'reels', 'tv', 'stories', 'explore', 'accounts',
            'about', 'developer', 'directory', 'challenge', 'oauth',
        }
        if username.lower() in reserved:
            return None

        if not re.fullmatch(r"[A-Za-z0-9._]+", username):
            return None
        return username

    @staticmethod
    def _extract_from_profile_json(data):
        if not isinstance(data, dict):
            return None, None

        user = data.get('data', {}).get('user', {})
        if not isinstance(user, dict) or not user:
            return None, None

        username = str(user.get('username') or '').strip() or None
        full_name = str(user.get('full_name') or '').strip()
        biography = str(user.get('biography') or '').strip()
        category_name = str(user.get('category_name') or '').strip()
        external_url = str(user.get('external_url') or '').strip()

        parts = []
        if full_name and full_name != username:
            parts.append(f"名稱：{full_name}")
        if biography:
            parts.append(f"簡介：{biography}")
        if category_name:
            parts.append(f"分類：{category_name}")
        if external_url:
            parts.append(f"連結：{external_url}")

        timeline = user.get('edge_owner_to_timeline_media', {})
        edges = timeline.get('edges', []) if isinstance(timeline, dict) else []
        captions = []
        for edge in edges[:3]:
            node = edge.get('node', {}) if isinstance(edge, dict) else {}
            caption_edges = node.get('edge_media_to_caption', {}).get('edges', []) if isinstance(node, dict) else []
            if caption_edges:
                txt = str(caption_edges[0].get('node', {}).get('text') or '').strip()
                if txt:
                    captions.append(txt.replace('\n', ' ')[:100])
        if captions:
            parts.append('近期貼文：' + ' | '.join(captions))

        text = '\n'.join(parts).strip()
        return username or 'unknown_user', text or None

    @staticmethod
    def _extract_ig_preview_image_url(oembed_payload=None, html_content=""):
        if isinstance(oembed_payload, dict):
            thumb = str(oembed_payload.get("thumbnail_url") or "").strip()
            if thumb.startswith("http://") or thumb.startswith("https://"):
                return thumb

        html = str(html_content or "").strip()
        if not html:
            return ""

        try:
            soup = BeautifulSoup(html, "html.parser")
            og_img = soup.find("meta", attrs={"property": "og:image"})
            if og_img and og_img.get("content"):
                url = str(og_img.get("content") or "").strip()
                if url.startswith("http://") or url.startswith("https://"):
                    return url
            tw_img = soup.find("meta", attrs={"name": "twitter:image"})
            if tw_img and tw_img.get("content"):
                url = str(tw_img.get("content") or "").strip()
                if url.startswith("http://") or url.startswith("https://"):
                    return url
        except Exception:
            pass

        # Last fallback: regex scan
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html, flags=re.IGNORECASE)
        if m:
            url = str(m.group(1) or "").strip()
            if url.startswith("http://") or url.startswith("https://"):
                return url
        return ""

    @staticmethod
    def _is_public_ip(hostname: str) -> bool:
        host = str(hostname or "").strip()
        if not host:
            return False
        low = host.lower()
        if low in {"localhost", "localhost.localdomain"}:
            return False
        if low.endswith(".local"):
            return False
        if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", low):
            # ip literal
            try:
                ip = ipaddress.ip_address(low)
            except ValueError:
                return False
            return not (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            )
        try:
            infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        except Exception:
            return False
        if not infos:
            return False
        for info in infos:
            try:
                ip_str = info[4][0]
                ip = ipaddress.ip_address(ip_str)
            except Exception:
                return False
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            ):
                return False
        return True

    @staticmethod
    def _download_image_cache(url: str, cookies=None, cache_rel_dir: str = "previews", max_bytes: int = 4 * 1024 * 1024):
        url = str(url or "").strip()
        if not url:
            return "", ""

        try:
            parsed = urlparse(url)
        except Exception:
            return "", ""

        scheme = (parsed.scheme or "").lower()
        if scheme not in {"http", "https"}:
            return "", ""

        host = parsed.hostname or ""
        if not PostManager._is_public_ip(host):
            return "", ""

        base_dir = str(os.getenv("HOJA_IMAGE_DIR", str(Path(__file__).resolve().parent.parent / "image")))
        cache_dir = os.path.join(base_dir, cache_rel_dir)
        os.makedirs(cache_dir, exist_ok=True)

        digest = hashlib.md5(url.encode("utf-8")).hexdigest()

        session = requests.Session()
        headers = dict(PostManager.IG_HEADERS)
        try:
            cur_url = url
            resp = None
            for _ in range(3):
                resp = session.get(cur_url, headers=headers, cookies=cookies or None, stream=True, timeout=(3, 10), allow_redirects=False)
                if resp is None:
                    return "", ""
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                    next_url = urljoin(cur_url, resp.headers.get("Location"))
                    resp.close()
                    try:
                        next_parsed = urlparse(next_url)
                    except Exception:
                        return "", ""
                    if (next_parsed.scheme or "").lower() not in {"http", "https"}:
                        return "", ""
                    if not PostManager._is_public_ip(next_parsed.hostname or ""):
                        return "", ""
                    cur_url = next_url
                    continue
                break

            if resp is None or not resp.ok:
                try:
                    if resp is not None:
                        resp.close()
                except Exception:
                    pass
                return "", ""

            content_type = str(resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if not content_type.startswith("image/"):
                resp.close()
                return "", ""

            ext_map = {
                "image/jpeg": "jpg",
                "image/jpg": "jpg",
                "image/png": "png",
                "image/webp": "webp",
                "image/gif": "gif",
            }
            ext = ext_map.get(content_type, "jpg")
            filename = f"{digest}.{ext}"
            final_path = os.path.join(cache_dir, filename)
            rel_path = filename
            if os.path.exists(final_path) and os.path.getsize(final_path) > 0:
                resp.close()
                return rel_path, final_path

            tmp_path = final_path + f".tmp.{int(time.time())}"
            written = 0
            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > max_bytes:
                        resp.close()
                        try:
                            f.close()
                        finally:
                            pass
                        try:
                            os.remove(tmp_path)
                        except Exception:
                            pass
                        return "", ""
                    f.write(chunk)
            resp.close()
            if written <= 0:
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
                return "", ""
            os.replace(tmp_path, final_path)
            return rel_path, final_path
        except Exception:
            return "", ""

    IG_SHARE_URL_RE = re.compile(
        r"^https?://(?:www\.)?instagram\.com/share/(?:(?:reels?|p|tv)/)?[A-Za-z0-9_-]+",
        re.IGNORECASE,
    )
    IG_POST_URL_RE = re.compile(
        r"^https://(?:www\.)?instagram\.com/(?:reels?|p|tv)/[A-Za-z0-9_-]+",
        re.IGNORECASE,
    )

    @staticmethod
    def _resolve_instagram_share_url(url):
        """Expand an IG app share link (instagram.com/share/<code>) to its /p/ or /reel/ URL.

        The share link is a single 302 to the real post. It is followed without
        cookies: a stale session cookie turns it into a redirect to the homepage.
        """
        text = str(url or "").strip()
        if not PostManager.IG_SHARE_URL_RE.match(text):
            return url
        try:
            resp = requests.get(text, headers=PostManager.IG_HEADERS, timeout=8, allow_redirects=False)
        except requests.RequestException as err:
            print(f"instagram share resolve error: {err}")
            return url
        location = urljoin(text, resp.headers.get("Location") or "")
        if PostManager.IG_POST_URL_RE.match(location):
            print(f"instagram share resolved: {text} -> {location}")
            return location
        print(f"instagram share unresolved: status={resp.status_code}")
        return url

    @staticmethod
    def _ig_result_has_text(result):
        if not isinstance(result, tuple) or len(result) < 2:
            return False
        text = str(result[1] or "").strip().lower()
        return bool(text) and text not in {"unknown", "unknown.", "none"}

    # After an anonymous retry rescues a post, assume the cookie is stale for a
    # while and try anonymously first, so each link doesn't pay for the slow
    # cookie attempt (which ends in the headless-browser fallback).
    IG_COOKIE_STALE_SECONDS = 30 * 60
    _ig_cookie_stale_until = 0.0

    @staticmethod
    def getIgPost(url):
        url = PostManager._resolve_instagram_share_url(url)
        # A stale session cookie makes Instagram redirect every request to the
        # homepage, while the same public post is readable anonymously. In
        # "optional" mode, fall back between cookie and anonymous fetches.
        ig_cookie_mode = (PostManager._get_global_config("ig_cookie_mode") or os.getenv("IG_COOKIE_MODE", "optional")).strip().lower()
        has_cookie = bool(PostManager._get_global_config("ig_cookie") or os.getenv("IG_COOKIE", ""))
        can_fallback = ig_cookie_mode not in {"off", "required"} and has_cookie
        anonymous_first = can_fallback and time.time() < PostManager._ig_cookie_stale_until
        order = (False, True) if anonymous_first else (True, False)

        result = PostManager._get_ig_post_once(url, use_cookies=order[0])
        if PostManager._ig_result_has_text(result) or not can_fallback:
            return result
        if order[0]:
            print("instagram: no text with cookie; retrying anonymously (IG cookie may be expired)")
        else:
            print("instagram: no text anonymously; retrying with cookie")
        retry = PostManager._get_ig_post_once(url, use_cookies=order[1])
        if not PostManager._ig_result_has_text(retry):
            return result
        if order[1]:
            PostManager._ig_cookie_stale_until = 0.0
        else:
            PostManager._ig_cookie_stale_until = time.time() + PostManager.IG_COOKIE_STALE_SECONDS
            print("instagram: anonymous retry succeeded; IG cookie looks expired, refresh ig_cookie in admin config")
        return retry

    @staticmethod
    def _get_ig_post_once(url, use_cookies=True):
        post_text = ""
        author = "unknown_user"
        print(f'Hi, {url}')
        html_content = ""
        preview_image_url = ""
        preview_image_path = ""
        oembed_payload = None
        normalized_url, shortcode = PostManager._normalize_instagram_url(url)
        post_type = "p"
        m_post = re.search(r"instagram\.com/(reel|p|tv)/([A-Za-z0-9_-]+)", normalized_url)
        if m_post:
            post_type = m_post.group(1)

        ig_cookie_mode = (PostManager._get_global_config("ig_cookie_mode") or os.getenv("IG_COOKIE_MODE", "optional")).strip().lower()
        if ig_cookie_mode not in {"off", "optional", "required"}:
            ig_cookie_mode = "optional"
        ig_cookie_raw = PostManager._get_global_config("ig_cookie") or os.getenv("IG_COOKIE", "")
        ig_cookies = PostManager._parse_cookie_header(ig_cookie_raw) if use_cookies else {}
        req_kwargs = {"timeout": 8}
        if ig_cookies:
            req_kwargs["cookies"] = ig_cookies

        if ig_cookie_mode == "required" and not ig_cookies:
            return "unknown_user", "Unknown"

        profile_crawl_enabled = PostManager._is_enabled("IG_PROFILE_SCRAPE_ENABLED", "1")
        profile_username = PostManager._extract_instagram_profile_username(url) if profile_crawl_enabled else None
        if profile_username:
            normalized_url = f"https://www.instagram.com/{profile_username}/"

        # 0) Profile homepage endpoint for public business/creator pages.
        if profile_username and not shortcode:
            try:
                profile_api_url = (
                    "https://i.instagram.com/api/v1/users/web_profile_info/"
                    f"?username={quote(profile_username)}"
                )
                profile_headers = dict(PostManager.IG_HEADERS)
                profile_headers["x-ig-app-id"] = "936619743392459"
                profile_resp = requests.get(profile_api_url, headers=profile_headers, **req_kwargs)
                if profile_resp.ok and "application/json" in profile_resp.headers.get("Content-Type", ""):
                    payload = profile_resp.json()
                    parsed_author, parsed_text = PostManager._extract_from_profile_json(payload)
                    if parsed_author:
                        author = parsed_author.strip()
                    if parsed_text:
                        post_text = parsed_text.strip()
            except requests.RequestException as err:
                print(f"instagram profile endpoint error: {err}")
            except ValueError as err:
                print(f"instagram profile json decode error: {err}")

        # 1) Try __a=1 json endpoint first (fast, structured when available).
        try:
            if shortcode:
                api_url = f"https://www.instagram.com/{post_type}/{shortcode}/?__a=1&__d=dis"
                api_headers = dict(PostManager.IG_HEADERS)
                api_headers["x-ig-app-id"] = "936619743392459"
                api_resp = requests.get(api_url, headers=api_headers, **req_kwargs)
                if api_resp.ok and "application/json" in api_resp.headers.get("Content-Type", ""):
                    payload = api_resp.json()
                    parsed_author, parsed_text = PostManager._extract_from_json_data(payload)
                    if parsed_author:
                        author = parsed_author.strip()
                    if parsed_text:
                        post_text = parsed_text.strip()
        except requests.RequestException as err:
            print(f"instagram __a endpoint error: {err}")
        except ValueError as err:
            print(f"instagram __a json decode error: {err}")

        # 2) Try oEmbed endpoint (useful for thumbnail even if we already have text).
        try:
            oembed_url = f"https://www.instagram.com/api/v1/oembed/?url={quote(normalized_url, safe=':/?=&')}"
            oembed_resp = requests.get(oembed_url, headers=PostManager.IG_HEADERS, **req_kwargs)
            if oembed_resp.ok and "application/json" in oembed_resp.headers.get("Content-Type", ""):
                payload = oembed_resp.json()
                oembed_payload = payload if isinstance(payload, dict) else None
                if not post_text:
                    parsed_author, parsed_text = PostManager._extract_from_json_data(payload)
                    if parsed_author:
                        author = parsed_author.strip()
                    if parsed_text:
                        post_text = parsed_text.strip()
        except requests.RequestException as err:
            print(f"instagram oembed error: {err}")
        except ValueError as err:
            print(f"instagram oembed json decode error: {err}")

        # 3) Fetch HTML for OG/meta/regex fallback.
        try:
            resp = requests.get(normalized_url, headers=PostManager.IG_HEADERS, timeout=10, cookies=ig_cookies if ig_cookies else None)
            if resp.ok:
                html_content = resp.text
        except requests.RequestException as err:
            print(f"requests fetch error: {err}")

        soup = BeautifulSoup(html_content, 'html.parser')

        # 4) Parse HTML fallback.
        og_desc = soup.find("meta", attrs={"property": "og:description"})
        og_title = soup.find("meta", attrs={"property": "og:title"})

        if (not post_text) and og_desc and og_desc.get("content"):
            post_text = og_desc["content"].strip()
        elif (not post_text) and og_title and og_title.get("content"):
            post_text = og_title["content"].strip()

        # Prefer handle/account id from og:description:
        # "12K likes, 75 comments - eateat_bao5252 on March 1, 2026: ..."
        if (author == "unknown_user") and og_desc and og_desc.get("content"):
            desc = og_desc["content"].strip()
            m = re.search(r"-\s*([A-Za-z0-9._]+)\s+on\s", desc)
            if m:
                author = m.group(1)

        if (author == "unknown_user") and og_title and og_title.get("content"):
            title_text = og_title["content"].strip()
            # If we didn't parse account id, fallback to old display-name parsing.
            if " on Instagram" in title_text:
                author = title_text.split(" on Instagram", 1)[0].strip()
            elif ":" in title_text:
                author = title_text.split(":", 1)[0].strip()

        if author == "unknown_user" and html_content:
            m_author = re.search(r'"owner"\s*:\s*\{[^{}]*"username"\s*:\s*"([^"]+)"', html_content)
            if m_author:
                author = m_author.group(1).strip()

        if (not post_text) and html_content:
            m_caption = re.search(r'"edge_media_to_caption"\s*:\s*\{"edges":\[\{"node":\{"text":"([^"]+)"', html_content)
            if m_caption:
                post_text = m_caption.group(1).encode("utf-8").decode("unicode_escape")

        # Fallback: old CSS selectors (kept for compatibility)
        if not post_text:
            target_paragraph_class = "_ap3a _aaco _aacu _aacx _aad7 _aade"
            paragraphs = soup.find_all(class_=target_paragraph_class)
            joined = [p.get_text(strip=True) for p in paragraphs if p.get_text(strip=True)]
            post_text = "\n".join(joined)

        use_selenium = os.getenv(
            "POST_CRAWL_USE_SELENIUM",
            "1" if ig_cookies else "0",
        ) == "1"
        if not post_text and use_selenium:
            browser_html = PostManager._fetch_instagram_browser_html(normalized_url, ig_cookies)
            browser_soup = BeautifulSoup(browser_html, "html.parser")
            browser_og_desc = browser_soup.find("meta", attrs={"property": "og:description"})
            browser_og_title = browser_soup.find("meta", attrs={"property": "og:title"})
            if browser_og_desc and browser_og_desc.get("content"):
                post_text = browser_og_desc["content"].strip()
                match = re.search(r"-\s*([A-Za-z0-9._]+)\s+on\s", post_text)
                if match:
                    author = match.group(1)
            elif browser_og_title and browser_og_title.get("content"):
                post_text = browser_og_title["content"].strip()
            if browser_html:
                html_content = browser_html

        if (not post_text) and profile_username:
            if author == "unknown_user":
                author = profile_username

        if not post_text:
            post_text = "Unknown"

        # 5) Best-effort preview image cache (opt-in by env).
        preview_image_url = PostManager._extract_ig_preview_image_url(oembed_payload=oembed_payload, html_content=html_content)
        if preview_image_url and PostManager._is_enabled("IG_PREVIEW_IMAGE_CACHE_ENABLED", "1"):
            rel_path, _abs_path = PostManager._download_image_cache(
                preview_image_url,
                cookies=ig_cookies if ig_cookies else None,
                cache_rel_dir="previews",
                max_bytes=int(os.getenv("IG_PREVIEW_IMAGE_MAX_BYTES", str(4 * 1024 * 1024))),
            )
            if rel_path:
                preview_image_path = rel_path

        seed = {"preview_image_url": preview_image_url or "", "preview_image_path": preview_image_path or ""}
        return author, post_text, seed

    @staticmethod
    def _fetch_html(url):
        html_content = ""
        try:
            resp = requests.get(url, headers=PostManager.COMMON_HEADERS, timeout=10)
            if resp.ok:
                html_content = resp.text
        except requests.RequestException as err:
            print(f"requests fetch error: {err}")

        use_selenium = os.getenv("POST_CRAWL_USE_SELENIUM", "0") == "1"
        if html_content or not use_selenium:
            return html_content

        opt = webdriver.ChromeOptions()
        opt.add_argument("--no-sandbox")
        opt.add_argument("--disable-dev-shm-usage")
        opt.add_argument("--disable-gpu")
        opt.add_argument("--headless")
        try:
            with webdriver.Chrome(options=opt) as browser:
                browser.set_page_load_timeout(12)
                try:
                    browser.get(url)
                except TimeoutException:
                    browser.execute_script("window.stop();")
                time.sleep(2)
                html_content = browser.page_source
        except WebDriverException as err:
            print(f"webdriver error: {err}")
        return html_content

    @staticmethod
    def _extract_json_ld(soup):
        for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
            raw = script.string or script.get_text() or ""
            raw = raw.strip()
            if not raw:
                continue
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                continue

            candidates = parsed if isinstance(parsed, list) else [parsed]
            for item in candidates:
                if not isinstance(item, dict):
                    continue
                author = "unknown_user"
                author_node = item.get("author")
                if isinstance(author_node, dict) and author_node.get("name"):
                    author = str(author_node.get("name")).strip()
                elif isinstance(author_node, str) and author_node.strip():
                    author = author_node.strip()

                text = (
                    item.get("articleBody")
                    or item.get("description")
                    or item.get("headline")
                    or item.get("name")
                )
                if text:
                    return author, str(text).strip()
        return None, None

    @staticmethod
    def _extract_meta_text(soup):
        if not soup:
            return "unknown_user", "Unknown"

        author = "unknown_user"
        text = ""

        author_meta = (
            soup.find("meta", attrs={"name": "author"})
            or soup.find("meta", attrs={"property": "article:author"})
            or soup.find("meta", attrs={"property": "og:site_name"})
        )
        if author_meta and author_meta.get("content"):
            author = author_meta.get("content", "").strip()

        desc_meta = (
            soup.find("meta", attrs={"property": "og:description"})
            or soup.find("meta", attrs={"name": "description"})
            or soup.find("meta", attrs={"name": "twitter:description"})
        )
        if desc_meta and desc_meta.get("content"):
            text = desc_meta.get("content", "").strip()

        if not text:
            title_meta = (
                soup.find("meta", attrs={"property": "og:title"})
                or soup.find("meta", attrs={"name": "twitter:title"})
                or soup.find("title")
            )
            if title_meta:
                if getattr(title_meta, "name", "") == "title":
                    text = title_meta.get_text(strip=True)
                else:
                    text = title_meta.get("content", "").strip()

        return author, text or "Unknown"

    @staticmethod
    def _extract_article_text(soup, max_len=6000):
        if not soup:
            return ""

        chunks = []

        article = soup.find("article")
        if article:
            for p in article.find_all(["h1", "h2", "h3", "p", "li"]):
                txt = p.get_text(" ", strip=True)
                if txt and len(txt) >= 2:
                    chunks.append(txt)

        if not chunks:
            for sel in [".entry-content", ".post-content", ".article-content", ".content", "main"]:
                node = soup.select_one(sel)
                if not node:
                    continue
                for p in node.find_all(["h1", "h2", "h3", "p", "li"]):
                    txt = p.get_text(" ", strip=True)
                    if txt and len(txt) >= 2:
                        chunks.append(txt)
                if chunks:
                    break

        if not chunks:
            for p in soup.find_all("p"):
                txt = p.get_text(" ", strip=True)
                if txt and len(txt) >= 10:
                    chunks.append(txt)

        if not chunks:
            return ""

        text = "\n".join(chunks)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        return text[:max_len]

    @staticmethod
    def _generic_post(url):
        html_content = PostManager._fetch_html(url)
        if not html_content:
            return "unknown_user", "Unknown"
        soup = BeautifulSoup(html_content, "html.parser")
        json_author, json_text = PostManager._extract_json_ld(soup)
        meta_author, meta_text = PostManager._extract_meta_text(soup)
        article_text = PostManager._extract_article_text(soup)

        author = json_author or meta_author or "unknown_user"
        base_text = json_text if json_text and json_text.lower() not in {"unknown", "none", ""} else meta_text
        base_text = base_text or "Unknown"

        if article_text:
            if base_text and base_text != "Unknown":
                base_text = f"{base_text}\n\n{article_text}"
            else:
                base_text = article_text

        return author, base_text

    @staticmethod
    def getGmapPost(url):
        geo_manager = GeoManager()
        map_info = geo_manager.get_restaurant_from_google_map_link(
            url,
            attach_super_bad=False,
        )

        lines = ["來源: Google Maps API"]
        if map_info.get("shop_name"):
            lines.append(f"店家名稱: {map_info.get('shop_name')}")
        if map_info.get("google_address"):
            lines.append(f"店家地址: {map_info.get('google_address')}")
        if map_info.get("rating"):
            lines.append(f"Google星等: {map_info.get('rating')}")
        if map_info.get("gmap_link"):
            lines.append(f"地圖連結: {map_info.get('gmap_link')}")
        text = "\n".join(lines).strip()

        seed_info = {
            "店家名稱": map_info.get("shop_name", "Unknown"),
            "店家地址": map_info.get("google_address", "Unknown"),
            "gmap_link": map_info.get("gmap_link", url),
            "google_meta": dict(map_info),
        }
        return "google_maps", text or "Unknown", seed_info

    @staticmethod
    def getFbPost(url):
        target_url = str(url or "").strip()
        fb_cookie_mode = (PostManager._get_global_config("fb_cookie_mode") or os.getenv("FB_COOKIE_MODE", "optional")).strip().lower()
        if fb_cookie_mode not in {"off", "optional", "required"}:
            fb_cookie_mode = "optional"
        fb_cookie_raw = PostManager._get_global_config("fb_cookie") or os.getenv("FB_COOKIE", "")
        fb_cookies = PostManager._parse_cookie_header(fb_cookie_raw)
        if fb_cookie_mode == "required" and not fb_cookies:
            return "facebook_login_required", "Facebook 內容需要登入 Cookie 才能讀取"

        target_url = PostManager._extract_facebook_target_url(target_url) or target_url
        resp = PostManager._fetch_response(
            target_url,
            headers=PostManager.FB_HEADERS,
            timeout=12,
            cookies=fb_cookies if fb_cookies else None,
        )

        final_url = str(getattr(resp, "url", "") or target_url) if resp is not None else target_url
        http_status = int(getattr(resp, "status_code", 0) or 0) if resp is not None else 0
        html_content = resp.text if resp is not None and getattr(resp, "ok", False) else ""
        canonical_url = PostManager._extract_facebook_target_url(final_url) or target_url
        login_blocked = http_status >= 400 or PostManager._is_facebook_login_wall(final_url, html_content)

        # A login redirect may still contain a usable story.php target in next=...
        if login_blocked and canonical_url and canonical_url != target_url:
            resp = PostManager._fetch_response(
                canonical_url,
                headers=PostManager.FB_HEADERS,
                timeout=12,
                cookies=fb_cookies if fb_cookies else None,
            )
            if resp is not None:
                final_url = str(getattr(resp, "url", "") or canonical_url)
                http_status = int(getattr(resp, "status_code", 0) or 0)
                if getattr(resp, "ok", False):
                    html_content = resp.text or html_content
                login_blocked = http_status >= 400 or PostManager._is_facebook_login_wall(final_url, html_content)

        soup = BeautifulSoup(html_content, "html.parser") if html_content else None
        json_author, json_text = PostManager._extract_json_ld(soup) if soup else (None, None)
        meta_author, meta_text = PostManager._extract_meta_text(soup) if soup else ("unknown_user", "Unknown")
        dom_author, dom_text = PostManager._extract_facebook_author_and_text(soup) if soup else ("unknown_user", "")

        author = json_author or meta_author or dom_author or "unknown_user"
        text = ""
        if json_text and json_text.lower() not in {"unknown", "none", ""}:
            text = json_text
        elif dom_text:
            text = dom_text
        elif meta_text and meta_text.lower() not in {"unknown", "facebook"}:
            text = meta_text

        # Public FB group permalink pages often expose rich OG text even when other DOM is sparse.
        # If we already have substantive text, do not force a login-required result.
        if text and PostManager._looks_like_facebook_noise(text):
            text = ""
            login_blocked = True
        elif text and PostManager._looks_like_facebook_content(text):
            login_blocked = False

        if text and not login_blocked:
            text = PostManager._augment_facebook_text_with_external_links(text)

        if (login_blocked or not text) and not fb_cookies:
            mobile_url, mobile_html = PostManager._fetch_facebook_mobile_html(canonical_url)
            if mobile_html:
                mobile_soup = BeautifulSoup(mobile_html, "html.parser")
                mobile_author, mobile_text = PostManager._extract_facebook_author_and_text(mobile_soup)
                mobile_meta_author, mobile_meta_text = PostManager._extract_meta_text(mobile_soup)
                if mobile_text and not PostManager._looks_like_facebook_noise(mobile_text):
                    author = mobile_author if mobile_author != "unknown_user" else (mobile_meta_author or author)
                    text = mobile_text
                    login_blocked = False
                elif mobile_meta_text and PostManager._looks_like_facebook_content(mobile_meta_text):
                    author = mobile_meta_author or author
                    text = mobile_meta_text
                    login_blocked = False

        use_selenium = os.getenv("POST_CRAWL_USE_SELENIUM", "0") == "1"
        if (login_blocked or not text) and use_selenium:
            selenium_html = PostManager._fetch_html_with_selenium(canonical_url, cookies=fb_cookies if fb_cookies else None)
            if selenium_html:
                selenium_soup = BeautifulSoup(selenium_html, "html.parser")
                login_blocked = PostManager._is_facebook_login_wall(canonical_url, selenium_html)
                dom_author, dom_text = PostManager._extract_facebook_author_and_text(selenium_soup)
                meta_author, meta_text = PostManager._extract_meta_text(selenium_soup)
                if author == "unknown_user" and dom_author != "unknown_user":
                    author = dom_author
                elif author == "unknown_user" and meta_author != "unknown_user":
                    author = meta_author
                if dom_text:
                    text = dom_text
                elif not text and meta_text and meta_text.lower() not in {"unknown", "facebook"}:
                    text = meta_text

        if text and PostManager._looks_like_facebook_noise(text):
            text = ""
            login_blocked = True
        elif text and PostManager._looks_like_facebook_content(text):
            login_blocked = False

        if login_blocked and not text:
            return "facebook_login_required", f"Facebook 內容需要登入後才能讀取。目標頁面：{canonical_url}"

        if not text:
            return PostManager._generic_post(canonical_url)

        return author or "unknown_user", text

    @staticmethod
    def getTkPost(url):
        try:
            oembed_url = f"https://www.tiktok.com/oembed?url={quote(url, safe=':/?=&')}"
            resp = requests.get(oembed_url, headers=PostManager.COMMON_HEADERS, timeout=8)
            if resp.ok and "application/json" in resp.headers.get("Content-Type", ""):
                payload = resp.json()
                author = str(payload.get("author_name", "unknown_user")).strip() or "unknown_user"
                text = str(payload.get("title", "")).strip()
                if text:
                    return author, text
        except (requests.RequestException, ValueError) as err:
            print(f"tiktok oembed error: {err}")
        return PostManager._generic_post(url)

    @staticmethod
    def _resolve_redirect_url(url):
        try:
            resp = requests.get(url, headers=PostManager.COMMON_HEADERS, timeout=10, allow_redirects=True)
            if resp.url:
                return resp.url
        except requests.RequestException as err:
            print(f"redirect resolve error: {err}")
        return url

    @staticmethod
    def _fetch_response(url, headers=None, timeout=10, cookies=None, allow_redirects=True):
        try:
            return requests.get(
                url,
                headers=headers or PostManager.COMMON_HEADERS,
                timeout=timeout,
                cookies=cookies,
                allow_redirects=allow_redirects,
            )
        except requests.RequestException as err:
            print(f"requests fetch error: {err}")
            return None

    @staticmethod
    def _fetch_html_with_selenium(url, cookies=None):
        html_content = ""
        opt = webdriver.ChromeOptions()
        opt.add_argument("--no-sandbox")
        opt.add_argument("--disable-dev-shm-usage")
        opt.add_argument("--disable-gpu")
        opt.add_argument("--headless")
        try:
            with webdriver.Chrome(options=opt) as browser:
                browser.set_page_load_timeout(12)
                if cookies:
                    try:
                        browser.get("https://www.facebook.com/")
                        for name, value in (cookies or {}).items():
                            if not str(name).strip():
                                continue
                            browser.add_cookie({
                                "name": str(name),
                                "value": str(value),
                                "domain": ".facebook.com",
                                "path": "/",
                            })
                    except Exception as err:
                        print(f"webdriver cookie inject error: {err}")
                try:
                    browser.get(url)
                except TimeoutException:
                    browser.execute_script("window.stop();")
                try:
                    WebDriverWait(browser, 5).until(
                        lambda drv: drv.execute_script("return document.readyState") in {"interactive", "complete"}
                    )
                except Exception:
                    pass
                PostManager._dismiss_facebook_modal(browser)
                PostManager._scroll_facebook_page(browser, rounds=2)
                time.sleep(2)
                html_content = browser.page_source
        except WebDriverException as err:
            print(f"webdriver error: {err}")
        return html_content

    @staticmethod
    def _dismiss_facebook_modal(browser):
        selectors = [
            "[aria-label='Close']",
            "[aria-label='關閉']",
            "[aria-label='关闭']",
            "div[role='dialog'] [role='button']",
        ]
        for selector in selectors:
            try:
                nodes = browser.find_elements(By.CSS_SELECTOR, selector)
            except Exception:
                nodes = []
            for node in nodes[:4]:
                try:
                    label = (node.get_attribute("aria-label") or node.text or "").strip().lower()
                    if selector.endswith("[role='button']") and not any(k in label for k in {"close", "關閉", "关闭", "not now", "稍後"}):
                        continue
                    browser.execute_script("arguments[0].click();", node)
                    time.sleep(0.6)
                    return
                except Exception:
                    continue

    @staticmethod
    def _scroll_facebook_page(browser, rounds=2):
        for _ in range(max(0, int(rounds or 0))):
            try:
                browser.execute_script("window.scrollTo(0, document.body.scrollHeight * 0.7);")
                time.sleep(1.2)
            except Exception:
                break

    @staticmethod
    def _to_facebook_mobile_variant(url, variant="mbasic"):
        try:
            parsed = urlparse(str(url or "").strip())
        except Exception:
            return ""
        host = (parsed.netloc or "").lower()
        if "facebook.com" not in host:
            return ""
        mobile_host = "mbasic.facebook.com" if variant == "mbasic" else "m.facebook.com"
        return parsed._replace(netloc=mobile_host).geturl()

    @staticmethod
    def _fetch_facebook_mobile_html(url):
        for variant in ("mbasic", "m"):
            mobile_url = PostManager._to_facebook_mobile_variant(url, variant=variant)
            if not mobile_url:
                continue
            resp = PostManager._fetch_response(
                mobile_url,
                headers=PostManager.FB_HEADERS,
                timeout=12,
                cookies=None,
            )
            if resp is None or not getattr(resp, "ok", False):
                continue
            final_url = str(getattr(resp, "url", "") or mobile_url)
            html_content = resp.text or ""
            if PostManager._is_facebook_login_wall(final_url, html_content):
                continue
            if html_content:
                return final_url, html_content
        return "", ""

    @staticmethod
    def _extract_facebook_target_url(url):
        try:
            parsed = urlparse(str(url or "").strip())
        except Exception:
            return ""

        host = (parsed.netloc or "").lower()
        path = parsed.path or ""
        if "facebook.com" not in host:
            return ""

        if "/login/" not in path:
            return str(url or "").strip()

        qs = parse_qs(parsed.query or "")
        next_values = qs.get("next") or []
        if not next_values:
            return ""

        next_url = unquote(str(next_values[0]).strip())
        if next_url.startswith("/"):
            next_url = f"https://www.facebook.com{next_url}"
        return next_url if "facebook.com/" in next_url else ""

    @staticmethod
    def _extract_youtube_video_id(url):
        raw_url = str(url or "").strip()
        if not raw_url:
            return ""

        try:
            parsed = urlparse(raw_url)
        except Exception:
            return ""

        host = (parsed.netloc or "").lower()
        path = (parsed.path or "").strip("/")
        if not host:
            return ""

        if host in {"youtu.be", "www.youtu.be"}:
            return path.split("/")[0].strip()

        if "youtube.com" not in host and "youtube-nocookie.com" not in host:
            return ""

        if path == "watch":
            values = parse_qs(parsed.query or "").get("v") or []
            return str(values[0]).strip() if values else ""

        for prefix in ("shorts/", "embed/", "live/", "v/"):
            if path.startswith(prefix):
                return path[len(prefix):].split("/")[0].strip()

        parts = [part for part in path.split("/") if part]
        if len(parts) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{6,}", parts[0]):
            return parts[0].strip()
        return ""

    @staticmethod
    def _fetch_youtube_oembed(url):
        try:
            oembed_url = f"https://www.youtube.com/oembed?url={quote(url, safe=':/?=&')}&format=json"
            resp = requests.get(oembed_url, headers=PostManager.COMMON_HEADERS, timeout=8)
            if resp.ok and "application/json" in resp.headers.get("Content-Type", ""):
                payload = resp.json()
                author = str(payload.get("author_name", "unknown_user")).strip() or "unknown_user"
                title = str(payload.get("title", "")).strip()
                return author, title
        except (requests.RequestException, ValueError) as err:
            print(f"youtube oembed error: {err}")
        return "unknown_user", ""

    @staticmethod
    def _build_youtube_proxy_config():
        if GenericProxyConfig is None:
            return None

        direct_proxy = str(os.getenv("YOUTUBE_TRANSCRIPT_PROXY_URL", "")).strip()
        if direct_proxy:
            return GenericProxyConfig(http_url=direct_proxy, https_url=direct_proxy)

        http_proxy = str(os.getenv("YOUTUBE_TRANSCRIPT_HTTP_PROXY", "") or os.getenv("HTTP_PROXY", "")).strip()
        https_proxy = str(os.getenv("YOUTUBE_TRANSCRIPT_HTTPS_PROXY", "") or os.getenv("HTTPS_PROXY", "")).strip()

        if not http_proxy and https_proxy:
            http_proxy = https_proxy
        if not https_proxy and http_proxy:
            https_proxy = http_proxy
        if not http_proxy and not https_proxy:
            return None
        return GenericProxyConfig(http_url=http_proxy or None, https_url=https_proxy or None)

    @staticmethod
    def _is_youtube_ip_blocked_error(err):
        if RequestBlocked is not None and isinstance(err, RequestBlocked):
            return True
        if IpBlocked is not None and isinstance(err, IpBlocked):
            return True
        err_text = str(err or "")
        return "RequestBlocked" in err_text or "IpBlocked" in err_text or "YouTube is blocking requests from your IP" in err_text

    @staticmethod
    def _fetch_youtube_transcript_text(video_id):
        if not video_id or YouTubeTranscriptApi is None:
            return ""
        proxy_config = PostManager._build_youtube_proxy_config()
        try:
            transcript = YouTubeTranscriptApi(proxy_config=proxy_config).fetch(
                video_id,
                languages=["zh-TW", "zh-Hant", "zh-CN", "zh-Hans", "en"],
            )
            lines = []
            for item in transcript:
                text = ""
                if hasattr(item, "get"):
                    text = str(item.get("text", "")).strip()
                elif hasattr(item, "text"):
                    text = str(getattr(item, "text", "")).strip()
                if text:
                    lines.append(text)
            merged = " ".join(lines)
            merged = re.sub(r"\s+", " ", merged).strip()
            return merged[:6000]
        except Exception as err:
            if PostManager._is_youtube_ip_blocked_error(err):
                proxy_enabled = bool(proxy_config)
                print(
                    "youtube transcript blocked by IP"
                    f" (video_id={video_id}, proxy_enabled={proxy_enabled}). {err}"
                )
            else:
                print(f"youtube transcript error (video_id={video_id}): {err}")
            return ""

    @staticmethod
    def _is_facebook_login_wall(url="", html_content=""):
        url_text = str(url or "").lower()
        if "facebook.com/login/" in url_text:
            return True
        html_lower = str(html_content or "").lower()
        if not html_lower:
            return False
        return (
            'id="loginform"' in html_lower
            or 'name="login"' in html_lower
            or 'action="/login/' in html_lower
            or "<title>facebook</title>" in html_lower and "log into facebook" in html_lower
            or "create new account" in html_lower and "facebook lite" in html_lower
            or "<title>error</title>" in html_lower and "sorry, something went wrong" in html_lower
        )

    @staticmethod
    def _extract_facebook_author_and_text(soup, max_len=6000):
        if not soup:
            return "unknown_user", ""

        author = "unknown_user"
        title = soup.find("title")
        title_text = title.get_text(" ", strip=True) if title else ""
        if title_text and title_text.lower() not in {"facebook", "登入 facebook", "log into facebook"}:
            author = title_text.split("|", 1)[0].strip()

        candidates = []
        selectors = [
            "div[role='main'] div[dir='auto']",
            "div[data-ad-preview='message']",
            "div[data-ad-comet-preview='message']",
            "span[dir='auto']",
        ]
        for selector in selectors:
            for node in soup.select(selector):
                txt = node.get_text(" ", strip=True)
                if txt and len(txt) >= 2:
                    candidates.append(txt)
            if candidates:
                break

        cleaned = []
        seen = set()
        noise = {
            "facebook",
            "facebook facebook",
            "登入",
            "login",
            "log in",
            "sign up",
            "查看更多",
            "顯示更多",
            "like",
            "comment",
            "share",
            "english (us)",
            "中文(简体)",
            "日本語",
            "한국어",
            "français (france)",
            "bahasa indonesia",
            "polski",
            "more languages…",
            "messenger",
            "facebook lite",
            "video",
            "meta pay",
            "meta store",
            "meta quest",
            "ray-ban meta",
            "meta ai",
            "instagram",
            "threads",
            "privacy policy",
            "privacy center",
            "about",
            "create ad",
            "create page",
            "developers",
            "careers",
            "cookies",
            "ad choices",
            "terms",
            "help",
            "contact uploading & non-users",
            "meta © 2026",
        }
        for txt in candidates:
            normalized = re.sub(r"\s+", " ", txt).strip()
            if not normalized or len(normalized) == 1:
                continue
            if normalized.lower() in noise:
                continue
            if normalized in seen:
                continue
            seen.add(normalized)
            cleaned.append(normalized)

        if not cleaned:
            return author, ""

        text = "\n".join(cleaned[:40]).strip()
        return author, text[:max_len]

    @staticmethod
    def _looks_like_facebook_content(text):
        normalized = re.sub(r"\s+", " ", str(text or "")).strip()
        if len(normalized) < 20:
            return False
        low = normalized.lower()
        noise_markers = [
            "facebook lite",
            "create new account",
            "log into facebook",
            "messenger",
            "more languages",
            "privacy policy",
            "meta pay",
        ]
        if any(marker in low for marker in noise_markers):
            return False
        positive_markers = [
            "地址",
            "電話",
            "營業",
            "便當",
            "牛肉麵",
            "餐",
            "店",
            "號",
            "路",
        ]
        has_cjk = bool(re.search(r"[\u4e00-\u9fff]", normalized))
        return has_cjk or any(marker in normalized for marker in positive_markers)

    @staticmethod
    def _looks_like_facebook_noise(text):
        normalized = re.sub(r"\s+", " ", str(text or "")).strip()
        if not normalized:
            return True
        low = normalized.lower()
        if low in {
            "到 facebook 上查看貼文、相片和更多內容。",
            "到 facebook 上查看貼文、相片和更多內容",
            "see more on facebook",
        }:
            return True
        markers = [
            "facebook lite",
            "create new account",
            "log into facebook",
            "see more on facebook",
            "messenger",
            "more languages",
            "privacy policy",
            "privacy center",
            "meta pay",
            "meta store",
            "meta quest",
            "meta ai",
            "threads",
            "cookies",
            "terms",
            "help",
            "中文(台灣)",
            "更多語言",
            "到 facebook 上查看貼文、相片和更多內容",
            "註冊",
            "影片",
            "隱私中心",
            "刊登廣告",
            "建立粉絲專頁",
            "開發人員",
            "工作機會",
            "服務條款",
            "使用說明",
            "聯絡人上傳和非用戶",
        ]
        hit_count = sum(1 for marker in markers if marker.lower() in low)
        return hit_count >= 3

    @staticmethod
    def _extract_external_urls(text, limit=3):
        urls = []
        for match in re.finditer(r"https?://[^\s<>\"]+", str(text or "")):
            url = str(match.group(0)).strip().rstrip(".,;)]>")
            if "facebook.com" in url or "fb.watch" in url:
                continue
            if url in urls:
                continue
            urls.append(url)
            if len(urls) >= max(1, int(limit or 1)):
                break
        return urls

    @staticmethod
    def _extract_address_phone_from_text(text):
        raw = str(text or "")
        compact = re.sub(r"[ \t]+", " ", raw)

        phone = ""
        address = ""

        phone_patterns = [
            r"(?:電話|電話：|電話\s*|Tel[:：]?)\s*([0-9()\-\s]{8,20})",
        ]
        for pattern in phone_patterns:
            m = re.search(pattern, compact, flags=re.IGNORECASE)
            if m:
                phone = re.sub(r"\s+", " ", m.group(1)).strip()
                break

        address_patterns = [
            r"(?:住址|地址)[\s：:]*([^\n\r]{6,80})",
        ]
        for pattern in address_patterns:
            m = re.search(pattern, compact, flags=re.IGNORECASE)
            if m:
                address = m.group(1).strip(" ：:;,.")
                break

        return address, phone

    @staticmethod
    def _augment_facebook_text_with_external_links(base_text):
        text = str(base_text or "").strip()
        if not text:
            return text
        urls = PostManager._extract_external_urls(text, limit=2)
        if not urls:
            return text

        extras = []
        for url in urls:
            try:
                ext_author, ext_text = PostManager._generic_post(url)
            except Exception as err:
                print(f"facebook external article enrich error: {err}")
                continue
            ext_text = str(ext_text or "").strip()
            if not ext_text or ext_text.lower() in {"unknown", "none"}:
                continue
            address, phone = PostManager._extract_address_phone_from_text(ext_text)
            lead_lines = []
            if address:
                lead_lines.append(f"地址：{address}")
            if phone:
                lead_lines.append(f"電話：{phone}")
            compact = re.sub(r"\n{3,}", "\n\n", ext_text).strip()
            if compact:
                block = compact[:2500]
                if lead_lines:
                    block = "\n".join(lead_lines) + "\n" + block
                extras.append(f"外連文章({url}):\n{block}")
        if not extras:
            return text
        return (text + "\n\n" + "\n\n".join(extras)).strip()

    @staticmethod
    def _extract_xhs_address_and_comment(html_content, soup):
        address = ""
        first_comment = ""

        address_patterns = [
            r'"poi"\s*:\s*\{[^{}]{0,1200}?"address"\s*:\s*"([^"\\]{4,120})"',
            r'"address"\s*:\s*"([^"\\]{4,120})"',
            r'地址[：:]\s*([^\n\r<]{4,120})',
        ]
        for pattern in address_patterns:
            m = re.search(pattern, html_content, flags=re.IGNORECASE)
            if m:
                address = m.group(1).strip()
                break

        comment_patterns = [
            r'"comments"\s*:\s*\[\s*\{[^{}]{0,2500}?"content"\s*:\s*"([^"\\]{2,300})"',
            r'"comment"\s*:\s*\{[^{}]{0,1200}?"content"\s*:\s*"([^"\\]{2,300})"',
            r'"firstComment"\s*:\s*"([^"\\]{2,300})"',
        ]
        for pattern in comment_patterns:
            m = re.search(pattern, html_content, flags=re.IGNORECASE)
            if m:
                first_comment = m.group(1).strip()
                break

        if not first_comment and soup:
            for selector in [".comment-item", "[class*='comment']"]:
                node = soup.select_one(selector)
                if node:
                    text = node.get_text(" ", strip=True)
                    if text and len(text) >= 2:
                        first_comment = text[:300]
                        break

        return address, first_comment

    @staticmethod
    def getRbPost(url):
        target_url = PostManager._resolve_redirect_url(url)
        html_content = PostManager._fetch_html(target_url)
        if not html_content:
            return PostManager._generic_post(target_url)

        soup = BeautifulSoup(html_content, "html.parser")
        json_author, json_text = PostManager._extract_json_ld(soup)
        meta_author, meta_text = PostManager._extract_meta_text(soup)

        author = json_author or meta_author or "unknown_user"
        base_text = json_text or meta_text or "Unknown"

        address, first_comment = PostManager._extract_xhs_address_and_comment(html_content, soup)
        extra_lines = []
        if address:
            extra_lines.append(f"地址標註: {address}")
        if first_comment:
            extra_lines.append(f"首則留言: {first_comment}")

        if extra_lines:
            base_text = (str(base_text).strip() + "\n" + "\n".join(extra_lines)).strip()

        return author, base_text

    @staticmethod
    def getYtPost(url):
        author, title = PostManager._fetch_youtube_oembed(url)
        video_id = PostManager._extract_youtube_video_id(url)
        transcript_text = PostManager._fetch_youtube_transcript_text(video_id)
        if transcript_text:
            merged_parts = []
            if title:
                merged_parts.append(f"影片標題: {title}")
            merged_parts.append(f"影片逐字稿: {transcript_text}")
            return author, "\n".join(merged_parts)
        if title:
            return author, title
        return PostManager._generic_post(url)

    @staticmethod
    def getGenericPost(url):
        return PostManager._generic_post(url)


            

          
#PostManager.getIgPost('https://www.instagram.com/p/C09FSduSZSU/')
#PostManager.getIgPost('https://www.instagram.com/reel/C3nCGWwBBaH/?igsh=MzNmemgwb3N1eG5v')


#PostManager.getGmap('https://maps.app.goo.gl/NuqagzmqknfwaonM7?g_st=il')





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
