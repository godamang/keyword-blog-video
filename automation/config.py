# -*- coding: utf-8 -*-
# 파일 역할: 여러 프로그램이 공통으로 쓰는 경로, 제작 기준, 문구 설정을 관리한다.
"""
키워드로 블로그·영상 만들기 설정 파일.
여기 값만 바꾸면 만드는 콘텐츠의 유형·모델·분량을 조정할 수 있습니다.
"""

import re
from pathlib import Path

# 모든 AI 일(글·대화·그림·그림 보기·목소리)은 OpenAI API 하나로 한다 (automation/openai_api.py).
# API 열쇠: 환경 변수 OPENAI_API_KEY, 없으면 자료/openai_설정.txt 의 'OPENAI_API_KEY=열쇠' 줄.
OPENAI_MODEL = "gpt-5.4-mini"          # 글·대본·제목·대화 (싼 모델)
OPENAI_VISION_MODEL = "gpt-5.4-mini"   # 그림 보고 답하기 (장면 기획·사진 고르기·그림 글자 검사)
OPENAI_REASONING = "low"               # 생각 깊이 (minimal·low·medium·high). None 이면 모델 기본값
OPENAI_IMAGE_MODEL = "gpt-image-2"   # 그림 그리기 (이 계정에 mini 그림 모델이 없어 기본 모델)
OPENAI_IMAGE_QUALITY = "medium"        # low·medium·high — 높을수록 비싸다
OPENAI_TTS_MODEL = "gpt-4o-mini-tts"   # 영상 목소리
OPENAI_TTS_VOICE = "marin"             # 목소리 이름 (alloy·nova·marin·cedar 등)
OPENAI_TTS_STYLE = "밝고 또렷한 한국어로, 설명하듯 차분하게 읽어 주세요."
OPENAI_TIMEOUT = 600                   # 한 번 호출을 기다리는 최대 시간(초)

# 날짜 폴더 안 만들기 재료(유튜브 그림·카드 재료·영상 목록 json)는 images/ 에, 결과물(카드뉴스·영상·썸네일)만 날짜 폴더 바로 아래.
WORK_DIR = "images"
# 이 날짜 폴더부터 새 규칙: 카드뉴스는 질문·목록 CARD_LINES 줄까지 / 유튜브 대본이 블로그의 3분의 2를 넘으면 그림·영상을 만들지 않고 멈춤.
NEW_RULES_FROM = "2026-11-20"
CARD_LINES = 2


def image_ai() -> str:
    """그림 담당 AI 이름 (화면·기록용)."""
    return "OpenAI"


# 카드뉴스·릴스 아래 로고 그림 (프로젝트 폴더 기준 경로). 비워 두면 로고 없이 만든다.
LOGO_FILE = ""

# 릴스: 카드 한 장이 화면에 머무는 최소 시간(초) — 대본을 다 읽어도 카드 글을 다 읽을 때까지 넘기지 않는다
REELS_CARD_SEC = 6.0

# 금칙어: 글에 있으면 다른 말로 바꿔 쓰고, 남아 있으면 저장·제작을 막는다 (과장·결과보장 표현)
BANNED_WORDS = ["최고", "1등", "유일", "100%", "무조건", "효과 보장", "결과 보장"]

# 블로그 본문 글자 수 (공백·줄바꿈·이미지 자리 제외, 프로그램이 직접 계산)
BODY_LEN_MIN = 1300
BODY_LEN_MAX = 1700

# 하나뿐인 글쓰기 기준 (사용자가 직접 넣는다. 없으면 일반 SEO 원칙으로 쓴다)
SEO_DOC = "docs/블로그_SEO_기준.md"

# 카드뉴스·영상 만들기
# 영상 합치기(imageio-ffmpeg)와 openai 꾸러미가 설치된 파이썬 환경
MEDIA_PYTHON = str(Path.home() / "trendenv" / "bin" / "python")
INFO_CARD_TEMPLATE = "channels/인스타그램/카드뉴스_정보카드_틀.html"   # 카드뉴스·릴스 = 정보 카드형
CARD_DIR = "content/카드뉴스"

# 사용자가 고치기 전 처음 초안. 처음 초안과 고친 글을 나란히 두어 비교한다.
DRAFT_DIR = "content/초안"


# 유튜브 설명란·인스타 캡션 끝에 프로그램이 그대로 붙이는 연락처 (예: 주소·전화·메일·블로그 주소).
# 글은 이 한 곳에서만 고친다. 비워 두면 아무것도 붙이지 않는다.
YT_CONTACT = ""


# 릴스·카드뉴스 캡션 해시태그 맨 끝에 무조건 붙는 태그 (예: ["#내채널"]). 비워 두면 붙이지 않는다.
REELS_FIXED_TAGS = []
INSTA_TAG_MAX = 30   # 인스타는 게시물 하나에 해시태그 30개까지


def with_fixed_tags(caption: str, fixed: list = None) -> str:
    """캡션 끝 해시태그 줄을 한 줄로 모으고, 고정 태그를 (앞에 있던 같은 태그는 빼고) 맨 끝에 붙인다. 전체 INSTA_TAG_MAX 개까지."""
    fixed = fixed if fixed is not None else REELS_FIXED_TAGS
    lines = caption.rstrip().splitlines()
    tags = []
    while lines and (lines[-1].lstrip().startswith("#") or not lines[-1].strip()):
        tags = re.findall(r"#[^\s#,]+", lines.pop()) + tags
    seen, keep = set(fixed), []
    for t in tags:
        if t not in seen:
            seen.add(t)
            keep.append(t)
    keep = keep[:max(0, INSTA_TAG_MAX - len(fixed))] + list(fixed)
    return "\n".join(lines).rstrip() + ("\n\n" + " ".join(keep) if keep else "")


def yt_desc_with_contact(desc: str) -> str:
    """설명란에 YT_CONTACT 를 붙인다(비었으면 그대로, 이미 있으면 다시 붙이지 않는다). 해시태그 줄이 끝에 있으면 그 앞에 넣는다."""
    if not YT_CONTACT:
        return desc.strip()
    lines = desc.replace(YT_CONTACT, "").strip().splitlines()
    tags = []
    while lines and (lines[-1].lstrip().startswith("#") or not lines[-1].strip()):
        tags.insert(0, lines.pop())
    tags = [l for l in tags if l.strip()]
    return "\n".join(lines).rstrip() + "\n\n" + YT_CONTACT + ("\n\n" + "\n".join(tags) if tags else "")


def yt_with_contact(text: str, section: str = "설명란") -> str:
    """원고 파일 전체에서 '## 설명란'(유튜브)·'## 인스타 캡션' 칸에 YT_CONTACT 를 넣는다."""
    m = re.search(rf"(^## {section}[^\n]*\n)(.*?)(?=^## |\Z)", text, re.S | re.M)
    if not m or not YT_CONTACT:
        return text
    return text[:m.start(2)] + yt_desc_with_contact(m.group(2)) + "\n\n" + text[m.end(2):]


def keep_draft(path: Path) -> None:
    """사용자가 웹에서 처음 고쳐 저장하기 직전에 그 파일을 content/초안/ 같은 자리에 한 번만 복사해 둔다.
    이미 있으면 그대로 둔다: 두 번째로 고칠 때 덮어쓰면 처음 초안이 사라져 비교할 수 없다."""
    root = Path(__file__).resolve().parent.parent
    path = Path(path).resolve()
    content = (root / "content").resolve()
    if not path.is_file() or content not in path.parents or (root / DRAFT_DIR).resolve() in path.parents:
        return
    dest = root / DRAFT_DIR / path.relative_to(content)
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")

# 개인정보가 보이는 사진 파일 이름: 바깥 AI로 원본을 보내지 않고 이 컴퓨터에서 흐리게 한 사본만 쓴다 (blog_thumb.shareable)
LETTER_PHOTOS = ()
