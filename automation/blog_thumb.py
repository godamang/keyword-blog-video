# -*- coding: utf-8 -*-
# 파일 역할: 블로그 대표 사진을 고르고 제목 문구를 합성해 썸네일을 저장한다.
"""콘솔과 웹에서 같은 방식으로 네이버 블로그 썸네일을 만든다.

기준 이미지(content/블로그썸네일/blog_thumb_기준.png)와 실제 사진(자료/이미지)은 있으면 쓰고, 없으면 그림으로 그린다.
글자는 카드뉴스 날짜 폴더 원고.md 의 '- 블로그 썸네일: 위 키워드 / 키워드 // 제목 줄 / 제목 줄'.
결과는 content/블로그썸네일/blog_thumb_YYYY_MM_DD.png이며, 같은 날에는 이 최종본 하나를 갱신한다.

사용법 (프로젝트 폴더에서):
    python automation/blog_thumb.py content/카드뉴스/2026-10-28
"""
import argparse
import hashlib
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import openai_images
import config
import media_build

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "content" / "블로그썸네일"
REFERENCE = OUT_DIR / "blog_thumb_기준.png"   # 있으면 레이아웃 기준으로 보여 준다 (없어도 됨)
PHOTO_DIR = ROOT / "자료" / "이미지"            # 직접 넣는 실제 사진 (없으면 그림으로 그림, git에 올리지 않음)
TIMEOUT = 900
SEOUL = ZoneInfo("Asia/Seoul")
RECENT_PHOTO_LIMIT = 20

# (필수 낱말들, 그중 하나라도 있을 낱말들, 사진 파일 이름) — 특정 글에 고정할 실제 사진. 비어 있으면 돌려 가며 고른다.
CONTEXT_PHOTOS = []


def thumb_text(folder: Path):
    """원고.md 의 '- 블로그 썸네일:' → (위 키워드 줄들, 사진 위 제목 줄들)."""
    line = media_build.header((folder / "원고.md").read_text(encoding="utf-8"), "블로그 썸네일")
    if not line or "//" not in line:
        raise ValueError("원고.md 에 '- 블로그 썸네일: 위 키워드 / 키워드 // 제목 줄 / 제목 줄' 줄이 없어요.")
    top, hook = line.split("//", 1)
    return [x.strip() for x in top.split("/") if x.strip()], [x.strip() for x in hook.split("/") if x.strip()]


def final_name(now: datetime = None) -> str:
    """서울 날짜를 쓰는 하루 한 개의 발행용 파일명."""
    now = now or datetime.now(SEOUL)
    return f"blog_thumb_{now:%Y_%m_%d}.png"


def _allowed_images() -> list:
    """자료/이미지 바로 아래 사진 (로고·만든 결과물 제외)."""
    if not PHOTO_DIR.is_dir():
        return []
    return sorted((p for p in PHOTO_DIR.iterdir()
                   if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"}
                   and not p.name.lower().startswith(("logo", "output_"))),
                  key=lambda p: p.name.lower())


def _recently_used_photos(limit: int = RECENT_PHOTO_LIMIT) -> set:
    """최근 원고에 기록된 사진을 찾아 연속 썸네일에서 같은 사진이 반복되지 않게 한다."""
    content = ROOT / "content"
    used = []
    # 사진 줄이 있는 파일만 먼저 찾는다. 모든 긴 원고를 Python으로 여는 것보다 훨씬 빠르다.
    try:
        found = subprocess.run(
            ["rg", "-l", r"^- (썸네일 사진|유튜브 썸네일 사진):", str(content), "-g", "*.md"],
            capture_output=True, text=True, check=False,
        )
        markdown = [Path(line) for line in found.stdout.splitlines() if line]
    except OSError:
        markdown = list(content.glob("*.md"))
        markdown.extend((content / "카드뉴스").glob("*/원고.md"))
    markdown.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    pattern = re.compile(r"^- (?:썸네일 사진|유튜브 썸네일 사진):\s*(.+)$", re.M)
    for path in markdown:
        try:
            values = pattern.findall(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        for value in values:
            rel = Path(value.strip())
            parts = list(rel.parts)
            if parts[:2] == ["자료", "이미지"]:
                rel = Path(*parts[2:])
            candidate = PHOTO_DIR / rel
            if candidate.is_file() and candidate not in used:
                used.append(candidate)
                if len(used) >= limit:
                    return set(used)
    return set(used)


def _rotating_photo(context: str, now: datetime = None):
    """자료/이미지 후보에서 최근 쓰지 않은 사진을 고른다. 사진이 없으면 None(그림으로 그림)."""
    candidates = _allowed_images()
    if not candidates:
        return None
    recent = _recently_used_photos()
    fresh = [p for p in candidates if p not in recent]
    choices = fresh or candidates
    now = now or datetime.now(SEOUL)
    seed = f"{context}\n{now:%Y-%m-%d}"
    number = int.from_bytes(hashlib.sha256(seed.encode("utf-8")).digest()[:8], "big")
    return choices[number % len(choices)]


# 선택한 사진의 상대 경로를 확인하고 실제 파일 경로로 바꾼다.
def _requested_photo(requested: str) -> Path:
    rel = Path(requested)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError("자료/이미지 안의 사진만 사용할 수 있어요.")
    # '자료/이미지/...' 전체 경로와 그 아래 상대 경로를 모두 받는다.
    parts = list(rel.parts)
    if parts[:2] == ["자료", "이미지"]:
        rel = Path(*parts[2:])
    candidate = PHOTO_DIR / rel
    if not candidate.is_file() and len(rel.parts) == 1:
        matches = [p for p in _allowed_images() if p.name == rel.name]
        candidate = matches[0] if len(matches) == 1 else candidate
    if not candidate.is_file() or PHOTO_DIR not in candidate.parents:
        raise ValueError(f"실제 사진을 찾지 못했어요: {requested}")
    return candidate


def select_related_photo(context: str = "", now: datetime = None):
    """확인된 특정 자료를 우선하고, 그 외에는 자료/이미지 전체에서 고른다."""
    compact = re.sub(r"\s+", "", context or "")
    for required, any_of, filename in CONTEXT_PHOTOS:
        if all(word in compact for word in required) and any(word in compact for word in any_of):
            candidate = PHOTO_DIR / filename
            if candidate.is_file():
                return candidate
    # 줄바꿈이 남은 원문으로 판단한다
    return _rotating_photo(context or "", now)


def shareable(photo: Path) -> Path:
    """바깥 AI에 보낼 사진. 손편지(config.LETTER_PHOTOS)는 원본 대신 이 컴퓨터에서 흐리게 한 사본 —
    이름·작은 글씨는 읽히지 않게. 사본은 git에 안 올라가는 자료/ 안에 둔다."""
    if photo.name not in getattr(config, "LETTER_PHOTOS", ()):
        return photo
    from PIL import Image, ImageFilter, ImageOps
    out = PHOTO_DIR.parent / ".가린사본" / (photo.stem + "_가림.jpg")
    if not out.is_file() or out.stat().st_mtime < photo.stat().st_mtime:
        out.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(photo) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.filter(ImageFilter.GaussianBlur(max(im.size) / 250)).save(out, quality=90)
    return out


def select_photo(context: str = "", requested: str = "", now: datetime = None):
    """블로그용 실제 사진을 고른다(없으면 None). 명시한 파일은 자료/이미지 안에서만 허용한다."""
    if requested:
        return _requested_photo(requested)

    return select_related_photo(context, now)


def make(folder: Path) -> Path:
    """카드뉴스 날짜 폴더 원고.md 의 글자로 만들고, 미리보기용으로 폴더에 복사한다."""
    top, hook = thumb_text(folder)
    context = (folder / "원고.md").read_text(encoding="utf-8")
    out = make_from(top, hook, context=context)
    shutil.copy(out, folder / "블로그_썸네일.png")   # 웹 미리보기용
    return out


def make_from(top: list, hook: list = None, title: str = "", context: str = "",
              photo: str = "", dest: Path = None) -> Path:
    """웹·콘솔 공용 진입점. 항상 같은 기준·사진 선택·날짜 파일명을 쓴다."""
    OUT_DIR.mkdir(exist_ok=True)
    context = "\n".join(x for x in (title, context, " ".join(top), " ".join(hook or [])) if x)
    source = select_photo(context, photo)
    return draw(top, hook, title, dest or OUT_DIR / final_name(), source)


def draw(top: list, hook: list, title: str, dest: Path, source_photo) -> Path:
    """OpenAI로 한 장 그려 dest 에 저장한다. source_photo 가 None 이면 아래쪽도 그림으로."""
    name = dest.name
    refs, has_ref = [], REFERENCE.exists()
    if has_ref:
        refs.append(REFERENCE)
    if source_photo:
        safe = shareable(source_photo)   # 손편지는 흐린 사본만 보낸다
        refs.append(safe)
        photo_rule = ("아래쪽 사진은 첨부한 실제 사진(" + ("두 번째" if has_ref else "첫 번째") + " 첨부 그림)만 사용하세요. 다른 사진이나 가상 이미지를 만들지 마세요.\n"
                      "손편지라면 이미 흐리게 가린 사진이에요. 글씨를 또렷하게 되살리거나 새로 쓰지 마세요.\n")
    else:
        photo_rule = "아래쪽에는 제목과 어울리는 밝은 일러스트를 그려 넣으세요(실제 사진처럼 보이게 하지 않음).\n"
    prompt = (
        "네이버 블로그 썸네일 한 장을 그려 주세요.\n"
        + ("첫 번째 첨부 그림(기준 그림)과 같은 레이아웃·비율·오른쪽 정렬·흰색 띠·글자 크기와 획 두께로.\n" if has_ref else
           "정사각형(1:1). 위쪽에 키워드 큰 글자, 가운데 흰색 띠에 제목, 아래쪽에 사진·그림. 글자는 오른쪽 정렬, 굵고 크게.\n")
        + photo_rule +
        "바탕색은 고채도 원색(주황·초록·파랑 등)으로 목록에서 눈에 띄게.\n\n"
        f"[위쪽 키워드 — 줄마다 그대로]\n" + "\n".join(top) + "\n\n"
        + (f"[사진 위 흰 띠 제목 — 줄마다 그대로]\n" + "\n".join(hook) + "\n\n" if hook else
           f"[블로그 제목]\n{title}\n→ 이 제목의 핵심을 질문·반전·결론이 있는 두 줄로 짧게 줄여 흰 띠 제목으로.\n\n")
        + "글자는 위에 적힌 그대로, 한 글자도 틀리지 않게.")
    if not openai_images.image_exec(prompt, refs, save_as=dest, size=(1080, 1080)):
        raise RuntimeError("OpenAI가 썸네일을 만들지 못했어요." + (" " + openai_images.LAST_ERROR if openai_images.LAST_ERROR else ""))
    return dest


# 명령행 옵션을 읽고 이 파일의 주요 작업을 실행한다.
def main():
    ap = argparse.ArgumentParser(description="네이버 블로그 썸네일 만들기")
    ap.add_argument("folder", nargs="?", help="content/카드뉴스/YYYY-MM-DD")
    ap.add_argument("--top", nargs="+", help="위쪽 키워드 줄")
    ap.add_argument("--hook", nargs="+", help="사진 위 흰 배경 제목 줄")
    ap.add_argument("--context", default="", help="사진 선택에 쓸 제목·본문 요약")
    ap.add_argument("--photo", default="", help="자료/이미지 안에서 사용할 실제 사진 파일명")
    args = ap.parse_args()
    if openai_images.image_ready():
        print("[오류] " + openai_images.image_ready())
        sys.exit(1)
    try:
        if args.folder:
            out = make(Path(args.folder).resolve())
        elif args.top and args.hook:
            out = make_from(args.top, args.hook, context=args.context, photo=args.photo)
        else:
            ap.error("folder 또는 --top과 --hook을 함께 넣어 주세요.")
        print(f"[완료] {out}")
    except (OSError, ValueError, RuntimeError) as e:
        print(f"[오류] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
