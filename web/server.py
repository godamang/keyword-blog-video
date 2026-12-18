# -*- coding: utf-8 -*-
# 파일 역할: 브라우저 요청을 받아 원고 작성, 저장, 미디어 제작 기능에 연결하는 웹 서버다.
"""
키워드로 블로그·영상 만들기 — 로컬 서버.

키워드달력.html 을 띄우고, "이 주제로 글 쓰기"를 누르면 OpenAI API가
블로그 글을 써서 화면에 바로 보여 주고, 다 쓴 글은 content/ 에 저장합니다.
AI 호출은 automation/openai_api.py, 모델·제한 시간은 automation/config.py 에 있습니다.

    cd web
    python3 server.py --port 8080   # http://localhost:8080 (8000은 다른 프로그램이 씀)
"""
import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "web" / "키워드달력.html"
sys.path.insert(0, str(ROOT / "automation"))
import openai_api  # noqa: E402  (모든 AI 일 — OpenAI API)
import daily_marketing  # noqa: E402  (기준 문서·금칙어·작가 호출)
import media_build  # noqa: E402  (카드뉴스·영상 만들기 — 콘솔과 같은 프로그램)
import openai_images  # noqa: E402  (블로그 썸네일과 유튜브 썸네일을 같이 그린다)
import serp  # noqa: E402  (같은 web/ 폴더)
import naver_api  # noqa: E402  (글쓰기 참고용 네이버 뉴스)

# 페이지 겉틀 ([hidden] 규칙이 없으면 숨김 버튼이 보인다).
SHELL_HEAD = ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
              '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
              '<style>body{margin:0}img{max-width:100%}[hidden]{display:none!important}</style>'
              '</head><body>')
SHELL_TAIL = '</body></html>'

def read_doc(rel: str) -> str:
    """기준 문서 하나. 없으면 빈 글 (기준 문서는 docs/블로그_SEO_기준.md 하나만 둔다)."""
    try:
        return (ROOT / rel).read_text(encoding="utf-8")
    except OSError:
        return ""


def docs_script() -> str:
    """화면이 쓰는 숫자·금칙어를 <script>window.CFG = {...}</script>로. config.py 한 곳에서 읽는다
    (화면에 따로 적어 두면 한쪽만 바뀌어 어긋난다). 기준 문서는 서버가 시스템 지시로 붙인다(write_draft)."""
    cfg = daily_marketing.config
    nums = {"fitMin": cfg.BODY_LEN_MIN, "fitMax": cfg.BODY_LEN_MAX, "banned": list(cfg.BANNED_WORDS)}
    return "<script>window.CFG = " + json.dumps(nums, ensure_ascii=False).replace("</", "<\\/") + ";</script>"


# HTTP GET과 POST 요청을 처리하는 서버 클래스다.
class Handler(BaseHTTPRequestHandler):
    # HTTP 요청 기록을 시간과 함께 출력한다.
    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    # 문자열을 UTF-8로 인코딩해 HTTP 응답으로 보낸다.
    def send_text(self, code, text, ctype="text/plain; charset=utf-8"):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # 파이썬 데이터를 JSON 응답으로 변환한다.
    def send_json(self, data):
        self.send_text(200, json.dumps(data, ensure_ascii=False), "application/json; charset=utf-8")

    # HTTP 요청 본문을 읽고 JSON 데이터로 변환한다.
    def read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    # 화면, 파일, 조회 API 요청을 주소에 따라 처리한다.
    def do_GET(self):
        if self.path in ("/", "/index.html", "/new"):   # /new: 예전 미리보기 주소 (같은 화면)
            # 매번 파일을 읽어서, 페이지를 고치면 서버를 다시 켜지 않고 새로고침만 하면 된다.
            self.send_text(200, SHELL_HEAD + docs_script() + PAGE.read_text(encoding="utf-8") + SHELL_TAIL,
                           "text/html; charset=utf-8")
        elif self.path == "/api/status":
            self.send_json({"ai": openai_api.available()})
        elif self.path.startswith("/api/serp?"):
            # 이 키워드의 지금 네이버 블로그 상위 글 (실패해도 빈 목록 — 글쓰기는 그대로)
            kw = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("q") or [""])[0].strip()
            try:
                self.send_json({"posts": serp.top_posts(kw) if kw else []})
            except Exception as e:
                self.send_json({"posts": [], "error": str(e)})
        elif self.path == "/api/drafts":
            self.send_json({"drafts": pending_drafts()})
        elif self.path.startswith("/api/news?"):
            # 메인 키워드의 최근 네이버 뉴스 (실패해도 빈 목록 — 글쓰기는 그대로)
            kw = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("q") or [""])[0].strip()
            try:
                self.send_json({"news": naver_api.news(kw) if kw else []})
            except Exception as e:
                self.send_json({"news": [], "error": str(e)})
        elif self.path == "/api/media":
            self.send_json({"folders": media_folders()})
        elif self.path.startswith("/api/thumb?"):
            name = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("folder") or [""])[0]
            folder = media_dir(name)
            if not folder or not (folder / "원고.md").is_file():
                self.send_text(404, "카드뉴스 폴더(원고.md)가 없어요.")
            else:
                self.send_json(media_build.thumb_info(folder))
        elif self.path.startswith("/api/script?"):
            name = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("folder") or [""])[0]
            folder = media_dir(name)
            if not folder or not (folder / "원고.md").is_file():
                self.send_text(404, "카드뉴스 폴더(원고.md)가 없어요.")
            else:
                self.send_json(media_build.script_text(folder))
        elif self.path.startswith("/media/"):
            self.send_media()
        elif self.path.startswith("/thumbs/"):
            self.send_media("/thumbs/", ROOT / "content" / "블로그썸네일")
        elif self.path.startswith("/ytthumbs/"):
            self.send_media("/ytthumbs/", openai_images.PRE_DIR)
        elif self.path.startswith("/api/photos"):
            self.photo_list()
        elif self.path.startswith("/photo-preview/"):
            self.photo_preview()
        elif self.path.startswith("/api/draft?"):
            name = (urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("f") or [""])[0]
            d = read_draft(name)
            if d is None:
                self.send_text(404, "없는 글이에요.")
            else:
                self.send_json(d)
        else:
            self.send_text(404, "없는 주소예요.")

    # 원고 작성, 저장, 수정, 제작 등 요청을 주소에 따라 처리한다.
    def do_POST(self):
        if self.path == "/api/insta-post":
            # 인스타에 카드뉴스·릴스 올리기 — 사용자가 화면에서 확인하고 누를 때만
            data = self.read_json()
            folder = media_dir(data.get("folder") or "")
            kind = data.get("kind")
            if not folder or not (folder / "원고.md").is_file() or kind not in ("cards", "reels"):
                self.send_text(400, "폴더나 올릴 것이 잘못됐어요.")
            elif media_build.building(folder):
                self.send_text(409, "지금 이 폴더로 다른 작업 중이에요. 끝난 뒤에 다시 눌러 주세요.")
            else:
                self.stream_cmd([sys.executable, "-u", str(ROOT / "automation" / "instagram_post.py"), str(folder), "--" + kind]
                                + (["--again"] if data.get("again") else []))
        elif self.path == "/api/write":
            self.write_draft()
        elif self.path == "/api/save":
            self.save_final()
        elif self.path == "/api/thumb":
            # 사용자와 정한 썸네일 글자를 원고.md 에 적는다 (그리기는 /api/media-build 의 thumb 단계)
            data = self.read_json()
            folder = media_dir(data.get("folder") or "")
            parts = [(data.get(k) or "").strip() for k in ("tag", "line1", "line2")]
            if not folder or not (folder / "원고.md").is_file() or not all(parts) or any("/" in x for x in parts):
                self.send_text(400, "썸네일 글자 세 칸을 모두 채워 주세요 ('/'는 쓸 수 없어요).")
            elif media_build.building(folder):   # 만드는 중에 원고·확인 상태가 바뀌지 않게
                self.send_text(409, "지금 이 폴더로 카드뉴스·영상을 만드는 중이에요. 끝난 뒤에 다시 눌러 주세요.")
            else:
                media_build.set_thumb(folder, *parts)
                self.send_json({"ok": True})
        elif self.path == "/api/script-save":
            # 사용자가 고친 유튜브 대본·릴스(카드뉴스) 문장 저장
            data = self.read_json()
            folder = media_dir(data.get("folder") or "")
            if folder and media_build.building(folder):   # 만드는 중에 원고·사진이 바뀌지 않게
                self.send_text(409, "지금 이 폴더로 카드뉴스·영상을 만드는 중이에요. 끝난 뒤에 고쳐 주세요.")
                return
            if not folder or not (folder / "원고.md").is_file():
                self.send_text(400, "카드뉴스 폴더(원고.md)가 없어요.")
            else:
                script, reels, cards = data.get("script") or "", data.get("reels") or "", data.get("cards") or ""
                banned = daily_marketing.banned_found(script + "\n" + reels + "\n" + cards)
                if banned:   # 금칙어가 든 원고는 파일에 쓰지 않는다 — 고친 글은 화면에 그대로
                    self.send_text(400, "금칙어가 있어 저장하지 않았어요: " + ", ".join(banned) + " — 고친 뒤 다시 저장해 주세요.")
                    return
                reset = media_build.save_script(folder, script, reels, cards)
                self.send_json({"ok": True, "pics_reset": reset, "banned": daily_marketing.banned_found(script + "\n" + reels + "\n" + cards),
                                "card_bad": media_build.card_problems((folder / "원고.md").read_text(encoding="utf-8"))})
        elif self.path == "/api/photos":
            # 카드에 넣을 실제 사진: 다시 고르기(OpenAI, 1~3분) / 사진 없이 진행
            data = self.read_json()
            folder = media_dir(data.get("folder") or "")
            if folder and media_build.building(folder):   # 만드는 중에 원고·사진이 바뀌지 않게
                self.send_text(409, "지금 이 폴더로 카드뉴스·영상을 만드는 중이에요. 끝난 뒤에 고쳐 주세요.")
                return
            if not folder or not (folder / "원고.md").is_file() or data.get("action") not in ("redo", "none"):
                self.send_text(400, "폴더나 고른 일이 잘못됐어요.")
            elif data["action"] == "none":
                media_build.no_photos(folder)
                self.send_json({"ok": True, "count": 0})
            else:
                if media_build.redo_photos(folder):
                    self.send_json({"ok": True, "count": media_build.photo_count(folder)})
                else:   # 실패를 성공처럼 보이지 않게
                    empty = not media_build.photo_pool((folder / "원고.md").read_text(encoding="utf-8"))
                    self.send_text(400, "자료/이미지/카드뉴스용/ 폴더에 쓸 사진이 없어요. 사진을 넣거나 '사진 없이 진행'을 눌러 주세요." if empty
                                   else "OpenAI가 사진을 고르지 못했어요. 다시 누르거나 '사진 없이 진행'을 눌러 주세요.")
        elif self.path == "/api/approve-pics":
            # 사용자가 AI 그림을 보고 확인 → 영상·카드뉴스·릴스 만들기 허용
            folder = media_dir(self.read_json().get("folder") or "")
            if not folder or not (folder / "원고.md").is_file():
                self.send_text(400, "카드뉴스 폴더(원고.md)가 없어요.")
            elif media_build.building(folder):   # 만드는 중에 원고·확인 상태가 바뀌지 않게
                self.send_text(409, "지금 이 폴더로 카드뉴스·영상을 만드는 중이에요. 끝난 뒤에 다시 눌러 주세요.")
            elif not media_build.header((folder / "원고.md").read_text(encoding="utf-8"), "사용자 확인"):
                # 원고 확인 → 그림 확인 순서를 서버에서도 지킨다
                self.send_text(400, "원고 확인 전이에요. 대본·카드 원고를 읽고 '확인했어요'를 먼저 눌러 주세요.")
            elif not (folder / daily_marketing.config.WORK_DIR).is_dir() or not any((folder / daily_marketing.config.WORK_DIR).glob("유튜브_*.png")):
                self.send_text(400, "아직 그린 그림이 없어요. 먼저 그림을 만들어 주세요.")
            elif media_build.photos_needed(folder):   # 사진이 모자라면 사용자가 정한 뒤에
                self.send_text(400, media_build.photos_needed(folder))
            elif media_build.pics_to_redo(folder):
                # 빠지거나 겹친 그림이 있으면 확인하지 않는다
                left = media_build.pics_to_redo(folder)
                self.send_text(400, f"아직 못 그린 그림이 {len(left)}장 있어요({', '.join(left)}). "
                                    "'OpenAI가 못 그린 그림 다시 그리기'를 누른 뒤 확인해 주세요.")
            else:
                media_build.approve(folder, "그림 확인")
                self.send_json({"ok": True})
        elif self.path == "/api/approve":
            # 사용자가 대본·카드 원고를 읽고 확인 → 그림·영상 만들기 허용
            folder = media_dir(self.read_json().get("folder") or "")
            if not folder or not (folder / "원고.md").is_file():
                self.send_text(400, "카드뉴스 폴더(원고.md)가 없어요.")
            elif media_build.building(folder):   # 만드는 중에 원고·확인 상태가 바뀌지 않게
                self.send_text(409, "지금 이 폴더로 카드뉴스·영상을 만드는 중이에요. 끝난 뒤에 다시 눌러 주세요.")
            else:
                bad = media_build.approve_problems(folder)
                if bad:   # 원고 모양이 깨졌거나 금칙어가 있으면 확인 전에 막는다
                    self.send_text(400, "원고를 먼저 고쳐 주세요: " + " / ".join(bad))
                else:
                    media_build.approve(folder)
                    self.send_json({"ok": True})
        elif self.path == "/api/save-edit":
            # 사용자가 웹에서 고친 본문을 저장된 글 파일에 반영
            data = self.read_json()
            f = _safe(data.get("file") or "")
            body = (data.get("body") or "").strip()
            t = f.read_text(encoding="utf-8") if f else ""
            if not f or not body or daily_marketing.BODY_START not in t:
                self.send_text(400, "고칠 글을 찾지 못했어요.")
            elif daily_marketing.banned_found(body):   # 사용자가 고친 글도 금칙어는 무조건 막는다
                self.send_text(400, "금칙어가 있어 저장하지 않았어요: " + ", ".join(daily_marketing.banned_found(body)) + " — 고친 뒤 다시 저장해 주세요. (고친 글은 화면에 그대로 있어요)")
            else:
                daily_marketing.config.keep_draft(f)   # 처음 초안을 남겨 사용자가 고친 것과 비교한다
                head, rest = t.split(daily_marketing.BODY_START, 1)
                tail = rest.split(daily_marketing.BODY_END, 1)[1]
                import datetime
                if "- 사용자 수정:" not in head:
                    head = head.replace("- 게시 전 사용자 확인 필요", f"- 사용자 수정: {datetime.date.today().isoformat()} (웹에서 본문 고침)\n- 게시 전 사용자 확인 필요", 1)
                # 저장하면 사용자가 고친 그 글만 남긴다: 작가 메모(근거 모음·확인 필요·셀프 체크)는 지우고
                # 해시태그만 둔다
                tags = re.search(r"^## 추천 해시태그\s*\n(.*?)(?=^## |\Z)", tail, re.M | re.S)
                tail = "\n\n## 추천 해시태그\n\n" + tags.group(1).strip() + "\n" if tags else "\n"
                f.write_text(f"{head}{daily_marketing.BODY_START}\n{body}\n{daily_marketing.BODY_END}{tail}", encoding="utf-8")
                self.send_json({"ok": True})
        elif self.path == "/api/blog-thumb-ideas":
            self.blog_thumb_ideas()
        elif self.path == "/api/thumb-ask":
            self.thumb_ask()
        elif self.path == "/api/chat":
            self.chat()
        elif self.path == "/api/thumb-stop":
            # 썸네일 만들기 멈추기
            self.send_json({"stopped": openai_images.stop_all()})
        elif self.path == "/api/blog-thumb":
            self.blog_thumb()
        elif self.path == "/api/open-folder":
            self.send_json(open_folder(self.read_json().get("path") or ""))
        elif self.path == "/api/video-script":
            self.video_script()
        elif self.path in ("/api/card-rewrite", "/api/script-rewrite", "/api/reels-caption"):
            # 따로 다시 쓰기
            # card-rewrite: 지금 대본으로 카드 글·릴스만 / script-rewrite: 블로그 글로 유튜브 대본만 / reels-caption: 릴스 소개글만
            folder = media_dir(self.read_json().get("folder") or "")
            if not folder or not (folder / "원고.md").is_file():
                self.send_text(400, "카드뉴스 폴더(원고.md)가 없어요.")
            elif media_build.building(folder):   # 만드는 중에 원고·확인 상태가 바뀌지 않게
                self.send_text(409, "지금 이 폴더로 카드뉴스·영상을 만드는 중이에요. 끝난 뒤에 다시 눌러 주세요.")
            elif not openai_api.available():
                self.send_text(500, openai_api.NOT_FOUND)
            else:
                flag = {"/api/card-rewrite": "--cards", "/api/script-rewrite": "--script", "/api/reels-caption": "--reels-caption"}[self.path]
                self.stream_cmd([sys.executable, "-u", str(ROOT / "automation" / "video_script.py"), flag, folder.name])
        elif self.path == "/api/media-build":
            self.media_build()
        else:
            self.send_text(404, "없는 주소예요.")

    def write_draft(self):
        """OpenAI가 쓰는 대로 조금씩 보낸다. HTTP/1.0이라 길이 표시 없이 흘려보내고, 다 쓰면 연결을 닫는다."""
        if not openai_api.available():
            self.send_text(500, openai_api.NOT_FOUND)
            return
        data = self.read_json()
        prompt = (data.get("prompt") or "").strip()
        research = bool(data.get("research"))   # 블로그 제목·본문: 인터넷 자료를 찾으며 쓴다 (콘솔 작가와 같게)
        # 기준 문서는 화면이 보내지 않고 서버가 시스템 지시로 붙인다
        system = daily_marketing.doc_bundle() if data.get("docs") else None
        if not prompt:
            self.send_text(400, "주제가 비어 있어요.")
            return
        if research:   # 블로그 글을 쓸 때는 최근 글을 보여 주고 반복하지 않게 한다
            prompt += recent_posts_block()

        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        sent = False
        try:
            for delta in openai_api.stream(prompt, research=research, system=system):
                self.wfile.write(delta.encode("utf-8"))
                self.wfile.flush()
                sent = True
        except RuntimeError as e:
            self.wfile.write((("\n\n" if sent else "") + f"[오류] {e}").encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError):
            print("  → 브라우저에서 멈췄어요.")

    def blog_thumb_ideas(self):
        """블로그 제목으로 썸네일 제목 5개 → 사용자가 하나를 고르면 그것만 OpenAI가 그린다."""
        data = self.read_json()
        title = (data.get("title") or "").strip()
        if not title:
            self.send_text(400, "블로그 제목이 없어요.")
            return
        std = read_doc("docs/블로그_썸네일_기준.md")
        # 위 키워드 첫 줄 = 키워드 칸의 첫 키워드(대표 키워드). 이 첫 줄이 유튜브 노란 띠가 된다.
        region = (data.get("kw") or "").split(",")[0].strip()
        # 블로그·유튜브 썸네일 제목이 하나라서 유튜브 썸네일 후킹 원리도 같이 지킨다
        hook = read_doc("docs/유튜브썸네일.md").split("## 6.", 1)[0]
        yt = read_doc("docs/유튜브_기준.md")
        rule = re.search(r"^- \*\*썸네일 문구 기준.*?(?=^- \*\*유튜브 썸네일 디자인)", yt, re.S | re.M)
        hook = (rule.group(0) if rule else "") + "\n" + hook
        # 마음에 안 들면 다시 받기: 앞에 보여 준 제목과 다른 것으로
        seen = [str(x) for x in (data.get("avoid") or [])][:30]
        avoid = ("이미 보여 준 아래 제목은 사용자가 고르지 않았다. 이것들과 다른 각도·다른 말로 새로 만든다:\n"
                 + "\n".join(f"- {x}" for x in seen) + "\n") if seen else ""
        prompt = f"""당신은 네이버 블로그 썸네일 카피라이터입니다. 아래 블로그 제목으로 썸네일 제목 5개를 만드세요.
모양은 블로그 썸네일 기준: 위쪽 키워드 두 줄(첫 줄은 이 글의 대표 키워드 "{region}" 그대로, 둘째 줄은 글의 핵심 검색어),
사진 위 흰 띠 제목 두 줄. 문구는 아래 [후킹 원리] 맨 앞의 '썸네일 문구 기준'(docs/유튜브_기준.md 4번)을 그대로 지킵니다.
답을 다 말하지 말고 궁금하게. 과장·결과 보장 금지. 다섯 개는 서로 다른 각도로, 가장 강한 것을 1번에.
이 제목은 블로그 썸네일과 유튜브 썸네일에 똑같이 쓰인다. 그래서 아래 [후킹 원리](docs/유튜브썸네일.md)를
다섯 개 모두에 넣는다: 정답 대신 질문, 정보 공백(답을 숨겨 궁금하게), 한눈에 멈추게 하는 짧은 말, 누구나 알아듣는 말(줄임말·은어 금지).
{avoid}다른 말 없이 JSON 하나만: {{"ideas": [{{"top": ["", ""], "hook": ["", ""]}}]}}

[기준]·[후킹 원리]는 시스템 지시에 있다 — 그대로 지킨다.

[블로그 제목]
{title}
[대표 키워드]
{data.get("kw") or ""}
[블로그 본문 (사용자가 고친 최종본)]
{(data.get("body") or "")[:3000]}"""
        system = "[기준]\n" + std + "\n\n[후킹 원리]\n" + hook

        # AI 응답에서 JSON 부분을 찾아 파싱한다.
        def parse(text, ai):
            m = re.search(r"\{.*\}", text, re.S)
            out = (json.loads(m.group(0)).get("ideas") or [])[:5] if m else []
            return [dict(x, ai=ai) for x in out if isinstance(x, dict)]
        try:
            ideas = parse(openai_api.ask(prompt, system=system), "OpenAI")
        except (RuntimeError, ValueError) as e:
            self.send_text(500, f"[오류] {e}")
            return
        if not ideas:
            self.send_text(500, "[오류] 썸네일 제목을 받지 못했어요. 다시 눌러 주세요.")
            return
        try:
            for x in ideas:   # 첫 줄은 프로그램이 대표 키워드로 고정한다 (모델이 다른 말로 바꿔 쓰는 일 막기)
                top = list(x.get("top") or [])
                x["top"] = [region] + [t for t in top[1:] if t and t != region][:1] if top else [region, ""]
        except (RuntimeError, ValueError) as e:
            self.send_text(500, f"[오류] {e}")
            return
        self.send_json({"ideas": ideas})

    def thumb_ask(self):
        """사용자가 고르거나 섞어 고친 썸네일 글자를 그리기 전에 OpenAI에게 물어본다."""
        data = self.read_json()
        yt = read_doc("docs/유튜브_기준.md")
        rule = re.search(r"^- \*\*썸네일 문구 기준.*?(?=^- \*\*유튜브 썸네일 디자인)", yt, re.S | re.M)
        cands = "\n".join(f"{i}. {x}" for i, x in enumerate(data.get("ideas") or [], 1)) or "(없음)"
        prompt = f"""당신은 블로그·유튜브 썸네일 문구를 봐 주는 카피라이터입니다. 사용자가 그리기 전에 묻습니다.
아래 [썸네일 문구 기준]으로 [사용자가 지금 넣은 글자]를 봐 주세요. 사용자는 추천 후보를 섞거나 직접 고쳤을 수 있습니다.
사용자 글자와 추천 후보 중 가장 나은 것 1~2개를 나란히 비교하고, 마지막에 최종 문구 하나를 정하세요.
최종 문구는 사용자 글자를 살려 가장 적게 고치고, 기준(10자 이내·질문·같은 말 반복 금지·맞춤법)을 모두 지킵니다.
쉬운 한국어로 짧게. 다른 말 없이 JSON 하나만:
{{"compare": [{{"name": "사용자 글자" 또는 "추천 N번", "text": "주제 / 첫 줄 / 둘째 줄", "good": "좋은 점 한 줄", "fix": "아쉬운 점 한 줄"}}],
 "final": {{"topic": "주제 검색어", "line1": "첫 줄", "line2": "둘째 줄"}}, "why": "최종 문구를 고른 이유 한 줄",
 "answer": "사용자 질문에 대한 답 한두 줄 (질문이 없으면 빈 칸)"}}

[썸네일 문구 기준]
{rule.group(0) if rule else ""}

[블로그 제목]
{data.get("title") or ""}
[사용자가 지금 넣은 글자]
블로그 위 키워드: {" / ".join(data.get("top") or [])}
블로그 사진 위 제목: {" / ".join(data.get("hook") or [])}
유튜브: {" / ".join(data.get("yt") or [])}
[추천 후보]
{cands}
[사용자 질문]
{data.get("q") or "(없음)"}"""
        try:
            m = re.search(r"\{.*\}", openai_api.ask(prompt), re.S)
            self.send_json(json.loads(m.group(0)) if m else {"answer": "답을 정리하지 못했어요. 다시 눌러 주세요."})
        except (RuntimeError, ValueError) as e:
            self.send_text(500, f"[오류] {e}")

    def chat(self):
        """사용자-OpenAI 대화 한 번. OpenAI가 답하는 대로 조금씩 보내고, 다 끝나면 오늘 대화 파일에 저장한다."""
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            self.send_text(415, "잘못된 요청이에요.")   # 다른 웹페이지가 몰래 부르지 못하게 (JSON 형식만 받는다)
            return
        data = self.read_json()
        msgs = clean_messages(data.get("messages"))
        mode = "memo" if data.get("mode") == "memo" else "chat"   # memo: 대화를 '본문에 넣고 싶은 내용' 메모로 정리
        if mode == "memo":
            if not any(m["role"] == "user" for m in msgs):
                self.send_text(400, "정리할 대화가 없어요. 먼저 AI와 이야기해 주세요.")
                return
        elif not msgs or msgs[-1]["role"] != "user":
            self.send_text(400, "보낼 말이 비어 있어요.")
            return
        ctx = data.get("context") if isinstance(data.get("context"), dict) else {}
        ai = openai_api.NAME   # 글 방향 대화 상대는 OpenAI 하나뿐
        if not openai_api.available():
            self.send_text(500, openai_api.NOT_FOUND)
            return
        prompt = chat_prompt(msgs, ctx, mode, ai)

        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        reply, done = "", False
        try:
            for delta in openai_api.stream(prompt, research=True, system=chat_system()):   # 인터넷 검색도
                self.wfile.write(delta.encode("utf-8"))
                self.wfile.flush()
                reply += delta
            done = True
        except RuntimeError as e:
            self.wfile.write((("\n\n" if reply else "") + f"[오류] {e}").encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError):
            print("  → 브라우저에서 대화를 멈췄어요.")
        if mode == "chat" and done and reply.strip():   # 메모 정리 결과는 대화가 아니라서 저장하지 않는다
            session = str(data.get("session") or "")[:40] or "기본"
            try:
                save_chat(session, msgs + [{"role": "assistant", "text": reply.strip(), "ai": ai}])
            except OSError as e:
                print(f"  → 대화를 파일로 저장하지 못했어요: {e}")

    def blog_thumb(self):
        """사용자가 고른 썸네일 제목으로 OpenAI가 한 장 그린다 (docs/블로그_썸네일_기준.md, 1~3분)."""
        import blog_thumb
        data = self.read_json()
        top = [x.strip() for x in data.get("top") or [] if x.strip()]
        hook = [x.strip() for x in data.get("hook") or [] if x.strip()]
        if not top or not hook:
            self.send_text(400, "고른 썸네일 제목이 없어요.")
            return
        try:
            context = "\n".join(str(data.get(k) or "") for k in ("title", "kw", "body"))
            saved = _safe(data.get("file") or "")
            if saved:
                context = saved.read_text(encoding="utf-8").split("---", 1)[0] + "\n" + context
            # 사용자가 사진을 직접 고르면 그 사진, 안 고르면 자동
            source = blog_thumb.select_photo(context + "\n" + " ".join(top + hook), str(data.get("photo") or "").strip())
            # 블로그·유튜브 모두 자료/이미지 전체에서 고른 같은 실제 사진을 쓴다.
            yt_source = source
            blog = _safe(data.get("file") or "")
            # 유튜브 노란 띠 = 블로그 첫 줄 대표 키워드, 주황 띠 = 둘째 줄 주제 키워드
            yt3 = [str(x).strip() for x in (data.get("yt") or [])][:3]
            topic_tag = top[1] if len(top) > 1 else top[0]
            yt3 = [topic_tag, yt3[1], yt3[2]] if len(yt3) == 3 and yt3[1] else [topic_tag, hook[0], (hook + [""])[1]]
            # 유튜브 썸네일도 같은 문구·같은 사진으로 같이 그린다. 두 장을 동시에 그려 기다리는 시간은 그대로
            # 버튼 두 개: 블로그만 / 유튜브만 다시 만들 수 있다
            which = data.get("which") or "both"
            # 글마다 자기 썸네일 파일.
            # 이 글에 적힌 파일이 있으면 그 파일, 없으면 그날 이름 중 아직 안 쓴 것(_2, _3 …)
            mine = re.search(r"^- 블로그 썸네일 파일:\s*(\S+)$", blog.read_text(encoding="utf-8"), re.M) if blog else None
            if mine:
                thumb_name = mine.group(1)
            else:
                base = blog_thumb.final_name()[:-4]
                thumb_name = next(n for n in [f"{base}.png"] + [f"{base}_{i}.png" for i in range(2, 50)]
                                  if not (blog_thumb.OUT_DIR / n).exists())
            with ThreadPoolExecutor(max_workers=2) as pool:
                yt_job = pool.submit(openai_images.thumb_with_blog, blog.name, *yt3, yt_source, top[0]) \
                    if blog and which in ("both", "yt") else None
                out = blog_thumb.make_from(top, hook, context=context, photo=source.name if source else "", dest=blog_thumb.OUT_DIR / thumb_name) \
                    if which in ("both", "blog") else blog_thumb.OUT_DIR / thumb_name
                yt = yt_job.result() if yt_job else (openai_images.pre_thumb(blog.name) if blog else None)
                yt = yt if yt and yt.exists() else None
            # 고른 문구·사진을 바탕 글에 적어 둔다 → 유튜브 대본·카드뉴스도 같은 문구
            if blog:
                lines = ["- 블로그 썸네일: " + " / ".join(top) + " // " + " / ".join(hook),
                         "- 블로그 썸네일 파일: " + thumb_name,
                         "- 유튜브 썸네일: " + " / ".join(yt3),
                         "- 썸네일 사진: " + (source.relative_to(ROOT).as_posix() if source else "없음"),
                         "- 유튜브 썸네일 사진: " + (yt_source.relative_to(ROOT).as_posix() if yt_source else "없음")]
                t = re.sub(r"^- (블로그 썸네일|블로그 썸네일 파일|유튜브 썸네일|썸네일 사진|유튜브 썸네일 사진):.*\n", "", blog.read_text(encoding="utf-8"), flags=re.M)
                t = re.sub(r"^(- 게시 전 사용자 확인 필요.*)$", lambda m: "\n".join(lines) + "\n" + m.group(1), t, count=1, flags=re.M)
                blog.write_text(t, encoding="utf-8")
                sync_media_thumb(blog, top, hook, yt3, yt if which in ("both", "yt") else None)
        except (OSError, ValueError, RuntimeError) as e:
            self.send_text(500, f"[오류] {e}")
            return
        self.send_json({"file": out.name, "path": f"content/블로그썸네일/{out.name}", "photo": source.name if source else "",
                        "yt": yt.name if yt else "", "yt_path": yt.relative_to(ROOT).as_posix() if yt else "",
                        "yt_error": "" if yt else openai_images.LAST_ERROR})   # 유튜브 썸네일만 실패했을 때 이유

    def photo_list(self):
        """썸네일에 쓸 수 있는 실제 사진 목록 (자료/이미지, 최근 쓴 사진 표시)."""
        import blog_thumb
        recent = blog_thumb._recently_used_photos()
        # 자동 후보(자료/이미지 바로 아래) 뒤에 하위 폴더 사진도 보여 준다
        auto = blog_thumb._allowed_images()
        rest = [p for p in sorted(blog_thumb.PHOTO_DIR.rglob("*"), key=lambda p: p.as_posix().lower())
                if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}
                and not p.name.lower().startswith(("logo", "output_")) and p not in auto]
        photos = [{"path": p.relative_to(blog_thumb.PHOTO_DIR).as_posix(), "recent": p in recent} for p in auto + rest]
        self.send_json({"photos": photos})

    def photo_preview(self):
        """사진 고르기 창에 보여 줄 작은 그림 (원본은 1MB쯤이라 작게 줄여 보낸다. 원본은 그대로 둔다)."""
        import blog_thumb
        rel = urllib.parse.unquote(urllib.parse.urlparse(self.path).path[len("/photo-preview/"):])
        base = blog_thumb.PHOTO_DIR.resolve()
        f = (base / rel).resolve()
        if base not in f.parents or not f.is_file() or f.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            self.send_text(404, "없는 사진이에요.")
            return
        key = (str(f), f.stat().st_mtime)
        body = PREVIEWS.get(key)
        if body is None:
            import io
            from PIL import Image, ImageOps
            with Image.open(f) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((320, 320))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=80)
            body = PREVIEWS[key] = buf.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def video_script(self):
        """블로그 글 → 유튜브 대본(8챕터) + 카드뉴스 원고 → 날짜 폴더 저장 (콘솔 automation/video_script.py 와 같은 프로그램).
        진행 상황을 글자로 흘려보내고, 마지막 줄 '[폴더] 날짜'로 만든 폴더를 알린다."""
        if not openai_api.available():
            self.send_text(500, openai_api.NOT_FOUND)
            return
        data = self.read_json()
        src = _safe(data.get("file") or "")
        cmd = [sys.executable, "-u", str(ROOT / "automation" / "video_script.py")]
        tmp = None
        if src:
            cmd.append(str(src))
        else:
            text = (data.get("text") or "").strip()
            if not text:
                self.send_text(400, "바탕 블로그 글이 없어요.")
                return
            tmp = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
            tmp.write(text)
            tmp.close()
            cmd += [tmp.name, "--text", "--topic", (data.get("topic") or "").strip()]
        try:
            self.stream_cmd(cmd)
        finally:
            if tmp:
                Path(tmp.name).unlink(missing_ok=True)

    def stream_cmd(self, cmd: list):
        """프로그램을 실행하고 출력 줄을 그대로 브라우저로 흘려보낸다. 브라우저를 닫아도 프로그램은 끝까지 돈다."""
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                                errors="replace", cwd=str(ROOT))
        try:
            for line in proc.stdout:
                self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            print("  → 브라우저를 닫았어요. 대본 쓰기는 서버에서 계속해요.")
            for _ in proc.stdout:   # 계속 읽어 줘야 프로그램이 멈추지 않는다 — 안 읽으면 출력 통로가 막혀 그림 그리기가 꺼졌다
                pass
        finally:
            proc.wait()
        # 파이썬 오류·강제 종료처럼 [멈춤] 없이 실패하면 화면이 '다 만들었어요'로 보지 않게 마지막 줄로 알린다
        if proc.returncode != 0:
            try:
                self.wfile.write(f"\n[멈춤] 프로그램이 오류로 끝났어요(코드 {proc.returncode}). 위 기록을 보고 다시 눌러 주세요.\n".encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

    def media_build(self):
        """날짜 폴더의 유튜브 그림과 영상을 만들기 (콘솔과 같은 automation/media_build.py).
        진행 상황을 글자로 흘려보낸다."""
        data = self.read_json()
        folder = media_dir(data.get("folder") or "")
        if not folder or not (folder / "원고.md").is_file():
            self.send_text(400, "카드뉴스 폴더(원고.md)가 없어요.")
            return
        cmd = [sys.executable, "-u", str(ROOT / "automation" / "media_build.py"), str(folder)]
        for step in data.get("steps") or []:
            if step in media_build.STEPS:
                cmd += ["--step", step]
        # 그림 창에서 고칠 점을 쓰고 다시 그리기
        redraw = str(data.get("redraw") or "")
        if redraw and re.fullmatch(r"all|[\w가-힣.,]+", redraw):
            cmd += ["--redraw", redraw, "--note", str(data.get("note") or "")[:1000]]
            if data.get("style"):
                cmd += ["--style"]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                                errors="replace", cwd=str(ROOT))
        try:
            for line in proc.stdout:
                self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            print("  → 브라우저를 닫았어요. 만들기는 서버에서 계속해요.")
            for _ in proc.stdout:   # 계속 읽어 줘야 프로그램이 멈추지 않는다 — 안 읽으면 출력 통로가 막혀 그림 그리기가 꺼졌다
                pass
        finally:
            proc.wait()

    def send_media(self, prefix="/media/", base=None):
        """content/카드뉴스/(또는 블로그썸네일/) 안의 그림·영상·문서만 보여 준다 (다른 폴더는 막음)."""
        rel = urllib.parse.unquote(urllib.parse.urlparse(self.path).path[len(prefix):])
        base = (base or ROOT / daily_marketing.config.CARD_DIR).resolve()
        f = (base / rel).resolve()
        if base not in f.parents or not f.is_file() or f.suffix.lower() not in MEDIA_TYPES:
            self.send_text(404, "없는 파일이에요.")
            return
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MEDIA_TYPES[f.suffix.lower()])
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def save_final(self):
        """웹에서 다 쓴 최종본을 콘솔 글과 같은 형식으로 content/에 저장한다."""
        data = self.read_json()
        text = (data.get("text") or "").strip()
        if WEB_BODY_START not in text:
            self.send_text(400, "저장할 본문이 없어요.")
            return
        banned = daily_marketing.banned_found(text)
        if banned:   # 사용자가 직접 쓴 글도 금칙어는 무조건 막는다
            # 띄어쓰기·낱말 속에 숨은 금칙어(예: '모임의 사진' 속 '의 사')도 찾을 수 있게 걸린 자리를 앞뒤 글자와 함께 보여 준다
            spots = []
            for w in banned:
                for m in re.finditer(re.escape(w), text):
                    s = text[max(0, m.start() - 8):m.end() + 8].replace("\n", " ")
                    spots.append(f"'{w}' ← …{s}…")
            self.send_text(400, "금칙어가 있어 저장하지 않았어요. 걸린 자리: " + " / ".join(spots[:8]) + " — 고친 뒤 다시 눌러 주세요.")
            return
        self.send_json({"file": save_web_draft(data, text)})


WEB_BODY_START, WEB_BODY_END = "=== 본문 시작 ===", "=== 본문 끝 ==="
# 사진 고르기 창의 작은 그림 (서버를 켜 둔 동안만 기억)
PREVIEWS = {}

MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".mp4": "video/mp4",
               ".srt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8"}


def sync_media_thumb(blog: Path, top: list, hook: list, yt3: list, yt) -> None:
    """대본·카드 원고(원고.md)를 먼저 만든 뒤 썸네일 제목을 새로 정해도, 그 글의 원고.md 썸네일 글자와
    유튜브 썸네일 그림을 방금 만든 것으로 맞춘다 — 그림 단계가 옛 글자로 다른 썸네일을 다시 그리지 않게."""
    rel = blog.relative_to(ROOT).as_posix()
    base = ROOT / daily_marketing.config.CARD_DIR
    for script in base.glob("*/원고.md"):
        folder = script.parent
        text = script.read_text(encoding="utf-8")
        if media_build.header(text, "블로그 글") != rel or media_build.building(folder):
            continue
        if media_build.header(text, "썸네일").replace(" ", "") != " / ".join(yt3).replace(" ", ""):
            media_build.set_thumb(folder, *yt3)
            text = script.read_text(encoding="utf-8")
        line = "- 블로그 썸네일: " + " / ".join(top) + " // " + " / ".join(hook)
        if re.search(r"^- 블로그 썸네일:.*$", text, re.M):
            script.write_text(re.sub(r"^- 블로그 썸네일:.*$", lambda m: line, text, count=1, flags=re.M), encoding="utf-8")
        if yt and Path(yt).is_file():
            (folder / media_build.PIC).mkdir(exist_ok=True)
            shutil.copy(yt, folder / media_build.PIC / "썸네일.png")


# ── 카드뉴스·영상·블로그 그림 ──
def media_dir(name: str):
    """content/카드뉴스/ 바로 아래 날짜 폴더만 받는다."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(_\d+)?", name or ""):
        return None
    d = ROOT / daily_marketing.config.CARD_DIR / name
    return d if d.is_dir() else None


def open_folder(rel: str) -> dict:
    """사용자 컴퓨터의 윈도우 탐색기로 content/ 안의 폴더를 연다.
    content/ 밖은 열지 않는다. 파일을 주면 그 파일이 든 폴더를 열고 파일을 골라 둔다."""
    base = CONTENT_DIR.resolve()
    target = (ROOT / rel).resolve()
    if base != target and base not in target.parents or not target.exists():
        return {"error": "열 수 없는 폴더예요."}
    explorer = shutil.which("explorer.exe")
    if not explorer:
        return {"error": "윈도우 탐색기를 찾지 못했어요."}
    win = subprocess.run(["wslpath", "-w", str(target)], capture_output=True, encoding="utf-8").stdout.strip()
    # explorer.exe 는 성공해도 1을 돌려줄 때가 있어 결과는 보지 않는다
    subprocess.Popen([explorer, f"/select,{win}" if target.is_file() else win])
    return {"ok": True, "path": win}


def media_folders() -> list:
    """날짜 폴더마다 제목과 지금 있는 결과물 (최근 것부터)."""
    base = ROOT / daily_marketing.config.CARD_DIR
    out = []
    # 같은 날 _9 다음이 _10 이 되게 숫자로 정렬한다 (글자로 정렬하면 _9 가 _13 보다 위에 와서 최신 폴더가 묻힌다)
    # 날짜와 순번을 기준으로 폴더 정렬 값을 만든다.
    def order(p):
        m = re.match(r"(.+?)(?:_(\d+))?$", p.name)
        return (m.group(1), int(m.group(2) or 0))
    # 사용자가 목록에서 뺀 폴더: 폴더는 지우지 않고 목록에서만 숨긴다
    hide_file = base / "목록에서_뺀_폴더.txt"
    hidden = set(hide_file.read_text(encoding="utf-8").split()) if hide_file.exists() else set()
    for d in sorted(base.iterdir(), key=order, reverse=True) if base.is_dir() else []:
        if not media_dir(d.name) or d.name in hidden:
            continue
        src = d / "원고.md"
        title = src.read_text(encoding="utf-8").splitlines()[0].lstrip("# ").replace("카드뉴스 원고 — ", "") \
            if src.is_file() else "(원고 없음)"
        files = sorted(e.name for e in os.scandir(d) if e.is_file())   # 파일마다 따로 묻지 않는다 (D 드라이브는 느림)
        pics = sorted(p.name for p in (d / daily_marketing.config.WORK_DIR).glob("*.png") if not p.name.startswith("릴스_")) if (d / daily_marketing.config.WORK_DIR).is_dir() else []
        # 릴스 화면 그림도 그림 창에서 보고 고르게 (2026-12-02)
        reels_pics = sorted((p.name for p in (d / daily_marketing.config.WORK_DIR).glob("릴스_*.png") if re.fullmatch(r"릴스_\d+\.png", p.name)), key=lambda n: int(n[3:-4])) if (d / daily_marketing.config.WORK_DIR).is_dir() else []
        text = src.read_text(encoding="utf-8") if src.is_file() else ""
        photos = sorted(f"사진/{p.name}" for p in (d / "사진").glob("카드*.jpg")) if (d / "사진").is_dir() else []   # 카드에 넣을 실제 사진 (그림 확인 전에 같이 봄)
        no_photo = bool(media_build.header(text if src.is_file() else "", "실제 사진 없음")) if src.is_file() else False
        out.append({"folder": d.name, "title": title, "has_script": src.is_file(), "files": files, "pics": pics, "reels_pics": reels_pics, "photos": photos, "no_photo": no_photo,
                    "blog": media_build.header(text, "블로그 글"), "yt": media_build.header(text, "유튜브 대본"),
                    "approved": media_build.header(text, "사용자 확인"), "pics_ok": media_build.pics_approved(text),
                    "redo_pics": media_build.pics_to_redo(d) if pics else []})
    return out
CONTENT_DIR = ROOT / "content"


# ── 릴스·유튜브의 바탕이 되는 블로그 글 ──
# 같은 주제로 릴스와 유튜브가 둘 다 만들어질 때까지 목록에 남긴다. 둘 다 만들면 목록에서 빠진다(파일은 지우지 않음).
CHANNELS = {"yt": "유튜브"}   # 유튜브 대본(+카드뉴스·릴스)을 만들면 목록에서 빠진다


# 블로그 파일 이름이 허용된 형태인지 확인한다.
def _safe(name: str):
    if not name or "/" in name or "\\" in name or not name.endswith(".md"):
        return None
    f = CONTENT_DIR / name
    return f if f.is_file() else None


# 저장된 블로그 글에서 본문 영역을 분리한다.
def _blog_parts(text: str):
    for a, b in ((daily_marketing.BODY_START, daily_marketing.BODY_END), (WEB_BODY_START, WEB_BODY_END)):
        if a in text and b in text:
            body = text.split(a, 1)[1].split(b, 1)[0].strip()
            break
    else:
        return None
    m = (re.search(r"^## 제목\s*\n+(.+)$", text, re.M)
         or re.search(r"확정 제목[:：]\s*(.+?)\**\s*(?:\(|$)", text, re.M)
         or re.search(r"^### 확정 제목[^\n]*\n+[\s>*\-]*(.+)$", text, re.M)
         or re.search(r"^\[제목 후보[^\]]*\]\s*\n+\s*1[.)]\s*(.+)$", text, re.M)
         or re.search(r"^# (?:네이버 블로그 — )?(.+)$", text, re.M))
    kw = re.search(r"^- 키워드[^:：]*[:：]\s*(.+)$", text, re.M)
    who = re.search(r"^- 대상:\s*(.+)$", text, re.M)
    return {"title": (m.group(1).strip().strip("*\"“”") if m else ""), "body": body,
            "kw": kw.group(1).strip() if kw else "", "who": who.group(1).strip() if who else "",
            "done": [c for c, ko in CHANNELS.items() if re.search(rf"^- {ko}: 만듦", text, re.M)]}


def recent_posts_block(n: int = 3) -> str:
    """최근 블로그 글 n편(content/ 에 저장된 글) — 작가가 앞 글의 문장·예시·증거를 되풀이하지 않게."""
    import recent_posts
    seen, parts = set(), []
    for f in sorted(CONTENT_DIR.glob("20*_네이버블로그_*.md"), key=lambda f: (f.name[:10], f.stat().st_mtime), reverse=True):
        d = _blog_parts(f.read_text(encoding="utf-8"))
        if not d or not d.get("body"):
            continue
        # 같은 제목으로 여러 번 저장한 초안은 한 편으로 본다
        key = re.sub(r"\[[^\]]*\]|[\s｜|,]", "", d["title"])
        if key in seen:
            continue
        seen.add(key)
        parts.append(f"--- {f.name[:10]} · {d['title']}\n{d['body'][:1500]}")
        if len(parts) >= n:
            break
    return recent_posts.block(parts)


# ── 사용자-AI 대화 창 ──
# 글 방향을 정하는 2단계에서 사용자가 OpenAI와 이야기한다. OpenAI는 인터넷 검색만 한다.
# 글쓰기 규칙은 여기 적지 않고 docs/블로그_SEO_기준.md 를 읽게 한다("한 가지 기준은 한 곳에만").
CHAT_DIR = CONTENT_DIR / "대화"
CHAT_LOCK = threading.Lock()
CHAT_MAX_MSGS = 40
CHAT_MAX_CHARS = 6000


def chat_day_files():
    """오늘(서울 날짜)의 대화 파일 경로: (날짜, .md, .json)"""
    import datetime
    day = datetime.datetime.now(openai_images.SEOUL).date().isoformat()
    return day, CHAT_DIR / f"대화_{day}.md", CHAT_DIR / f"대화_{day}.json"


def clean_messages(raw) -> list:
    """브라우저가 보낸 대화에서 사용자·AI 말만 남기고 길이를 제한한다."""
    if not isinstance(raw, list):
        return []
    out = []
    for m in raw:
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("text"), str) and m["text"].strip():
            row = {"role": m["role"], "text": m["text"].strip()[:CHAT_MAX_CHARS]}
            if m["role"] == "assistant":
                row["ai"] = str(m.get("ai") or openai_api.NAME)[:20]
            out.append(row)
    return out[-CHAT_MAX_MSGS:]


def save_chat(session: str, messages: list) -> Path:
    """오늘 대화 파일(.md + .json)에 이 대화를 저장한다. 같은 대화 번호면 덮어쓰고, 새 번호면 --- 뒤에 이어 붙인다."""
    import datetime
    day, mp, jp = chat_day_files()
    with CHAT_LOCK:
        CHAT_DIR.mkdir(parents=True, exist_ok=True)
        try:
            data = json.loads(jp.read_text(encoding="utf-8"))
            sessions = data["sessions"]
            if not isinstance(sessions, list):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            sessions = []
        for s in sessions:
            if isinstance(s, dict) and s.get("id") == session:
                s["messages"] = messages
                break
        else:
            sessions.append({"id": session, "start": datetime.datetime.now(openai_images.SEOUL).strftime("%H:%M"), "messages": messages})
        jp.write_text(json.dumps({"date": day, "sessions": sessions}, ensure_ascii=False, indent=1), encoding="utf-8")
        lines = [f"# 사용자 · AI 대화 — {day}", ""]
        for i, s in enumerate(sessions, 1):
            if i > 1:
                lines += ["---", ""]
            lines += [f"**대화 {i} · {s.get('start', '')} 시작**", ""]
            for m in s.get("messages") or []:
                lines += ["## 사용자" if m.get("role") == "user" else "## " + (m.get("ai") or openai_api.NAME), "", m.get("text", ""), ""]
        mp.write_text("\n".join(lines), encoding="utf-8")
    return mp


CHAT_ROLE = (
    "당신은 블로그 주제 찾기 상대입니다. 사용자는 사람들이 인터넷에서 실제로 어떤 주제를 궁금해하는지 찾으려고 당신과 대화합니다. "
    "[지금 화면의 글 정보]에 키워드가 있으면 사용자가 따로 말하지 않아도 그 키워드로 사람들이 묻는 것을 찾습니다. "
    "답하기 전에 인터넷을 직접 검색하세요: 지식iN·커뮤니티에 올라온 실제 질문과 고민, 최근 뉴스·공식 공지. "
    "찾은 질문·고민을 출처(사이트·링크·날짜)와 함께 짧게 보여 주고, 그중 블로그로 답할 수 있는 주제를 과감하게 추천합니다. "
    "쉬운 한국어로 짧게 답합니다. 검색으로 확인하지 못한 반응·숫자·사례·실적은 지어내지 않고, 모르면 \"[확인 필요]\"라고 적습니다.")


def chat_system() -> str:
    """대화 창의 고정 부분(역할)."""
    return CHAT_ROLE


def chat_prompt(messages: list, context: dict, mode: str = "chat", ai: str = "OpenAI") -> str:
    """대화 창 프롬프트의 바뀌는 부분(지금 화면의 글 정보·대화·할 일). 사실·규칙은 chat_system()."""
    parts = []
    ctx = context if isinstance(context, dict) else {}
    g = lambda k: str(ctx.get(k) or "").strip()
    items = []
    if g("kw"):
        items.append("- 키워드: " + g("kw"))
    if g("title"):
        items.append("- 제목: " + g("title"))
    if g("body"):
        items.append("[본문 초안]\n" + g("body")[:CHAT_MAX_CHARS])
    if g("body_memo"):
        items.append("[지금 '본문에 넣고 싶은 내용' 메모]\n" + g("body_memo")[:CHAT_MAX_CHARS])
    if items:
        parts.append("[지금 화면의 글 정보]\n" + "\n".join(items))
    talk = [("사용자: " if m["role"] == "user" else (m.get("ai") or openai_api.NAME) + ": ") + m["text"] for m in messages]
    parts.append("[지금까지 대화]\n" + "\n\n".join(talk))
    if mode == "memo":
        parts.append("[할 일] 위 대화에서 사용자가 정한 글 방향·강조할 점·실제 사례·결론을 블로그 '본문에 넣고 싶은 내용' 칸에 넣을 메모로 정리하세요. "
                     "한 줄에 하나씩 '- '로 시작합니다. 사용자가 말했거나 받아들인 내용만 쓰고, 사용자가 말하지 않은 사실·숫자·사례는 지어내지 않습니다. "
                     "인사·설명 없이 메모 줄들만 출력하세요.")
    else:
        parts.append(f"당신은 {ai}입니다. 위 대화의 마지막 사용자 말에 답하세요. 보통 3~8줄로 짧게 답하고, 사용자가 정할 것이 있으면 질문 하나로 되물어도 됩니다.")
    return "\n\n".join(parts)


# 아직 작업할 수 있는 저장 원고 목록을 만든다.
def pending_drafts() -> list:
    import datetime
    recent = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
    # 사용자가 목록에서 뺀 글: 파일은 지우지 않고 목록에서만 숨긴다
    hide_file = CONTENT_DIR / "목록에서_뺀_글.txt"
    hidden = set(hide_file.read_text(encoding="utf-8").split()) if hide_file.exists() else set()
    out = []
    # 날짜가 같으면 방금 저장한 글이 위로 (이름순이면 _2가 다른 글 아래로 내려가 찾기 어렵다)
    for f in sorted(CONTENT_DIR.glob("20*_네이버블로그_*.md"), key=lambda f: (f.name[:10], f.stat().st_mtime), reverse=True):
        if f.name in hidden:
            continue
        d = _blog_parts(f.read_text(encoding="utf-8"))
        # 대본까지 만든 글도 2주 동안은 남긴다: 목록에서 빠지면 대본·카드 원고를 다시 열어 고칠 수가 없어서
        #. 표시는 화면에서 "(유튜브 만듦)"
        if d and (len(d["done"]) < len(CHANNELS) or f.name[:10] >= recent):
            out.append({"file": f.name, "date": f.name[:10], "title": d["title"], "done": d["done"]})
    return out


# 허용된 원고 파일의 내용을 읽는다.
def read_draft(name: str):
    f = _safe(name)
    d = _blog_parts(f.read_text(encoding="utf-8")) if f else None
    return dict(d, file=name) if d else None


# 웹 원고에서 대괄호로 표시된 항목 내용을 추출한다.
def _web_section(text: str, name: str) -> str:
    m = re.search(rf"^\[{name}\]\s*\n(.*?)(?=^\[[^\]\n]+\]\s*$|\Z)", text, re.M | re.S)
    # 자료를 찾으며 쓴 작가가 끝에 덧붙이는 설명은 글이 아니므로 뺀다
    return re.split(r"^\s*---\s*$", m.group(1), maxsplit=1, flags=re.M)[0].strip() if m else ""


def save_web_draft(data: dict, text: str) -> str:
    """콘솔 글(content/YYYY-MM-DD_네이버블로그_주제.md)과 같은 모양으로 저장. 같은 이름이 있으면 _2, _3…"""
    import datetime
    today = datetime.date.today().isoformat()
    title = (data.get("title") or "").strip()
    kw = re.sub(r"[\\/:*?\"<>|·,\s]+", "", data.get("kw") or "웹글")[:20] or "웹글"
    f = CONTENT_DIR / f"{today}_네이버블로그_{kw}.md"
    n = 2
    while f.exists():
        f = CONTENT_DIR / f"{today}_네이버블로그_{kw}_{n}.md"
        n += 1
    body = text.split(WEB_BODY_START, 1)[1].split(WEB_BODY_END, 1)[0].strip()
    doc = (f"# 네이버 블로그 — {title}\n\n- 작성일: {today}\n- 대상: {data.get('audience') or '이 키워드를 검색한 독자'}\n"
           f"- 키워드: {data.get('kw') or ''}\n"
           + f"- 작성: {'사용자 직접 작성' if data.get('own') else '웹 글쓰기 화면'}\n- 게시 전 사용자 확인 필요\n\n---\n\n"
           f"## 제목\n\n{title}\n\n## 본문\n\n{daily_marketing.BODY_START}\n{body}\n{daily_marketing.BODY_END}\n")
    # 연락처 블록은 넣지 않는다. 사용자가 직접 넣은 글처럼 비어 있는 칸은 제목도 쓰지 않는다
    for head, name in (("근거 모음", "근거 모음"), ("확인 필요", "확인 필요"), ("추천 해시태그", "해시태그"),
                       ("네이버 셀프 체크 (N1~N5)", "네이버 셀프 체크")):
        part = _web_section(text, name)
        if part:
            doc += f"\n## {head}\n\n{part}\n"
    f.write_text(doc, encoding="utf-8")
    return f.name



# 명령행 옵션을 읽고 이 파일의 주요 작업을 실행한다.
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()

    if not openai_api.available():
        print(f"[주의] {openai_api.NOT_FOUND} 페이지는 열리지만 글쓰기는 안 돼요.")

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"키워드로 블로그·영상 만들기: http://localhost:{args.port}  (AI: OpenAI API, 끄려면 Ctrl+C)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버를 껐어요.")


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)   # 파일로 돌려도 기록이 바로 남게
    main()
