#!/usr/bin/env python3
import json
import os
import re
import sys
from dataclasses import dataclass, asdict
from typing import List

import requests


@dataclass
class IgBusinessProfile:
    username: str
    full_name: str = ""
    biography: str = ""
    external_url: str = ""
    category: str = ""
    address: str = ""
    opening_hours: str = ""
    followers: int = 0
    following: int = 0
    posts: int = 0
    raw_preview: str = ""


def _extract_hours_and_address(text: str):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    hours = ""
    address = ""
    for ln in lines:
        if ("營業" in ln or "hours" in ln.lower()) and not hours:
            hours = ln
        if re.search(r"\b(No\.|Road|Rd\.|Street|St\.|District|Taipei|Taiwan)\b", ln, flags=re.I):
            address = ln
    return hours, address


def fetch_via_web_profile_info(username: str, sessionid: str = "") -> IgBusinessProfile:
    url = f"https://i.instagram.com/api/v1/users/web_profile_info/?username={username}"
    headers = {
        "User-Agent": "Mozilla/5.0",
        "x-ig-app-id": "936619743392459",
        "Referer": f"https://www.instagram.com/{username}/",
    }
    cookies = {}
    if sessionid:
        cookies["sessionid"] = sessionid

    r = requests.get(url, headers=headers, cookies=cookies, timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"web_profile_info failed: {r.status_code} {r.text[:120]}")

    data = r.json().get("data", {}).get("user", {})
    profile = IgBusinessProfile(
        username=username,
        full_name=str(data.get("full_name") or ""),
        biography=str(data.get("biography") or ""),
        external_url=str(data.get("external_url") or ""),
        category=str(data.get("category_name") or ""),
        followers=int((data.get("edge_followed_by") or {}).get("count") or 0),
        following=int((data.get("edge_follow") or {}).get("count") or 0),
        posts=int((data.get("edge_owner_to_timeline_media") or {}).get("count") or 0),
    )

    bio_bundle = "\n".join([
        profile.full_name,
        profile.biography,
        profile.external_url,
        str(data.get("business_address_json") or ""),
    ])
    h, a = _extract_hours_and_address(bio_bundle)
    profile.opening_hours = h
    profile.address = a
    profile.raw_preview = bio_bundle[:500]
    return profile


def fetch_via_page_html(username: str, sessionid: str = "") -> IgBusinessProfile:
    url = f"https://www.instagram.com/{username}/"
    headers = {"User-Agent": "Mozilla/5.0"}
    cookies = {"sessionid": sessionid} if sessionid else {}
    r = requests.get(url, headers=headers, cookies=cookies, timeout=15, allow_redirects=True)
    txt = r.text
    if "/accounts/login/" in r.url:
        raise RuntimeError("redirected to login page; requires valid IG session")

    profile = IgBusinessProfile(username=username)
    m = re.search(r'<meta property="og:description" content="([^"]+)"', txt)
    if m:
        profile.raw_preview = m.group(1)
        h, a = _extract_hours_and_address(m.group(1))
        profile.opening_hours = h
        profile.address = a
    return profile


def main():
    username = "dailybymeowvelous"
    if len(sys.argv) > 1:
        username = sys.argv[1].strip().lstrip("@").strip("/")
    sessionid = os.getenv("IG_SESSIONID", "").strip()

    errors: List[str] = []
    profile = None
    for fn in (fetch_via_web_profile_info, fetch_via_page_html):
        try:
            profile = fn(username, sessionid=sessionid)
            break
        except Exception as e:
            errors.append(f"{fn.__name__}: {e}")

    if not profile:
        print(json.dumps({"ok": False, "username": username, "errors": errors}, ensure_ascii=False, indent=2))
        sys.exit(1)

    out = asdict(profile)
    out["ok"] = True
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
