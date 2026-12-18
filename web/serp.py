# -*- coding: utf-8 -*-
# 파일 역할: 네이버 검색 결과에서 상위 블로그 글을 수집하고 분석한다.
"""
지금 네이버 블로그 검색 상위 글 읽기 — "이 키워드로 1위 하려면 누구를 이겨야 하나".

키워드로 네이버 블로그 탭을 검색해 상위 10개 제목을 읽고, 위 3개는 모바일 본문까지 열어
글자 수·사진 수·첫머리를 가져온다. 글쓰기 프롬프트에 넣어 "이 글들보다 나은 글"을 쓰게 한다.
네이버 화면 구조가 바뀌면 빈 목록이 나온다(글쓰기는 그대로 된다).
"""
import html
import re
import urllib.parse
import urllib.request

UA_PC = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
UA_MO = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36"
# 블로그 아이디나 제목에 이런 말이 있으면 업체 글로 본다 (경쟁 강도 계산용)
BIZ = re.compile(r"공식|센터|스튜디오|문의|예약|official|shop|store|studio", re.I)
OURS = ""   # 내 블로그 아이디 (비워 두면 내 글 표시를 하지 않음)


# 사용자 에이전트와 함께 웹 페이지를 요청한다.
def _get(url, ua):
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    return urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")


# HTML 태그를 제거하고 문자 참조를 원래 문자로 바꾼다.
def _text(fragment):
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def _body(url):
    """모바일 본문: 글자 수(공백 제외)·사진 수·첫 문단들."""
    page = _get(url.replace("https://blog.", "https://m.blog."), UA_MO)
    paras = [p for p in (_text(x) for x in re.findall(r'<p class="se-text-paragraph[^"]*"[^>]*>(.*?)</p>', page, re.S)) if p and p != "​"]
    text = "\n".join(paras)
    return {
        "chars": len("".join(text.split())),
        "photos": len(re.findall(r"se-image-resource", page)),
        "opening": text[:600],
    }


# 키워드로 검색한 상위 블로그 결과를 정리한다.
def top_posts(keyword, detail=3):
    page = _get("https://search.naver.com/search.naver?ssc=tab.blog.all&query=" + urllib.parse.quote(keyword), UA_PC)
    found = re.findall(
        r'<a [^>]*href="(https://(?:m\.)?blog\.naver\.com/([A-Za-z0-9_-]+)/\d+)"[^>]*>\s*'
        r'<span class="sds-comps-text[^"]*headline1[^"]*"[^>]*>(.*?)</span>', page, re.S)
    posts = []
    for rank, (url, blog, title) in enumerate(found[:10], 1):
        title = _text(title)
        posts.append({"rank": rank, "blog": blog, "title": title, "url": url,
                      "biz": bool(BIZ.search(blog) or BIZ.search(title)),
                      "ours": bool(OURS) and blog == OURS})
    for p in posts[:detail]:
        try:
            p.update(_body(p["url"]))
        except Exception:  # 본문을 못 읽어도 제목 목록은 쓴다
            pass
    return posts
