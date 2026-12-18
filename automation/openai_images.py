# -*- coding: utf-8 -*-
# 파일 역할: 원고에 맞는 이미지 제작, 기존 이미지 재사용, 결과 검사를 담당한다.
"""카드뉴스·유튜브 그림과 유튜브 썸네일을 OpenAI 그림 API(automation/openai_api.py)로 그려
날짜 폴더 안 images/ (config.WORK_DIR) 에 바로 저장한다. 대본의 장면에 맞춰 그린다.

주문 내용은 원고.md 의 '제목'·'그림 장면'·'썸네일' 줄과 아래 STYLE(그림체)을 쓴다.
기준 그림(docs/그림체_기준/*.png 등)과 실제 사진(자료/이미지)은 있으면 쓰고, 없으면 글로 된 주문만으로 그린다.

사용법 (프로젝트 폴더에서):
    python automation/openai_images.py content/카드뉴스/2026-10-28            # 없는 그림만 그린다
    python automation/openai_images.py content/카드뉴스/2026-10-28 --only 3   # 3번만 다시
    python automation/openai_images.py content/카드뉴스/2026-10-28 --only 썸네일
"""
import argparse
import atexit
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import config
import openai_api


ROOT = Path(__file__).resolve().parent.parent
TIMEOUT = 900
SEOUL = ZoneInfo("Asia/Seoul")
YT_THUMB_DIR = ROOT / "content" / "유튜브썸네일"
# 아래 기준 그림은 모두 선택 사항이다 — 파일이 있으면 첨부해서 맞추고, 없으면 글 주문만으로 그린다.
# 유튜브 썸네일 레이아웃 기준 (왼쪽 실제 사진 + 오른쪽 글자판)
YT_THUMB_REF = YT_THUMB_DIR / "youtube_thumb_기준.png"
YT_THUMB_STYLE_VERSION = "youtube_thumb-v1"
STYLE_DIR = ROOT / "docs" / "그림체_기준"
# 그림체 기준 그림 한 장 — 누가 그려도 이 그림체로
STYLE_REF = STYLE_DIR / "그림체.png"
# 챕터 첫 그림(_1.png) 글자 크기 강약·형광펜 강조·좌우 빈 공간 배치 기준
TITLE_LAYOUT_REF = STYLE_DIR / "글자_배치_기준.png"
# 글자 없는 장면 그림(_2.png)의 밝은 크림+연노랑 배경 색감 기준
SCENE_BG_REF = STYLE_DIR / "배경색감_기준.png"


def _approve_key() -> str:
    """원고 확인 줄 이름 — media_build.approve 가 쓰는 기본 이름과 같게 (한 곳에서만 정한다)."""
    import inspect
    import media_build
    return inspect.signature(media_build.approve).parameters["key"].default


def style_ref(text: str) -> Path:
    """그림체 기준 그림 (모든 글에 같은 기준)."""
    return STYLE_REF

STYLE_BASE = """밝고 따뜻하지만 밋밋하지 않은 카드뉴스용 비주얼.
색: 진한 남색(#232a52)과 파란색 글자, 연노랑(#d8d06a) 강조, 크림색 배경(#f8f6ea).
등장인물: 대본 장면에 맞는 인물. 주인공은 짧은 검은 머리, 남색 후드티를 입은 캐릭터로 장면마다 같게. 실제 사진처럼 그리지 않기. 상표·로고 없음.
노트북: 화면은 인물을 향하고 관객에게 노트북 뒷면이 보이는 구도라면, 뒷면은 민무늬로 그린다. 노트북 뒷면에는 코드·코딩 화면·글자·숫자·기호·앱 UI를 절대 넣지 않는다. 실제 노트북 화면이 관객을 향할 때만 장면에 필요한 화면 내용을 그린다.
기본 캐릭터는 기존 1번 그림의 단순한 선과 평평한 색을 유지한다. 그러나 모든 장을 배경 없는 인물 하나로 반복하지 않는다. 주제에 따라 큰 색면, 비교 구도, 간단한 아이콘·도형, 확대된 물건, 실제 사진과의 결합을 사용해 장면에 변화와 시각적 힘을 준다. 경쟁 레퍼런스의 제목 배치와 정보 위계만 참고하고 로고·상호·문구·캐릭터를 복사하지 않는다.
세로 9:16 비율. [제목]은 장식이 아니라 화면에서 가장 먼저 보이는 핵심 요소다. 가로로 넓은 초대형 굵은 고딕체로 상단 또는 중앙에 크게 배치하고, 핵심 단어는 파랑이나 노란 색면 하나로 강하게 강조한다. 제목과 장면이 서로 겹치거나 맞물려 한 장면처럼 보이게 한다.
아래쪽 4분의 1은 다른 글자를 얹을 수 있게 크림색으로 비워 두기. 제목 말고 다른 글자·숫자는 넣지 않기. 제목은 한 글자도 틀리지 않게."""


def cards(text: str) -> list:
    """원고.md 에서 카드마다 (제목, 그림 장면). 제목의 **강조** 표시는 뺀다."""
    titles = [re.sub(r"\*\*", "", t).strip() for t in re.findall(r"^- 제목:\s*(.+)$", text, re.M)]
    scenes = re.findall(r"^- 그림 장면:\s*(.+)$", text, re.M)
    if not scenes:   # 카드 8장 원고(2026-11-03)는 유튜브 그림을 골라 쓰므로 카드 장면 줄이 없다 → 유튜브 그림만 그린다
        return []
    return [(titles[i] if i < len(titles) else "", sc) for i, sc in enumerate(scenes)]
   # 그림 한 장에 1~3분. 넉넉히 15분


def jobs(folder: Path) -> list:
    """[(파일 이름, 주문 글)] — 1.png … n.png(카드, 세로), 유튜브_1.png …(가로), 썸네일.png"""
    text = (folder / "원고.md").read_text(encoding="utf-8")
    STYLE = STYLE_BASE
    # 사용자가 웹 그림 창에서 쓴 그림체 요청
    req = re.search(r"^- 그림 요청:\s*(.+)$", text, re.M)
    if req:
        STYLE += "\n[사용자 그림 요청 — 위 스타일보다 우선, 꼭 반영]\n" + req.group(1).strip()
    out = [(f"{i}.png", f"카드뉴스 {i}번 그림.\n[스타일]\n{STYLE}\n\n[제목]\n{title}\n\n[장면]\n{scene}")
           for i, (title, scene) in enumerate(cards(text), 1)]
    # 유튜브는 가로 영상이라 따로 그린다.
    # media_build 가 대본의 '(그림: 장면)' 줄로 만든 유튜브_그림.json 이 있으면 그 목록, 없으면 챕터마다 한 장.
    style16 = STYLE.replace("세로 9:16 비율.", "가로 16:9 비율.").replace(
        "상단 또는 중앙에 크게 배치하고, 핵심 단어는 파랑이나 노란 색면 하나로 강하게 강조한다. 제목과 장면이 서로 겹치거나 맞물려 한 장면처럼 보이게 한다.",
        "같은 크기 글자를 밋밋하게 일렬로 나열하지 않는다: "
        "보조 어구는 중간 크기 진남색으로 두고, 핵심 키워드 1개는 글자 크기를 1.6~2배로 확 키워 모서리가 둥글고 살짝 기울어진(2~3도) 밝은 연노랑 형광펜 판 위에 "
        "선명한 로얄블루 글자로 강하게 강조한다. 장면 구도에 맞춰 왼쪽/오른쪽 빈 크림색 공간에 초대형 2줄로 넣거나(한쪽에 큰 인물 배치), 두 인물 사이 빈 공간, "
        "또는 넓은 장면 상단 1줄로 유동 배치하되 인물 머리·얼굴·물건은 절대 가리지 않는다. 인물의 시선·손짓·강조 방사선·아이콘이 핵심 단어와 호흡해 보는 재미를 살린다.")
    plan = folder / config.WORK_DIR / "유튜브_그림.json"
    items = cards(text)
    if plan.exists():
        # 유튜브 그림 15장 안팎을 그리고 카드뉴스는 각 챕터의 첫 그림을 쓴다 → 세로 카드 그림은 따로 그리지 않는다
        out = []
        for g in json.loads(plan.read_text(encoding="utf-8")):
            c = g["chapter"]
            title, scene = (g["title"], g["scene"] or (items[c - 1][1] if c <= len(items) else ""))
            # 크게 그리기 (작게 그리면 카드뉴스 가운데가 빈다)
            big = ("제목과 인물·물건 모두 시원하게 크게 그려 위쪽 5분의 4를 꽉 채운다: 한쪽에 인물을 크게 세우면 반대쪽 빈 크림색 공간에 제목을 초대형 2줄(보조 어구 중간 크기 + 핵심 단어 1.6~2배 확대·둥근 연노랑 형광펜 강조)로 넣고, "
                   "넓은 3인·비교 구도면 상단 빈 공간에 크게 넣되 인물 머리·얼굴은 절대 덮지 않는다.")
            head = (f"[제목] 글자를 단순 나열하지 말고 핵심 단어를 1.6~2배 크게 키워(둥근 연노랑 형광펜 판 + 로얄블루 글자) 재미있고 역동적으로 배치하고, 아래쪽 5분의 1은 자막 자리로 크림색만 비워 두기. {big} "
                    f"제목 글자는 인물의 머리·얼굴·몸·손과 장면의 핵심 물건을 절대 가리지 않는다 — 인물 옆이나 위 깨끗한 크림색 여백 공간에 둔다.\n\n[제목]\n{title}"
                    if title else f"제목 글자 없이 장면만, 아래쪽 5분의 1은 자막 자리로 크림색만 비워 두기. 그림 안에 글자 넣지 않기. "
                    + "인물·물건은 크게 그려 위쪽 5분의 4를 꽉 채운다: 인물은 그림 높이의 절반 이상, 빈 크림색 여백을 넓게 남기지 않는다.")
            out.append((g["name"], f"유튜브 영상 {c}번 챕터 그림. 첨부 그림과 같은 주인공 캐릭터·같은 그림체로 "
                        f"16:9 가로(1920x1080)로 그려 주세요. {head}\n[스타일]\n{style16}\n\n[장면]\n{scene}"))
    else:
        out += [(f"유튜브_{i}.png", f"유튜브 영상 {i}번 챕터 그림. 첨부한 세로 그림과 같은 장면·같은 그림체·같은 글자 모양을 "
                 "16:9 가로(1920x1080)로 다시 그려 주세요. 위쪽에 [제목] 글자, 가운데에 장면, 아래쪽 5분의 1은 자막 자리로 "
                 f"크림색만 비워 두기.\n[스타일]\n{style16}\n\n[제목]\n{title}\n\n[장면]\n{scene}")
                for i, (title, scene) in enumerate(items, 1)]
    thumb = re.search(r"^- 썸네일:\s*(.+)$", text, re.M)
    if thumb:
        tag, line1, line2 = [x.strip() for x in (thumb.group(1).split("/") + ["", ""])[:3]]
        # 노란 띠는 블로그 썸네일 첫 줄 키워드, 주황 띠는 주제 키워드.
        blog_thumb = re.search(r"^- 블로그 썸네일:\s*([^/\n]+)", text, re.M)
        keyword = blog_thumb.group(1).strip() if blog_thumb else ""
        out.append(("썸네일.png", thumb_order(tag, line1, line2, keyword)))
    return out


def thumb_order(tag: str, line1: str, line2: str, keyword: str = "") -> str:
    """유튜브 썸네일 주문 글 (첨부: 썸네일_기준.png = 레이아웃 기준, 실제사진.* = 왼쪽에 쓸 실제 사진 — 둘 다 있을 때만)."""
    return ("유튜브 썸네일 한 장. 16:9 가로(1280x720). 카드뉴스 그림체가 아니라 강한 사진 연출·큼직하고 가로로 넓은 글자·"
            "사진과 글자가 맞물리는 역동적인 느낌을 최우선으로 한다. 썸네일_기준.png 가 첨부되어 있으면 그 레이아웃을 그대로 따른다. "
            "정돈된 네모 칸을 차례로 쌓은 평범한 홍보물처럼 만들지 않는다. 글자는 화면을 꽉 채우게 크게: "
            "왼쪽 약 55%에 사진(또는 그림)을 크게, 오른쪽 약 45%는 선명한 파란 바탕, 사이는 흰 사선. "
            "오른쪽 위 노란 띠, 그 아래 주황 주제 띠, 그 아래 흰 문구판(첫 줄)과 노란 문구판(둘째 줄). "
            "오른쪽 파란 영역 안에만 글자를 작게 가두면 절대 안 된다! "
            "메인 큰 글자 두 줄(흰 판·노란 판)은 왼쪽 사진 위로 과감하게 길게 치고 나와 화면 전체 가로 너비의 72~77%와 "
            "화면 세로 높이의 절반쯤(45~52%)을 채우도록 초대형 극태(Extra-Black) 넓은 고딕체로 크게 쓴다. 위쪽 노란 띠와 주황 주제 띠도 큼직하고 굵게. "
            "단, 모든 글자는 이 크기보다 10% 작게 잡아 화면 안에 다 들어오게 한다: 맨 위·맨 아래·오른쪽 끝에서 화면의 4% 이상 떨어지게 두고, "
            "글자나 글자 판이 화면 가장자리에서 잘리면 절대 안 된다. "
            "큰 글자 첫 줄(검정) 뒤는 흰색 판, 큰 글자 둘째 줄(빨강) 뒤 배경 판은 흰색이 아니라 반드시 선명한 노란색 판으로 칠한다. "
            "실제사진 파일이 첨부되어 있으면 다시 그리거나 다른 인물·장면으로 바꾸지 말고 그대로 쓰되 글자가 돋보이게 약간 흐리게 한다. "
            "실제 사진이 없으면 주제에 맞는 밝은 일러스트를 왼쪽에 크게 그린다(실제 사진처럼 보이게 하지 않음).\n"
            + (f"- 노란 띠: {keyword}\n" if keyword else "- 노란 띠: 없음(만들지 않기)\n")
            + (f"- 주황 주제 띠: {tag}\n" if tag else "- 주황 주제 띠: 없음(만들지 않기)\n") +
            f"- 큰 글자 첫 줄(흰 판 배경, 검정 글자): {line1}\n- 큰 글자 둘째 줄(반드시 노란 판 배경 — 흰색 판 금지, 빨강 글자): {line2}\n"
            "- 위 글자 말고 다른 글자는 넣지 말고, 한 글자도 틀리지 않게.\n"
            "- 썸네일 문구 원칙: 정답 대신 질문·정보 공백으로 호기심을 만든다. 줄임말·숫자 은어는 쓰지 않는다.")


# 블로그 썸네일을 만들 때 유튜브 썸네일도 같은 문구·같은 사진으로 같이 그린다.
# 바탕 글마다 한 장, 카드뉴스 폴더가 생기면 그걸 가져다 쓴다.
PRE_DIR = YT_THUMB_DIR / "블로그와같이"


# 블로그 파일 이름에서 미리 생성할 썸네일 경로를 정한다.
def pre_thumb(blog_name: str) -> Path:
    return PRE_DIR / (Path(blog_name).stem + ".png")


def thumb_refs(photo: Path = None) -> list:
    """썸네일 기준 그림(있으면)과 자료/이미지의 실제 사진(있으면)을 웹·콘솔에 똑같이 보낸다."""
    refs = [YT_THUMB_REF] if YT_THUMB_REF.is_file() else []
    if photo and photo.is_file() and (ROOT / "자료" / "이미지") in photo.parents:
        import blog_thumb
        refs.append(blog_thumb.shareable(photo))   # 손편지는 흐린 사본만
    return refs


def thumb_note(text: str) -> str:
    """문구뿐 아니라 디자인 기준 버전도 기록해 예전 웹 결과를 재사용하지 않는다."""
    return f"기준={YT_THUMB_STYLE_VERSION}\n{text.strip()}"


# 저장된 썸네일의 문구가 현재 문구와 일치하는지 확인한다.
def current_pre_thumb(path: Path, text: str) -> bool:
    note = path.with_suffix(".txt")
    if not path.exists() or not note.exists():
        return False
    return re.sub(r"\s", "", note.read_text(encoding="utf-8")) == re.sub(r"\s", "", thumb_note(text))


def thumb_with_blog(blog_name: str, tag: str, line1: str, line2: str, photo: Path,
                    region_keyword: str = "") -> Path:
    """바탕 글 이름으로 유튜브 썸네일 한 장. 성공하면 경로, 아니면 None. 문구는 옆 .txt 에 적어 둔다."""
    globals()["STOP"] = False   # 새로 그리기 시작 — 앞에서 누른 '멈추기'는 지운다
    PRE_DIR.mkdir(parents=True, exist_ok=True)
    out = pre_thumb(blog_name)
    with tempfile.TemporaryDirectory() as tmp:
        if not draw("썸네일.png", thumb_order(tag, line1, line2, region_keyword), thumb_refs(photo), Path(tmp)):
            return None
        try:
            shutil.copy(Path(tmp) / "썸네일.png", out)
        except OSError:   # 같은 파일이 사진 보기 창에 열려 있으면 덮어쓰지 못한다 → 시각을 붙인 이름으로
            out = out.with_name(f"{out.stem}_{datetime.now(SEOUL):%H%M%S}.png")
            shutil.copy(Path(tmp) / "썸네일.png", out)
    out.with_suffix(".txt").write_text(
        thumb_note(f"{region_keyword} / {tag} / {line1} / {line2}"), encoding="utf-8")
    return out


LAST_ERROR = ""   # 마지막 그림 AI 일이 남긴 오류 한 줄 (사용 한도 등) — 화면에 이유를 보여 준다
STOP = False      # 웹에서 '멈추기'를 누르면 아직 시작하지 않은 그림은 그리지 않는다


def image_ready() -> str:
    """그림 AI(OpenAI)를 지금 쓸 수 있으면 빈 글자, 아니면 이유."""
    return "" if openai_api.available() else openai_api.NOT_FOUND


def image_exec(prompt: str, refs=(), save_as: Path = None, size=(1024, 1024)) -> str:
    """그림 일을 OpenAI에게 맡긴다.
    save_as 가 있으면 그림을 그려 그 자리에 size(가로, 세로) PNG 로 저장하고, 없으면 refs 그림을 보여 주고 글 답을 받는다.
    답 글(그리기면 저장한 경로)을 돌려주고, 못 하면 빈 글자 + LAST_ERROR."""
    global LAST_ERROR
    LAST_ERROR = ""
    if STOP:
        LAST_ERROR = "멈추기를 눌러 그리지 않았어요."
        return ""
    try:
        if save_as:
            return str(openai_api.draw(prompt, save_as, size[0], size[1], refs=list(refs)))
        return openai_api.look(prompt, list(refs))
    except RuntimeError as e:
        LAST_ERROR = str(e)
        return ""


def stop_all() -> int:
    """앞으로 그릴 그림을 멈춘다 (이미 OpenAI에 보낸 한 장은 끝까지 기다린다)."""
    globals()["STOP"] = True
    return 1


# 장면에서 무엇이 나오는지 가르는 낱말 — 겹치면 더 닮은 그림
SCENE_KEYS = ("노트북", "발표", "전화", "친구", "가족", "전문가", "모니터", "책", "눈", "겨울", "여름", "달력",
              "집", "야외", "가게", "음식", "자동차", "지도")


# 두 장면 설명의 낱말 유사도를 계산한다.
def _scene_score(a: str, b: str) -> float:
    ba, bb = _bigrams(a), _bigrams(b)
    ka, kb = {k for k in SCENE_KEYS if k in a}, {k for k in SCENE_KEYS if k in b}
    return len(ba & bb) / max(1, len(ba | bb)) + 0.15 * len(ka & kb)


# 문자열에서 연속된 두 글자 단위의 집합을 만든다.
def _bigrams(s: str) -> set:
    s = re.sub(r"[\s,.·()]", "", s or "")
    return {s[i:i + 2] for i in range(len(s) - 1)}


# 진한 파랑·남색 배경 물결이 들어간 옛 폴더 이름 — 재사용 제외 (필요하면 여기에 적는다)
DARK_BG_FOLDERS = set()
REUSE_MIN_POOL = 36         # 밝은 `_2.png` 풀이 36장(약 3편) 이상 쌓이면 그리기 전에 먼저 재사용
REUSE_PRE_SCORE = 0.45      # 그리기 전 선제 재사용 시 장면 닮음 기준 (확실히 닮은 장면만 먼저 재사용)
REUSE_FALLBACK_SCORE = 0.35 # 그리기 실패 시 비상 대체 기준


def _is_bright_cream_bg(pic: Path) -> bool:
    """밝은 크림+연노랑 바탕 결인지 확인해 짙은 로얄블루 배경 물결이 큰 옛 그림이 섞이지 않게 한다."""
    try:
        import ctypes
        lib = ctypes.CDLL("/usr/lib/x86_64-linux-gnu/libgdk_pixbuf-2.0.so.0")
        lib.gdk_pixbuf_new_from_file.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
        lib.gdk_pixbuf_new_from_file.restype = ctypes.c_void_p
        lib.gdk_pixbuf_get_width.argtypes = [ctypes.c_void_p]
        lib.gdk_pixbuf_get_width.restype = ctypes.c_int
        lib.gdk_pixbuf_get_height.argtypes = [ctypes.c_void_p]
        lib.gdk_pixbuf_get_height.restype = ctypes.c_int
        lib.gdk_pixbuf_get_rowstride.argtypes = [ctypes.c_void_p]
        lib.gdk_pixbuf_get_rowstride.restype = ctypes.c_int
        lib.gdk_pixbuf_get_n_channels.argtypes = [ctypes.c_void_p]
        lib.gdk_pixbuf_get_n_channels.restype = ctypes.c_int
        lib.gdk_pixbuf_get_pixels.argtypes = [ctypes.c_void_p]
        lib.gdk_pixbuf_get_pixels.restype = ctypes.POINTER(ctypes.c_ubyte)
        err = ctypes.c_void_p(0)
        pb = lib.gdk_pixbuf_new_from_file(str(pic).encode("utf-8"), ctypes.byref(err))
        if not pb:
            return True
        w, h = lib.gdk_pixbuf_get_width(pb), lib.gdk_pixbuf_get_height(pb)
        rs, nc = lib.gdk_pixbuf_get_rowstride(pb), lib.gdk_pixbuf_get_n_channels(pb)
        px = lib.gdk_pixbuf_get_pixels(pb)
        cream_yellow = royal_wave = total = 0
        for y in range(0, int(h * 0.78), 16):
            for x in range(0, w, 16):
                idx = y * rs + x * nc
                r, g, b = px[idx], px[idx + 1], px[idx + 2]
                total += 1
                if r > 225 and g > 205 and b > 100:
                    cream_yellow += 1
                if r < 70 and b > 180 and b - r > 120:
                    royal_wave += 1
        try:   # 읽은 그림을 메모리에서 바로 비운다 — 풀이 커지면 장마다 수 MB 씩 쌓였다 (2026-11-19)
            gobj = ctypes.CDLL("libgobject-2.0.so.0")
            gobj.g_object_unref.argtypes = [ctypes.c_void_p]
            gobj.g_object_unref(pb)
        except Exception:
            pass
        return (cream_yellow / max(total, 1) >= 0.25) and (royal_wave / max(total, 1) <= 0.08)
    except Exception:
        return True


def fill_from_similar(folder: Path, names: list, min_score: float = REUSE_FALLBACK_SCORE, min_pool: int = 0) -> list:
    """다른 날짜 폴더의 밝은 결 기존 그림 중 비슷한 장면을 찾아 채운다 (처음에는 밝은 결 그림 풀을
    충분히 쌓고, 풀이 REUSE_MIN_POOL 이상 모이면 그리기 전에 먼저 비슷한 기존 그림을 재사용해 속도를 높인다).
    제목 글자가 없는 밝은 결 그림끼리만 쓰며 한 편 안에서 중복 사용하지 않는다.
    채운 것은 images/재사용_그림.txt 에 적는다. → 채운 이름 목록"""
    import hashlib
    base = folder / config.WORK_DIR
    plan_f = base / "유튜브_그림.json"
    if not plan_f.is_file() or not names:
        return []
    plan = {g["name"]: g for g in json.loads(plan_f.read_text(encoding="utf-8"))}
    md5_cache = {}
    # 파일 내용의 해시를 계산하고 같은 파일의 결과를 재사용한다.
    def _md5(p: Path) -> str:
        if p not in md5_cache:
            md5_cache[p] = hashlib.md5(p.read_bytes()).hexdigest()
        return md5_cache[p]
    used_hashes = {_md5(p) for p in base.glob("*.png") if p.is_file()}
    pool = []
    for other in sorted((folder.parent).iterdir()):
        f = other / config.WORK_DIR / "유튜브_그림.json"
        if other == folder or other.name in DARK_BG_FOLDERS or not f.is_file() or not (other / "원고.md").is_file():
            continue
        for g in json.loads(f.read_text(encoding="utf-8")):
            pic = other / config.WORK_DIR / g.get("name", "")
            if not g.get("title") and pic.is_file() and _is_bright_cream_bg(pic):
                pool.append((pic, g.get("scene", "")))
    if len(pool) < min_pool:
        return []
    filled, notes = [], []
    for name in names:
        g = plan.get(name)
        if not g or g.get("title"):   # 제목 글자가 들어가는 챕터 첫 그림은 남의 그림으로 채우지 않는다
            continue
        avail = [(p, _scene_score(g.get("scene", ""), s)) for p, s in pool if _md5(p) not in used_hashes]
        if not avail:
            continue
        pic, score = max(avail, key=lambda x: x[1])
        if score < min_score:
            continue
        shutil.copy2(pic, base / name)
        used_hashes.add(_md5(pic))
        filled.append(name)
        notes.append(f"{name} ← {pic.relative_to(ROOT).as_posix()} (장면 닮음 {score:.2f})")
    if notes:
        with (base / "재사용_그림.txt").open("a", encoding="utf-8") as f:
            f.write("\n".join(notes) + "\n")
    return filled


def draw(name: str, order: str, ref, dest: Path) -> bool:
    """그림 담당 AI에게 한 장을 그리게 하고 dest 로 옮긴다. 성공하면 True. ref 는 그림 하나 또는 목록(썸네일: 기준 이미지, 실제 사진).
    없는 기준 그림은 건너뛴다."""
    refs = [r for r in (ref if isinstance(ref, list) else [ref]) if r and r.exists()]
    # 기준 그림마다 이름을 붙여 주문 글에서 가리킬 수 있게 한다 (OpenAI에는 이 순서대로 첨부)
    fnames = [("그림체_기준.png" if r == STYLE_REF
               else "글자_배치_기준.png" if r == TITLE_LAYOUT_REF
               else "배경색감_기준.png" if r == SCENE_BG_REF
               else "썸네일_기준.png" if r == YT_THUMB_REF
               else f"실제사진{r.suffix.lower()}" if name == "썸네일.png"
               else f"ref{i}{r.suffix.lower()}") for i, r in enumerate(refs, 1)]
    title_tip = (" 글자_배치_기준.png 가 첨부되어 있으면 제목 배치와 재미(보조 어구는 중간 크기 진남색 + 핵심 키워드 1개만 1.6~2배 초대형 파란 글자·살짝 기울어진 둥근 연노랑 형광펜 판, "
                 "한쪽에 큰 인물 클로즈업 + 반대편 깨끗한 크림색 빈 공간에 제목과 귀여운 아이콘 배치)와 밝은 크림+연노랑 배경 색감을 이 그림과 똑같이 맞추세요(문구·인물은 복사 금지)."
                 if TITLE_LAYOUT_REF in refs else
                 " 배경색감_기준.png 가 첨부되어 있으면 배경의 밝기와 색감 결(넓고 화사한 밝은 크림색 #FAF6EC 바탕 + 은은한 파스텔 연노랑 #FDE876 곡선·원형 포인트만 쓰고, "
                 "배경에 짙은 파랑·남색 물결을 깔지 않는 밝은 톤)을 이 그림과 100% 똑같이 맞추세요(인물과 장면은 이번 주문대로 그립니다)."
                 if SCENE_BG_REF in refs else "")
    teacher = ("주인공 말고 다른 인물(전문가·가족 등)이 장면에 나오면 장면마다 같은 생김새로 그리세요: "
               "그림체_기준.png 가 첨부되어 있으면 그 그림의 인물과 똑같은 머리·얼굴·옷으로, 없으면 첫 그림의 그 인물과 똑같이. "
               "장면에 따라 표정과 자세만 자연스럽게 바꾸고 생김새·옷은 바꾸지 마세요. 주인공을 다른 인물로 바꾸지 마세요. ")
    bright = ("배경은 넓고 밝은 크림색(#FAF6EC) 바탕에 은은한 연노랑(#FDE876) 원형·곡선 포인트만 부드럽게 넣으세요"
              "(짙은 파랑·남색 물결 배경 금지, 파랑·남색은 옷·소품·작은 아이콘에만 사용).")
    if name == "썸네일.png":
        how = "첨부 그림은 주문 글에 적힌 대로 쓰세요(썸네일_기준.png = 레이아웃 기준, 실제사진 = 왼쪽에 그대로 쓸 사진)."
    elif name.startswith("유튜브_"):
        how = ("첨부된 앞 그림이 있으면 주인공 캐릭터와 유튜브 그림체를 유지하세요. " + teacher +
               "그림체_기준.png 에서는 인물 생김새·옷(남색 후드 주인공)과 선 굵기만 참고하고, " + bright)
    else:
        how = ("첨부 그림이 있으면 그 그림과 같은 주인공 캐릭터·같은 그림체(배경 없음, 꾸밈 없음, 같은 글자 모양)로 "
               "그려 주세요. " + teacher)
    attach = ("첨부 그림은 차례대로 " + ", ".join(fnames) + " 입니다. ") if fnames else ""
    prompt = "그림 한 장을 그려 주세요. " + attach + how + title_tip + "\n\n" + order
    target_wh = (1280, 720) if name == "썸네일.png" else ((1920, 1080) if name.startswith("유튜브_") else (1080, 1920))
    if not image_exec(prompt, refs, save_as=dest / name, size=target_wh):
        print(f"  [오류] {name}: OpenAI가 그림을 만들지 못했어요." + (" " + LAST_ERROR if LAST_ERROR else ""))
        return False
    return True


PARALLEL = 3   # 한꺼번에 그리는 장 수


def _expected_text(order: str) -> str:
    """검사할 때 그림에 들어가야 할 글자. 썸네일은 꼬리표·큰 글자 두 줄."""
    t = re.findall(r"^- (?:노란 띠|주황 주제 띠|큰 글자 첫 줄(?:\([^)]*\))?|큰 글자 둘째 줄(?:\([^)]*\))?):\s*(.+)$", order, re.M)
    if t:
        t = [x for x in t if not x.startswith("없음(")]
        return " / ".join(t) + " (이 글자 말고 다른 글자 없음)"
    m = re.search(r"\[제목\]\n(.+)", order)
    return m.group(1) if m else "제목 글자 없음(그림만)"


def check(dest: Path, names: list, orders: dict):
    """OpenAI에게 그린 그림들을 보여 주고, 다시 그려야 할 그림 이름만 받는다 (제목 오탈자, 캐릭터가 다름, 넣지 말라는 글자).
    검사 자체를 못 했으면(시간 초과·답 모양이 깨짐) None — '모두 괜찮아요'로 보이지 않게 한다."""
    names = [n for n in names if (dest / n).exists()]
    if not names:
        return []
    want = "\n".join(f"- {n}: " + _expected_text(orders[n]) for n in names)
    prompt = ("첨부한 그림들을 검사해 주세요. 첨부 순서대로 파일 이름은 " + ", ".join(names) + " 입니다. 그림마다 들어가야 할 글자는 아래와 같습니다.\n" + want +
              "\n\n다시 그려야 하는 그림만 고르세요: 글자가 한 글자라도 틀림·빠짐 / '제목 글자 없음'인데 글자가 있음 / 제목 글자가 인물(머리·얼굴·몸·손)이나 장면의 핵심 물건을 가림 / "
              "주인공 캐릭터가 첫 그림과 확연히 다름 / 다른 인물이 첫 그림의 그 인물과 생김새·옷이 다름 / 실제 사진처럼 보임 / "
              "관객에게 노트북 뒷면이 보이는데 그 뒷면에 코드·글자·숫자·기호·앱 UI가 있음.\n"
              '다른 말 없이 JSON 하나만: {"redo": ["파일이름.png"]}')
    out = image_exec(prompt, [dest / n for n in names])
    m = re.findall(r"\{[^{}]*\"redo\"[^{}]*\}", out or "")
    if not m:
        return None
    try:
        redo = json.loads(m[-1]).get("redo", [])
    except ValueError:
        return None
    return [n for n in redo if n in names]


def save_final(folder: Path, force: bool = False):
    """그린 썸네일.png → 하루 한 개 최종본 content/유튜브썸네일/youtube_thumb_YYYY_MM_DD.png.
    테스트가 아니고 사용자 확인이 끝난 작업만 올린다. 같은 날 다른 폴더가 이미 최종본이면
    덮어쓰지 않는다(바꾸려면 --final). 어느 폴더에서 왔는지는 최종본_출처.json 에 적는다."""
    text = (folder / "원고.md").read_text(encoding="utf-8")
    if "[테스트]" in text or not re.search(rf"^- {re.escape(_approve_key())}:\s*\S", text, re.M):
        print("  [알림] 테스트이거나 사용자 확인 전이라 유튜브 썸네일 최종본으로 올리지 않았어요.", flush=True)
        return None
    day = f"{datetime.now(SEOUL):%Y_%m_%d}"
    final = YT_THUMB_DIR / f"youtube_thumb_{day}.png"
    log = YT_THUMB_DIR / "최종본_출처.json"
    try:
        src = json.loads(log.read_text(encoding="utf-8")) if log.exists() else {}
    except ValueError:
        src = {}
    me = folder.relative_to(ROOT).as_posix()
    if final.exists() and src.get(day) != me and not force:
        print(f"  [알림] 오늘 유튜브 썸네일 최종본이 이미 있어요({src.get(day) or '출처 모름'}). 덮어쓰지 않았어요. "
              "이걸로 바꾸려면 확인 후 --final 로 다시 실행하세요.", flush=True)
        return None
    YT_THUMB_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy(folder / config.WORK_DIR / "썸네일.png", final)
    src[day] = me
    log.write_text(json.dumps(src, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  유튜브 썸네일 최종본: {final.relative_to(ROOT).as_posix()}", flush=True)
    return final


def _busy_alive(busy: Path) -> bool:
    """'그리는 중' 표시를 남긴 프로그램이 아직 살아 있는지. 번호가 없는 옛 표시는 꺼진 작업으로 본다."""
    m = re.search(r"번호 (\d+)", busy.read_text(encoding="utf-8", errors="replace"))
    if not m:
        return False
    try:
        os.kill(int(m.group(1)), 0)
        return True
    except OSError:
        return False


# 명령행 옵션을 읽고 이 파일의 주요 작업을 실행한다.
def main():
    ap = argparse.ArgumentParser(description="대본에 맞춰 카드뉴스·유튜브 그림과 썸네일 그리기")
    ap.add_argument("folder", help="원고.md 가 있는 카드뉴스 날짜 폴더")
    ap.add_argument("--only", help="이 번호(또는 '썸네일')만 다시 그리기. 쉼표로 여러 장 (유튜브_3_1,썸네일)")
    ap.add_argument("--all", action="store_true", help="썸네일 말고 모든 그림을 다시 그리기 (그림체를 바꿀 때)")
    ap.add_argument("--note", help="이번에 다시 그리는 그림에만 붙일 고칠 점")
    ap.add_argument("--final", action="store_true", help="오늘 유튜브 썸네일 최종본을 이 폴더 것으로 바꾸기")
    ap.add_argument("--final-only", action="store_true", help="그리지 않고 이미 그린 썸네일.png 를 최종본으로만 올리기")
    args = ap.parse_args()
    folder = Path(args.folder).resolve()
    if image_ready():   # 그림 AI(OpenAI)를 쓸 수 있는지
        print("[멈춤] " + image_ready())
        sys.exit(1)
    try:
        todo = jobs(folder)
    except (OSError, ValueError) as e:
        print(f"[오류] {e}")
        sys.exit(1)
    dest = folder / config.WORK_DIR   # 날짜 폴더 안 images/
    dest.mkdir(exist_ok=True)
    if args.final_only:
        save_final(folder, force=args.final)
        return
    text = (folder / "원고.md").read_text(encoding="utf-8")
    blog = re.search(r"^- 블로그 글:\s*(\S+\.md)", text, re.M)
    thumb = re.search(r"^- 썸네일:\s*(.+)$", text, re.M)
    blog_thumb = re.search(r"^- 블로그 썸네일:\s*([^/\n]+)", text, re.M)
    region_keyword = blog_thumb.group(1).strip() if blog_thumb else ""
    pre = pre_thumb(blog.group(1)) if blog else None
    identity = f"{region_keyword} / {thumb.group(1)}" if thumb else ""
    same = bool(pre and thumb and current_pre_thumb(pre, identity))
    if same and args.only != "썸네일" and not (dest / "썸네일.png").exists():
        shutil.copy(pre, dest / "썸네일.png")
        print("  유튜브 썸네일: 블로그 썸네일 만들 때 같이 그린 것을 써요.", flush=True)
        save_final(folder, force=args.final)
    if args.only:
        want = {x.strip().removesuffix(".png") + ".png" for x in args.only.split(",") if x.strip()}
        todo = [j for j in todo if j[0] in want]
    elif args.all:
        todo = [j for j in todo if j[0] != "썸네일.png"]
    else:
        todo = [j for j in todo if not (dest / j[0]).exists()]   # 이미 있는 그림은 건너뛴다
    if not todo:
        print("[알림] 그릴 그림이 없어요 (이미 다 있어요).")
        return
    if args.note:
        todo = [(n, o + "\n\n[사용자가 고칠 점 — 꼭 반영]\n" + args.note.strip()) for n, o in todo]
    # 작업 중 표시: 다른 작업이 이 폴더를 지우거나 이어서 하기 전에 본다. 끝나면(실패해도) 지운다
    busy = dest / ".작업중"
    # 사용자가 원고를 확인하기 전에는 그리지 않는다 — 웹을 거치지 않고 이 프로그램을 직접 돌려도
    # (유튜브 썸네일만 다시 그리기는 원고 확인 전에도 된다 — media_build 의 'thumb' 단계와 같게)
    thumb_only = [n for n, _ in todo] == ["썸네일.png"]
    if not thumb_only and not re.search(rf"^- {re.escape(_approve_key())}:", (folder / "원고.md").read_text(encoding="utf-8"), re.M):
        print("[멈춤] 원고 확인 전이에요. 웹에서 대본·카드 원고를 읽고 '확인했어요'를 누른 뒤 그려요.")
        sys.exit(1)
    # 전체 제작(media_build, .제작중)이 이 폴더를 만드는 중이면, 그 제작이 직접 부른 경우가 아닐 때는 손대지 않는다
    import media_build
    lock = folder / ".제작중"
    if media_build.building(folder) and lock.read_text(encoding="utf-8").split()[0] != str(os.getppid()):
        print("[멈춤] 지금 이 폴더로 카드뉴스·영상을 만드는 중이에요. 끝난 뒤에 다시 해 주세요.")
        sys.exit(1)
    # 다른 쪽이 이 폴더를 그리는 중이면 손대지 않는다. 2시간 넘은 표시는 꺼진 작업이 남긴 것으로 본다.
    # '없을 때만 만들기'로 잡아 두 작업이 동시에 들어와도 하나만 그린다
    dest.mkdir(parents=True, exist_ok=True)
    if busy.exists() and (datetime.now().timestamp() - busy.stat().st_mtime >= 2 * 3600 or not _busy_alive(busy)):
        busy.unlink(missing_ok=True)   # 꺼진 작업이 남긴 표시
    try:
        fd = os.open(busy, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        print(f"[멈춤] 다른 작업이 이 폴더에 그림을 그리는 중이에요: {busy.read_text(encoding='utf-8').strip()}")
        sys.exit(1)
    os.write(fd, f"openai_images.py 그리는 중 · 시작 {datetime.now(SEOUL):%Y-%m-%d %H:%M} · 번호 {os.getpid()}\n".encode("utf-8"))
    os.close(fd)
    atexit.register(lambda: busy.unlink(missing_ok=True))
    media_build.unapprove_pics(folder)   # 그림이 하나라도 새로 그려지면 사용자가 다시 보고 그림 확인
    # (원고 확인·잠금을 본 뒤에 원고에 적는다 — 미확인·다른 작업 중이면 원고를 바꾸지 않게)
    text = (folder / "원고.md").read_text(encoding="utf-8")
    # 유튜브 썸네일은 자료/이미지에 실제 사진이 있으면 그 사진을 쓴다(없으면 그림으로).
    # 그림을 시작하기 전에 공통 선택기로 사진을 정하고 정확한 경로를 원고에 기록한다.
    if re.search(r"^- 썸네일:\s*.+$", text, re.M):
        m = re.search(r"^- 유튜브 썸네일 사진:\s*(.+)$", text, re.M)
        photo = ROOT / m.group(1).strip() if m and m.group(1).strip() != "없음" else None
        if not photo or not photo.is_file() or (ROOT / "자료" / "이미지") not in photo.parents:
            import blog_thumb
            photo = blog_thumb.select_photo(text)
            rel = photo.relative_to(ROOT).as_posix() if photo else "없음"
            if m:
                text = re.sub(r"^- 유튜브 썸네일 사진:.*$", f"- 유튜브 썸네일 사진: {rel}", text, count=1, flags=re.M)
            else:
                text = re.sub(r"^(- 썸네일:.*)$", rf"\1\n- 유튜브 썸네일 사진: {rel}", text, count=1, flags=re.M)
            (folder / "원고.md").write_text(text, encoding="utf-8")
            print(f"  유튜브 썸네일 실제 사진: {rel}" + (" (사진이 없어 그림으로 그려요)" if not photo else ""), flush=True)
    # 제작할 이미지 종류에 맞는 참고 사진을 선택한다.
    def ref_for(name):
        if name == "썸네일.png":   # 기준 이미지(있으면) + 고른 실제 사진(있으면)
            text = (folder / "원고.md").read_text(encoding="utf-8")
            m = re.search(r"^- 유튜브 썸네일 사진:\s*(.+)$", text, re.M)
            photo = ROOT / m.group(1).strip() if m and m.group(1).strip() != "없음" else None
            if photo and photo.is_file() and (ROOT / "자료" / "이미지") in photo.parents:
                return thumb_refs(photo)
            return thumb_refs()
        # 첫 그림을 보여 줘서 캐릭터·그림체를 맞춘다 (유튜브 그림은 유튜브_1_1, 옛 방식은 1.png)
        is_youtube = name.startswith("유튜브_")
        first = dest / "유튜브_1_1.png" if is_youtube else dest / "1.png"
        same = dest / (re.sub(r"^유튜브_(\d+).*$", r"\1", name.rsplit(".", 1)[0]) + ".png")
        if is_youtube:
            refs = []
            if name != "유튜브_1_1.png" and first.exists():
                refs.append(first)
            ref = style_ref((folder / "원고.md").read_text(encoding="utf-8"))
            if ref.is_file():   # 그림체·캐릭터 고정 기준 — 있을 때만
                refs.append(ref)
            if name.endswith("_1.png") and TITLE_LAYOUT_REF.is_file():
                refs.append(TITLE_LAYOUT_REF)
            elif name.startswith("유튜브_") and SCENE_BG_REF.is_file():
                refs.append(SCENE_BG_REF)
            return refs or None
        return None if name == first.name else (first if first.exists() else (same if same.exists() else None))

    # 이미지 제작 작업 한 건을 처리한다.
    def one(job):
        name, order = job
        print(f"  그리는 중: {name}", flush=True)
        ok = draw(name, order, ref_for(name), dest)
        print(f"  {'완성' if ok else '실패'}: {name}", flush=True)
        return None if ok else name

    # 밝은 `_2.png` 그림 풀이 REUSE_MIN_POOL 이상 모이면 그리기 전에 비슷한 기존 그림부터 먼저 채운다
    if not args.only and not args.all:
        reused = fill_from_similar(
            folder,
            [n for n, _ in todo if n.startswith("유튜브_") and n.endswith("_2.png")],
            min_score=REUSE_PRE_SCORE,
            min_pool=REUSE_MIN_POOL,
        )
        if reused:
            for name in reused:
                print(f"  기존 그림 먼저 재사용: {name} (images/재사용_그림.txt)", flush=True)
            todo = [j for j in todo if j[0] not in set(reused)]
            if not todo:
                busy.unlink(missing_ok=True)
                print(f"[완료] {dest}")
                return

    # 첫 그림(캐릭터 기준)을 먼저 그리고, 나머지는 3장씩 함께 그린다 (그림이 오래 걸려 속도를 위해)
    head = [j for j in todo if j[0] in ("유튜브_1_1.png", "1.png")][:1]
    rest = [j for j in todo if j not in head]
    failed = [x for x in map(one, head) if x]
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        failed += [x for x in pool.map(one, rest) if x]
    # 다 그린 그림을 OpenAI가 한 번 훑어 제목 오탈자·다른 캐릭터·들어가면 안 되는 글자를 찾고, 그 장만 다시 그린다
    if not args.only:
        orders = dict(todo)
        bad = check(dest, [n for n, _ in todo if n not in failed], orders)
        if bad is None:
            print("  그림 확인: 자동 검사를 못 했어요 — 그림의 글자·캐릭터를 직접 봐 주세요", flush=True)
        elif bad:
            print(f"  OpenAI 확인: 다시 그릴 그림 {', '.join(bad)}", flush=True)
            for name in bad:
                (dest / name).unlink(missing_ok=True)
            with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
                failed += [x for x in pool.map(one, [(n, orders[n]) for n in bad]) if x]
        else:
            print("  OpenAI 확인: 모두 괜찮아요", flush=True)
    if "썸네일.png" in [n for n, _ in todo] and "썸네일.png" not in failed and (dest / "썸네일.png").exists():
        save_final(folder, force=args.final)
    if failed and not args.only:   # 못 그린 그림은 비슷한 기존 그림으로 채운다
        filled = fill_from_similar(folder, [n for n in failed if n.startswith("유튜브_")])
        for name in filled:
            print(f"  기존 그림으로 채움: {name} (images/재사용_그림.txt)", flush=True)
        failed = [n for n in failed if n not in filled]
    if failed:   # 한 장이라도 못 그렸으면 '완료'가 아니라 실패로 끝낸다 — 부르는 쪽이 '다 만들었어요'로 착각하지 않게
        print(f"[멈춤] {dest} — 다시 그려야 할 그림: {', '.join(failed)}", flush=True)
        sys.exit(1)
    print(f"[완료] {dest}")


if __name__ == "__main__":
    main()
