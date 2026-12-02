# -*- coding: utf-8 -*-
"""네이버 공식 API — 글쓰기 참고용 최근 뉴스 검색 (NAVER API HUB 뉴스 검색).

키는 자료/naver_api_keys.txt 에 사용자가 넣는다 (git 에 올라가지 않음).
  CLIENT_ID · CLIENT_SECRET  → NAVER API HUB Application (뉴스 검색)
키가 없으면 뉴스 없이 글을 쓴다.
"""
import datetime
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY_FILE = ROOT / "자료" / "naver_api_keys.txt"
HUB = "https://naverapihub.apigw.ntruss.com"


def keys() -> dict:
    out = {}
    if KEY_FILE.is_file():
        for line in KEY_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def _call(url: str, headers: dict):
    for wait in (2, 5, 10, None):   # 너무 자주 물으면(429) 잠깐 쉬었다 다시
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and wait:
                time.sleep(wait)
                continue
            raise RuntimeError(f"네이버 API 오류 {e.code}: {e.read().decode('utf-8', 'replace')[:200]}")


def news(query: str, count: int = 8) -> list:
    """최근 네이버 뉴스 (날짜순). 글쓰기 전에 '올해 바뀐 점'을 찾으려고 쓴다.
    기사 문장은 옮기지 않고, 숫자·일정은 원문 공고로 확인한다."""
    import html
    import re
    k = keys()
    if not k.get("CLIENT_ID"):
        raise RuntimeError("자료/naver_api_keys.txt 에 CLIENT_ID 가 없어요.")
    q = urllib.parse.urlencode({"query": query, "display": count, "sort": "date"})
    d = _call(f"{HUB}/search/v1/news?{q}", {"X-NCP-APIGW-API-KEY-ID": k["CLIENT_ID"],
                                            "X-NCP-APIGW-API-KEY": k["CLIENT_SECRET"]})
    clean = lambda s: html.unescape(re.sub(r"</?b>", "", s or "")).strip()
    out = []
    for it in d.get("items", []):
        try:
            day = datetime.datetime.strptime(it["pubDate"][:16], "%a, %d %b %Y").date().isoformat()
        except ValueError:
            day = ""
        out.append({"title": clean(it["title"]), "desc": clean(it["description"]), "date": day,
                    "link": it.get("originallink") or it.get("link", "")})
    return out
