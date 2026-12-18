# -*- coding: utf-8 -*-
# 파일 역할: 승인된 원고를 읽어 그림, 카드뉴스, 영상, 썸네일을 단계별로 제작한다.
"""카드뉴스 날짜 폴더 하나로 그림 → 카드뉴스 → 블로그 썸네일 → 유튜브 영상 → 릴스를 한 번에 만든다.

카드뉴스·영상 만드는 순서를 프로그램으로 옮겼다. 콘솔과 웹(/api/media-build)이 같은 이 파일을 쓴다.
원고.md 머리의 '- 블로그 글:'·'- 유튜브 대본:' 줄로 바탕 글과 대본을 찾는다.

사용법 (프로젝트 폴더에서):
    python automation/media_build.py content/카드뉴스/2026-10-28                 # 그림 → 카드뉴스 → 유튜브 영상
    python automation/media_build.py content/카드뉴스/2026-10-28 --step cards    # 카드만 (images·cards·blogthumb·video·reels·thumb)
"""
import argparse
import datetime
import glob
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import sys
from pathlib import Path

import config

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
TEL = getattr(config, "TEL", "")   # 마지막 카드·릴스 장면에 넣을 전화번호 (비우면 넣지 않음)
PIC = config.WORK_DIR   # 날짜 폴더 안 만들기 재료 자리


# 진행 메시지를 즉시 출력해 웹 화면에서도 진행 상황을 볼 수 있게 한다.
def say(msg: str):
    print(msg, flush=True)


# ───────────────────────── 원고 읽기 ─────────────────────────

# 원고의 지정된 항목 이름에 해당하는 값을 찾는다.
def header(text: str, key: str) -> str:
    m = re.search(rf"^- {key}:\s*(.+)$", text, re.M)
    return m.group(1).strip() if m else ""


def pics_approved(text: str) -> str:
    """'그림 확인'이 유효하면 그 날짜, 아니면 빈 글자 — 원고 확인이 있고, 그림 확인이 원고 확인보다 앞서지 않을 때만
    (원고 확인보다 먼저 한 그림 확인은 무효. 프로그램 검수 2026-11-15)."""
    ok, pics = header(text, "사용자 확인"), header(text, "그림 확인")
    return pics if ok and pics and pics[:10] >= ok[:10] else ""


# 원고 안의 강조 표시를 HTML 표시로 변환한다.
def _inline(s: str, tag: str = "b") -> str:
    # **강조** → <b>강조</b> (제목은 <em>). 카드에 [근거: SRC-000] 같은 표시는 보이지 않게 뺀다
    s = re.sub(r"\s*\[근거[^\]]*\]", "", s)
    s = re.sub(r"\*\*(.+?)\*\*", rf"<{tag}>\1</{tag}>", html.escape(s, quote=False))
    # __파란 글씨__
    return re.sub(r"__(.+?)__", r'<span class="blue">\1</span>', s)


def card_sections(text: str) -> list:
    """원고.md 의 '### N. …' 카드 블록마다 {키: 값}."""
    body = text.split("## 카드", 1)[-1].split("## 인스타 캡션", 1)[0]
    out = []
    for sec in re.split(r"^### ", body, flags=re.M)[1:]:
        d = {}
        for k, v in re.findall(r"^- ([^:\n]+):\s*(.+)$", sec, re.M):
            d[k.strip()] = v.strip()
        out.append(d)
    return out


# 카드뉴스에 섞어 쓸 실제 사진 — 원고의 '- 실제 사진: 카드뉴스용/…' 줄 (2026-11-14부터 카드뉴스용 폴더만).


def pick_photos(secs: list, text: str = "") -> dict:
    """카드 번호 → 쓸 실제 사진 파일 이름. 한 카드뉴스 안에서 같은 사진을 두 번 쓰지 않는다.
    고를 사진이 적은 종류부터 정해야 서로 사진을 빼앗지 않는다. 남은 사진이 없으면 그 카드는 그림으로."""
    want = [(i, d["실제 사진"].strip()) for i, d in enumerate(secs, 1) if d.get("실제 사진")]
    # '- 실제 사진:'에는 종류 또는 OpenAI가 고른 파일(자료/이미지 안 경로, 2026-11-14)이 온다.
    # 사용자가 허락한 카드뉴스용 폴더 사진만 쓴다 — 옛 원고의 종류 이름이나 폴더 밖 경로는 쓰지 않고 그림으로
    pick_dir = (ROOT / "자료" / "이미지" / "카드뉴스용").resolve()
    # '카드뉴스용/../다른사진'처럼 폴더 밖으로 나가는 경로는 막는다
    inside = lambda k: (ROOT / "자료" / "이미지" / k).resolve().is_relative_to(pick_dir)
    files = lambda k: [k] if k.startswith("카드뉴스용/") and inside(k) and (ROOT / "자료" / "이미지" / k).is_file() else []
    have = {i: [x for x in files(k) if (ROOT / "자료" / "이미지" / x).exists()]
            for i, k in want}
    picks, used = {}, set()
    for i, k in sorted(want, key=lambda w: (len(have[w[0]]), w[0])):
        free = [x for x in have[i] if x not in used]
        if free:
            picks[i] = free[0]
            used.add(free[0])
        elif have[i]:
            say(f"   [주의] 카드 {i}: '실제 사진: {k}' 사진이 다른 카드와 겹쳐 그림으로 대신해요.")
        else:   # 카드뉴스용 폴더 밖이거나 파일이 없으면 그림으로 (말없이 바뀌지 않게 알린다)
            say(f"   [주의] 카드 {i}: '실제 사진: {k}'은 자료/이미지/카드뉴스용/에 있는 사진이 아니라 그림으로 대신해요.")
    return picks


def real_photo(folder: Path, name: str, n: int):
    """고른 실제 사진을 카드 모양으로 잘라 폴더에 둔다 → 카드에서 쓸 상대 경로. 없으면 None."""
    from PIL import Image, ImageOps
    src = ROOT / "자료" / "이미지" / name
    if not src.exists():
        return None
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    w, h = im.size
    # 카드(1080×1350) 모양으로 잘라 카드 전체에 깐다 (2026-10-29: 16:9로 자르면 위쪽만 차고 가운데가 비었다)
    ch = min(h, round(w * 1350 / 1080))
    cw = min(w, round(ch * 1080 / 1350))
    im = im.crop(((w - cw) // 2, (h - ch) // 3, (w - cw) // 2 + cw, (h - ch) // 3 + ch)).resize((1080, 1350))
    out = folder / "사진" / f"카드{n}.jpg"
    out.parent.mkdir(exist_ok=True)
    im.save(out, quality=90)
    return f"사진/{out.name}"


def _chapter_pic(folder: Path, d: dict, i: int) -> str:
    """카드의 '- 그림: 챕터 N' → 그 챕터의 글자 없는 유튜브 그림(둘째 그림부터, 없으면 첫 그림) 상대 경로. 없으면 ''."""
    pick = re.sub(r"[^\w가-힣.]", "", d.get("그림", ""))
    ch = re.fullmatch(r"챕터(\d+)", pick)
    if ch:
        n = ch.group(1)
        # 글자 없는 둘째 그림 → 없으면 제목 있는 첫 그림
        later = sorted(folder.glob(f"{PIC}/유튜브_{n}_*.png"), key=lambda p: int(p.stem.rsplit("_", 1)[1]))
        pick = next((p.name for p in later if not p.stem.endswith("_1")), f"유튜브_{n}_1.png")
    f = folder / PIC / (pick or f"유튜브_{i}_1.png")
    return f"{PIC}/{f.name}" if f.exists() else ""


def _title_lines(h: str) -> str:
    """제목을 두 줄로 나눌 자리: 쉼표 뒤, 없으면 강조(<em>) 바로 앞 (시험본 2026-11-12 모양 — 낱말 중간에서 줄이 바뀌지 않게)."""
    if "<br>" in h:
        return h
    m = re.search(r"[,，]\s*", h)
    if m and 0 < len(re.sub(r"<[^>]+>", "", h[:m.start()])) <= 14 and m.start() < len(h) - 2:
        return h[:m.start() + 1] + "<br>" + h[m.end():]
    k = h.find("<em>")
    # 강조 앞부분이 한 줄(12자 안팎)을 넘으면 억지로 끊지 않는다 — "…처음에는 / 어떻게 / 준비가…"처럼 세 줄이 되지 않게 (2026-11-12)
    return h[:k].rstrip() + "<br>" + h[k:] if 0 < len(re.sub(r"<[^>]+>", "", h[:k]).strip()) <= 12 else h


def info_card_data(folder: Path) -> list:
    """정보 카드형 카드뉴스 틀(카드뉴스_정보카드_틀.html)에 넣을 데이터.
    원고 카드 줄: 태그 · 제목 · 작은 글 · 질문(a / b / c) · 목록(a / b / c) · 숫자(이름 값단위 / …) · 숫자 설명 ·
    비교(왼쪽 제목: 글 / 오른쪽 제목: 글) · 아래(한 줄 요약) · 그림(챕터 N)."""
    text = (folder / "원고.md").read_text(encoding="utf-8")
    secs = card_sections(text)
    picks = pick_photos(secs, text)
    logo = ROOT / config.LOGO_FILE
    split = lambda v: [x.strip() for x in v.split(" / ") if x.strip()]
    cards = []
    for i, d in enumerate(secs, 1):
        last = i == len(secs)
        c = {"kind": "dark" if i == 1 or last else "", "tag": _inline(d.get("태그", "")), "h": _title_lines(_inline(d.get("제목", ""), "em"))}
        if d.get("작은 글"):
            c["sub"] = _inline(d["작은 글"])
        if d.get("질문"):
            c["q"] = [_inline(x) for x in split(d["질문"])]
        if d.get("목록"):
            c["li"] = [_inline(x) for x in split(d["목록"])]
        if d.get("숫자"):   # '서울대 4건 / UNIST 6건' → 이름 · 숫자 · 단위
            nums = []
            for x in split(d["숫자"])[:3]:
                # '90% 이상'처럼 숫자 뒤 꾸밈말도 단위로 (없으면 글 전체가 큰 숫자 자리로 들어가 칸 밖으로 넘침, 2026-11-20)
                m = re.match(r"^(.*?)\s*([\d.,]+)\s*(\S*(?:\s*(?:이상|이하|미만|초과|넘게|안팎|내외|정도))?)$", x)
                nums.append({"k": html.escape(m.group(1)), "v": m.group(2), "u": html.escape(m.group(3))} if m else {"k": "", "v": html.escape(x), "u": ""})
            c["nums"] = nums
        if d.get("숫자 설명"):
            c["note"] = _inline(d["숫자 설명"])
        if d.get("비교"):
            pair = []
            for x in split(d["비교"])[:2]:
                h, _, t = x.partition(":")
                pair.append({"h": _inline(h.strip()), "t": _inline(t.strip())})
            if len(pair) == 2:
                c["vs"] = pair
        tip = d.get("아래") or d.get("작은 글(아래)") or ""
        if folder.name[:10] >= config.NEW_RULES_FROM:   # 질문·목록 2줄까지, '!' 요약 줄 없음
            for k in ("q", "li"):
                if c.get(k):
                    c[k] = c[k][:config.CARD_LINES]
            tip = ""
        if tip:
            c["tip"] = _inline(tip)
        photo = real_photo(folder, picks[i], i) if i in picks else None   # '실제 사진'을 고른 카드는 챕터 그림 대신 사진 (2026-11-14)
        img = photo or _chapter_pic(folder, d, i)
        if img:
            c["img"] = img
            c["photo"] = bool(photo)
        if logo.is_file():
            c["logo"] = logo.as_uri()
        if last:   # 전화번호는 마지막 장에만
            if TEL:
                c["tel"] = TEL
        cards.append(c)
    return cards


# ───────────────────────── 1. 그림 (OpenAI) ─────────────────────────

def waiting_plan(folder: Path) -> bool:
    """유튜브 대본에 OpenAI가 정할 그림 자리표시자가 남아 있으면 True."""
    text = (folder / "원고.md").read_text(encoding="utf-8")
    yt = ROOT / header(text, "유튜브 대본")
    return bool(header(text, "유튜브 대본") and yt.is_file() and HOLD_YT.search(yt.read_text(encoding="utf-8")))


# 사용자 확인 후 OpenAI가 유튜브 그림 장면만 정한다. 카드뉴스·릴스 그림은 여기서 만들지 않는다.
HOLD_YT = re.compile(r"^\(그림:[ \t]*AI 기획\)[ \t]*$", re.M)


def _yt_slots(script: str) -> list:
    """대본의 '(그림: AI 기획)' 자리마다 (챕터 이름, 그 자리부터 다음 그림 자리 전까지 읽는 말)."""
    slots, chapter = [], ""
    lines = script.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("### "):
            chapter = line[4:].strip()
        if HOLD_YT.match(line):
            said = []
            for nxt in lines[i + 1:]:
                if HOLD_YT.match(nxt) or nxt.startswith("#") or nxt.startswith("(그림"):
                    break
                if nxt.strip():
                    said.append(nxt.strip())
            slots.append((chapter, " ".join(said)))
    return slots


def step_plan(folder: Path) -> bool:
    """OpenAI가 유튜브 그림의 장면만 정해 유튜브 대본에 적는다."""
    import openai_images
    src = folder / "원고.md"
    text = src.read_text(encoding="utf-8")
    yt = ROOT / header(text, "유튜브 대본") if header(text, "유튜브 대본") else None
    yt_text = yt.read_text(encoding="utf-8") if yt and yt.is_file() else ""
    slots = _yt_slots(yt_text)
    if not slots:
        return True
    if openai_images.image_ready():   # 그림 담당 AI
        say("   [멈춤] " + openai_images.image_ready())
        return False
    say(f"⓪ OpenAI가 유튜브 원고를 읽고 그림 장면을 정하는 중… ({len(slots)}장, 3~10분)")
    yt_list = "\n".join(f"Y{i}. [{ch}] {said}" for i, (ch, said) in enumerate(slots, 1))
    prompt = f"""당신은 유튜브 그림 장면 기획 담당입니다. 사용자가 확인한 유튜브 대본을 읽고
각 '(그림: AI 기획)' 자리를 한 장면으로 구체화하세요. 장면은 영상의 설명을 돕고, 원고에 없는 사실이나 문구를 추가하지 않습니다.

[기준]
- 장면 설명은 한 줄(40~90자)로 씁니다: 배경·인물·표정·행동·소품·구도.
- 주인공 캐릭터와 밝은 크림색(#FAF6EC)·연노랑(#FDE876) 바탕 그림체를 유지합니다. 실제 사진은 장면 삽화로 바꾸지 않습니다.
- 다른 인물이 등장하면 장면마다 같은 생김새로 그립니다.
- 제목이나 장면에 없는 글자는 넣지 않습니다.
- 파일을 만들거나 고치지 말고, 장면 문장만 반환합니다.

[유튜브 그림 자리 (번호. [챕터] 그 그림이 나오는 동안 읽는 말)]
{yt_list or "(없음)"}

다른 말 없이 JSON 하나만 출력하세요:
{{"youtube": {{"1": "장면"}}}}
Y1부터 Y{len(slots)}까지 모두 채우세요."""
    plan = None
    for attempt in range(2):
        out = openai_images.image_exec(prompt)
        if not out and openai_images.LAST_ERROR:
            say("   [오류] " + openai_images.LAST_ERROR)
            return False
        m = re.search(r"\{.*\}", out, re.S)
        try:
            plan = json.loads(m.group(0)) if m else None
        except ValueError:
            plan = None
        ok = plan and all(str(i) in plan.get("youtube", {}) for i in range(1, len(slots) + 1))
        if ok:
            break
        say("   OpenAI 답이 모자라 한 번 더 물어보는 중…")
        plan = None
    if not plan:
        say("   [오류] OpenAI에게서 장면을 다 받지 못했어요. 버튼을 다시 눌러 주세요.")
        return False

    # 문자열의 연속 공백과 양끝 따옴표를 정리한다.
    def clean(x) -> str:
        return re.sub(r"\s+", " ", str(x or "")).strip().strip('"')

    it = iter(range(1, len(slots) + 1))
    yt.write_text(HOLD_YT.sub(lambda _: f"(그림: {clean(plan['youtube'].get(str(next(it)))) or 'AI 기획'})", yt_text),
                  encoding="utf-8")
    left = waiting_plan(folder)
    say("   장면을 다 적었어요." if not left else "   [주의] 아직 정하지 못한 그림 자리가 있어요.")
    return not left


# 원고를 바탕으로 이미지 제작 단계를 실행한다.
def step_images(folder: Path):
    # 실제 사진은 그림과 같이 '그림 확인' 전에 고른다 — 사용자가 그림 창에서 사진까지 보고 확인한다
    t = (folder / "원고.md").read_text(encoding="utf-8")
    if not re.search(r"^- 실제 사진:", t, re.M) and not header(t, "실제 사진 없음"):
        plan_photos(folder)
    say("① 그림 그리기 (OpenAI) — 없는 그림만 그려요. 한 장에 1~3분")
    yt = ROOT / header((folder / "원고.md").read_text(encoding="utf-8"), "유튜브 대본")
    # 글 작가는 그림 자리에 'AI 기획'만 남긴다. OpenAI가 원고를 읽고 실제 장면으로 바꾸기 전에는 그리지 않는다
    #
    hold = "AI 기획"
    yt_text = yt.read_text(encoding="utf-8") if yt.is_file() else ""
    if re.search(rf"^\(그림:\s*{hold}\)\s*$", yt_text, re.M):
        say(f"   [멈춤] 아직 '{hold}' 자리가 있어요. OpenAI가 원고를 읽고 장면을 정해 적은 뒤에 그림을 만들어요.")
        return False
    if yt.is_file():
        youtube_json(folder, yt)   # 유튜브 그림 목록(유튜브_그림.json)을 먼저 만든다
    subprocess.run([sys.executable, "-u", str(HERE / "openai_images.py"), str(folder)], check=False)
    # 실패해도 '완료'로 보이지 않게 계획(유튜브_그림.json)과 실제 그림을 맞춰 본다 (프로그램 검수 2026-11-13)
    left = pics_to_redo(folder)
    if left:
        say(f"   [주의] 못 그린 그림 {len(left)}장: {', '.join(left)}")
        return False
    return True


# ───────────────────────── 2. 카드뉴스 ─────────────────────────

# 화면 캡처에 사용할 크롬 실행 파일을 찾는다.
def chrome() -> str:
    found = sorted(glob.glob(str(Path.home() / ".cache/ms-playwright/chromium_headless_shell-*/"
                                "chrome-headless-shell-linux64/chrome-headless-shell")))
    return found[-1] if found else (shutil.which("chromium") or shutil.which("google-chrome") or "")


# 지정한 크기로 HTML 페이지를 캡처하여 이미지로 저장한다.
def shot(page: Path, out: Path, w: int, h: int, hash_: str = ""):
    exe = chrome()
    if not exe:
        raise RuntimeError("카드를 그림으로 찍을 브라우저를 찾지 못했어요.")
    subprocess.run([exe, "--headless", "--no-sandbox", "--hide-scrollbars", "--allow-file-access-from-files",
                    f"--window-size={w},{h}", "--virtual-time-budget=6000", f"--screenshot={out}",
                    page.as_uri() + hash_], capture_output=True, check=False, timeout=120)


def yt_too_long(folder: Path) -> str:
    """새 규칙 폴더에서 유튜브 대본이 블로그의 3분의 2(+여유)를 넘으면 사용자가 읽을 이유 한 줄, 아니면 빈 글자."""
    if folder.name[:10] < config.NEW_RULES_FROM:
        return ""
    import video_script
    text = (folder / "원고.md").read_text(encoding="utf-8")
    yt, bp = header(text, "유튜브 대본"), header(text, "블로그 글")
    if not yt or not bp or not (ROOT / yt).is_file() or not (ROOT / bp).is_file():
        return ""
    body = video_script.blog_parts(ROOT / bp)[1]
    n, (lo, hi) = video_script.script_len((ROOT / yt).read_text(encoding="utf-8")), video_script.yt_len(body)
    if n <= hi + video_script.YT_LEN_TOL:
        return ""
    return (f"유튜브 대본이 {n:,}자로 블로그의 3분의 2({lo:,}~{hi:,}자)보다 길어요. "
            "웹에서 대본을 줄이거나 '대본 다시 쓰기'를 누른 뒤 다시 만들어 주세요.")


def file_date(folder: Path) -> str:
    """파일 이름에 넣을 날짜 2026_11_03 (폴더 날짜, 없으면 오늘)."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", folder.name)
    return "_".join(m.groups()) if m else datetime.date.today().strftime("%Y_%m_%d")


def card_name(i: int, folder: Path) -> str:
    """카드뉴스 i번째 장의 파일 이름: card_2026_11_03_01.png (한글 파일명은 검색이 안 되어 영어로)."""
    return f"card_{file_date(folder)}_{i:02d}.png"


# 카드 데이터를 HTML 틀에 넣어 렌더링용 페이지를 만든다.
def _page(folder: Path, name: str, template: str, cards: list) -> Path:
    tpl = (ROOT / template).read_text(encoding="utf-8")
    data = "<script>window.CARDS = " + json.dumps(cards, ensure_ascii=False) + ";</script>"
    page = folder / PIC / name
    page.parent.mkdir(exist_ok=True)
    # 재료 폴더(images/) 안에 두되 그림·사진 주소는 날짜 폴더 기준으로 읽게 (<base href="../">)
    tpl = tpl.replace("<head>", '<head><base href="../">', 1) if "<head>" in tpl else '<base href="../">' + tpl
    page.write_text(tpl.replace('<div id="root"></div>', '<div id="root"></div>\n' + data, 1), encoding="utf-8")
    return page


# 원고에 지정된 실제 사진 항목 수를 센다.
def photo_count(folder: Path) -> int:
    return len(re.findall(r"^- 실제 사진:", (folder / "원고.md").read_text(encoding="utf-8"), re.M))


def photos_needed(folder: Path) -> str:
    """그림 확인 전에 사용자가 사진을 정해야 하면 그 이유, 아니면 빈 글자 — 사진이 2장 미만이고 '사진 없이 진행'도 안 눌렀을 때."""
    text = (folder / "원고.md").read_text(encoding="utf-8")
    if header(text, "실제 사진 없음") or photo_count(folder) >= 2 or not photo_pool(text):
        return ""
    return f"카드에 넣을 실제 사진이 {photo_count(folder)}장이에요(기준 2~3장). '사진 다시 고르기' 또는 '사진 없이 진행'을 먼저 눌러 주세요."


def redo_photos(folder: Path) -> bool:
    """사진 다시 고르기: 고른 사진·'사진 없이 진행' 표시를 지우고 OpenAI가 다시 고른다. 사진이 바뀌니 그림 확인도 푼다."""
    p = folder / "원고.md"
    p.write_text(re.sub(r"^- (?:실제 사진|실제 사진 없음):.*\n", "", p.read_text(encoding="utf-8"), flags=re.M), encoding="utf-8")
    for old in (folder / "사진").glob("카드*.jpg") if (folder / "사진").is_dir() else []:
        old.unlink()
    unapprove_pics(folder)
    return plan_photos(folder)


def no_photos(folder: Path):
    """사진 없이 진행: 사용자가 고른 것으로 남기고, 고른 사진이 있으면 지운다."""
    p = folder / "원고.md"
    p.write_text(re.sub(r"^- 실제 사진:.*\n", "", p.read_text(encoding="utf-8"), flags=re.M), encoding="utf-8")
    for old in (folder / "사진").glob("카드*.jpg") if (folder / "사진").is_dir() else []:
        old.unlink()
    approve(folder, "실제 사진 없음")
    unapprove_pics(folder)   # 사진이 빠져 사용자가 본 화면과 달라졌으니 그림 확인도 푼다


def approve_problems(folder: Path) -> list:
    """원고 확인 전에 막을 것: 카드·릴스 번호, 원고·대본의 금칙어 (금칙어는 무조건 차단 — 프로그램 검수 2026-11-14)."""
    import daily_marketing
    text = (folder / "원고.md").read_text(encoding="utf-8")
    yt = ROOT / header(text, "유튜브 대본") if header(text, "유튜브 대본") else None
    yt_text = yt.read_text(encoding="utf-8") if yt and yt.is_file() else ""
    out = card_problems(text)
    if not yt_text:
        out.append("유튜브 대본 파일이 없어요('- 유튜브 대본:' 줄 확인)")
    if yt_text:   # 유튜브 대본: 챕터 수·그림 자리 수
        import video_script
        body = yt_text.split("## 전체 대본", 1)[-1].split("## 설명란", 1)[0]
        chapters = len(re.findall(r"^###\s", body, re.M))
        if chapters != video_script.CHAPTERS:
            out.append(f"유튜브 대본 챕터가 {chapters}개예요({video_script.CHAPTERS}개여야 해요)")
        for x in video_script.pic_issues(body):   # 챕터마다 2장, 모두 24장
            out.append(f"유튜브 대본 그림 자리가 {x['quote']}예요(챕터마다 {video_script.PICS_PER_CHAPTER}개, 모두 {video_script.YT_MIN_PICS}개)")
    banned = daily_marketing.banned_found(text.split("## 만든 기록", 1)[0] + "\n" + yt_text.split("## 만든 기록", 1)[0])
    if banned:
        out.append("금칙어를 고쳐 주세요: " + ", ".join(banned))
    return out


def card_problems(text: str) -> list:
    """카드 칸 '### 1.'~'### 8.'과 릴스 대본 '1:'~'8:'이 빠짐·겹침 없이 다 있는지. 문제 목록(없으면 빈 목록)."""
    want = list(range(1, CARD_COUNT + 1))
    nums = [int(x) for x in re.findall(r"^###\s*(\d+)\.", _card_block(text)[1], re.M)]
    reels = [int(x) for x in re.findall(r"^(\d+):", text.split("## 릴스 대본", 1)[1].split("\n## ", 1)[0], re.M)] if "## 릴스 대본" in text else []
    out = []
    if sorted(nums) != want:
        out.append(f"카드 번호가 1~{CARD_COUNT}이 아니에요({', '.join(map(str, nums)) or '없음'})")
    # 같은 번호가 이어진 줄은 한 장면(reels_scenes)이라 괜찮고, 떨어져서 다시 나오면 장면이 늘어나 걸린다
    scenes = [n for k, n in enumerate(reels) if k == 0 or reels[k - 1] != n]
    if scenes != want:
        out.append(f"릴스 대본 번호가 1~{CARD_COUNT} 차례대로가 아니에요({', '.join(map(str, scenes)) or '없음'})")
    return out


PHOTO_EXT = (".jpg", ".jpeg", ".png")


def photo_pool(text: str) -> list:
    """카드뉴스에 쓸 실제 사진 (자료/이미지 안 상대 경로)."""
    # 사용자가 카드뉴스에 써도 된다고 골라 넣은 사진만 (자료/이미지/카드뉴스용/ —
    # 개인 자료가 외부 AI로 가지 않게).
    base, pick = ROOT / "자료" / "이미지", ROOT / "자료" / "이미지" / "카드뉴스용"
    dirs = [pick]
    out = []
    for d in dirs:
        for f in sorted(d.glob("*")) if d.is_dir() else []:
            if f.suffix.lower() in PHOTO_EXT and "logo" not in f.name.lower():
                out.append(f.relative_to(base).as_posix())
    return out


def _contact_sheets(paths: list, tmp: Path) -> list:
    """사진들을 번호 붙인 모음 그림(한 장에 6×5=30장)으로 만든다 — OpenAI가 한눈에 보고 고르게."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    base, tile, cols, rows = ROOT / "자료" / "이미지", 260, 6, 5
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
    except OSError:
        font = ImageFont.load_default()
    sheets = []
    for start in range(0, len(paths), cols * rows):
        sheet = Image.new("RGB", (cols * tile, rows * tile), "white")
        draw = ImageDraw.Draw(sheet)
        for k, rel in enumerate(paths[start:start + cols * rows]):
            try:
                im = ImageOps.exif_transpose(Image.open(base / rel)).convert("RGB")
            except OSError:
                continue
            im = ImageOps.fit(im, (tile - 8, tile - 8))
            x, y = (k % cols) * tile + 4, (k // cols) * tile + 4
            sheet.paste(im, (x, y))
            n = str(start + k + 1)
            draw.rectangle((x, y, x + 24 + 22 * len(n), y + 44), fill="black")
            draw.text((x + 8, y + 4), n, fill="yellow", font=font)
        out = tmp / f"사진모음_{len(sheets) + 1}.jpg"
        sheet.save(out, quality=85)
        sheets.append(out)
    return sheets


def plan_photos(folder: Path) -> bool:
    """OpenAI가 실제 사진 모음을 보고 8장 중 2~3장에 쓸 사진을 골라 원고 카드에 '- 실제 사진: 파일'로 적는다."""
    import openai_images
    src = folder / "원고.md"
    text = src.read_text(encoding="utf-8")
    pool = photo_pool(text)
    secs = card_sections(text)
    if not pool:
        say("   [주의] 자료/이미지/카드뉴스용/ 폴더에 사진이 없어 카드는 그림으로 만들어요. 쓸 사진을 그 폴더에 넣어 주세요.")
        return False
    if not secs:
        say("   [주의] 실제 사진을 고르지 못했어요(카드 원고가 없음). 카드는 그림으로 만들어요.")
        return False
    say(f"   OpenAI가 실제 사진 {len(pool)}장을 보고 카드에 넣을 사진을 고르는 중… (1~3분)")
    cards = "\n".join(f"{i}. [{d.get('태그', '')}] {d.get('제목', '')} — {d.get('목록') or d.get('작은 글') or d.get('아래') or ''}"
                      for i, d in enumerate(secs, 1))
    prompt = f"""당신은 카드뉴스의 사진 담당입니다. 첨부한 사진 모음은 사용자가 넣은 실제 사진이고, 사진마다 왼쪽 위에 번호가 있습니다.
아래 카드뉴스 {len(secs)}장 중 실제 사진이 가장 잘 어울리는 카드 2~3장을 고르고, 카드마다 가장 맞는 사진 번호 하나를 고르세요.

[기준]
- 실제 모습·실제 물건·실제 장소처럼 '실제로 이렇게 한다'를 보여 주는 카드에 씁니다. 표지(1번)와 마지막 안내 카드({len(secs)}번)는 고르지 않습니다.
- 사진이 카드 내용과 관계없으면 억지로 넣지 않습니다(그때는 2장만). 같은 사진을 두 카드에 쓰지 않습니다.
- 흐리거나, 글자·개인정보(이름·전화번호·주소)가 크게 보이거나, 얼굴이 정면으로 크게 나온 사진은 고르지 않습니다.
- 특정 후기·사례의 증거처럼 보이게 연결하지 않습니다.

[카드]
{cards}

다른 말 없이 JSON 하나만: {{"photos": {{"카드번호": 사진번호}}}}"""
    import openai_images
    if openai_images.image_ready():   # 그림 담당 AI
        say("   [멈춤] " + openai_images.image_ready())
        return False
    with tempfile.TemporaryDirectory() as tmp:
        out = openai_images.image_exec(prompt, _contact_sheets(pool, Path(tmp)))
    if not out and openai_images.LAST_ERROR:
        say("   [주의] 사진을 고르지 못해 그림으로 만들어요: " + openai_images.LAST_ERROR)
        return False
    m = re.findall(r"\{[^{}]*\"photos\"\s*:\s*\{[^{}]*\}[^{}]*\}", out or "")
    try:
        got = json.loads(m[-1])["photos"] if m else {}
    except (ValueError, KeyError, TypeError):
        got = {}
    picks, used = {}, set()
    for card, num in got.items():
        try:
            card, num = int(card), int(num)
        except (TypeError, ValueError):
            continue
        if 1 < card < len(secs) and 1 <= num <= len(pool) and num not in used:
            picks[card] = pool[num - 1]
            used.add(num)
    picks = dict(sorted(picks.items())[:3])
    if not picks:
        say("   [주의] OpenAI가 고른 사진을 읽지 못해 이번 카드는 그림으로 만들어요.")
        return False
    head, body, tail = _card_block(text)
    for card, rel in picks.items():   # 그 카드의 '- 제목:' 줄 바로 아래에 '- 실제 사진:'
        body = re.sub(rf"(^###\s*{card}\.[^\n]*\n(?:(?!^###).*\n)*?^- 제목:.*$)", lambda mm: mm.group(1) + f"\n- 실제 사진: {rel}",
                      body, count=1, flags=re.M)
    src.write_text(head + "\n" + body.strip() + "\n\n" + tail, encoding="utf-8")
    for old in (folder / "사진").glob("카드*.jpg") if (folder / "사진").is_dir() else []:
        old.unlink()
    for card, rel in picks.items():   # 그림 창에서 미리 보이게 카드 모양으로 잘라 둔다 (사진/카드N.jpg)
        real_photo(folder, rel, card)
    say("   실제 사진: " + ", ".join(f"카드 {c} ← {r}" for c, r in picks.items()))
    if len(picks) < 2:
        say(f"   [주의] 어울리는 실제 사진을 {len(picks)}장만 골랐어요(기준 2~3장). 그림 창에서 보고 이대로 괜찮으면 그림 확인을 눌러 주세요.")
    return True


CARD_COUNT = 8   # 카드뉴스·릴스 8장


# 카드뉴스 원고를 화면 틀에 맞춰 이미지로 만든다.
def step_cards(folder: Path):
    say("② 카드뉴스 만들기 (정보 카드형) · 릴스 화면")
    # 카드뉴스는 정보 카드형 틀, 릴스 화면(#Np)도 같은 카드에서 아래 로고 줄만 뺀 것
    #. 자막·로고·전화번호는 영상(card_video)이 카드 아래에 넣는다.
    bad = card_problems((folder / "원고.md").read_text(encoding="utf-8"))
    if bad:   # 원고 모양이 깨졌으면(카드·릴스 1~8번) 옛 카드를 지우지 않고 멈춘다
        say(f"   [주의] 카드 원고를 확인해 주세요: {' / '.join(bad)}. 옛 카드는 그대로 두었어요.")
        return False
    cards = info_card_data(folder)
    page = _page(folder, "cards.html", config.INFO_CARD_TEMPLATE, cards)
    (folder / "릴스.html").unlink(missing_ok=True)
    # 새 카드는 임시 폴더에 다 찍은 뒤에만 옛 카드와 바꾼다 — 중간에 실패해도 옛 카드가 남는다 (프로그램 검수 2026-11-13)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        made, missing = [], []
        for i in range(1, len(cards) + 1):
            # 카드뉴스 파일 이름은 card_날짜_01.png …
            for name, hash_ in ((card_name(i, folder), f"#{i}"), (f"릴스_{i}.png", f"#{i}p")):
                out = Path(tmp) / name
                for _ in range(3):   # 가끔 한 장이 찍히지 않는다(2026-11-03 1·2번) → 안 생기면 다시
                    shot(page, out, 1080, 1350, hash_)
                    if out.exists():
                        break
                (made if out.exists() else missing).append(out)
        if missing:
            say(f"   [주의] 카드 {len(missing)}장을 만들지 못해 옛 카드를 그대로 두었어요: " + ", ".join(m.name for m in missing))
            return False
        (folder / PIC).mkdir(exist_ok=True)
        for out in made:   # 카드뉴스는 결과물이라 날짜 폴더에, 릴스 화면(릴스_N.png)은 재료라 images/ 에
            os.replace(out, (folder / PIC if out.name.startswith("릴스_") else folder) / out.name)
    for old in folder.glob("*.png"):   # 장 수가 줄었을 때 남은 옛 카드, 옛 이름(1.png …) 카드는 지운다
        if re.fullmatch(r"\d+\.png", old.name):
            old.unlink()
            continue
        if re.fullmatch(r"card_(?:\d{4}_\d{2}_\d{2}_)?\d+\.png", old.name) and \
                old.name not in {card_name(k, folder) for k in range(1, len(cards) + 1)}:
            old.unlink()   # 장 수가 줄어 남는 장
            continue
    for old in (folder / PIC).glob("릴스_*.png"):
        m = re.fullmatch(r"릴스_(\d+)\.png", old.name)
        if m and int(m.group(1)) > len(cards):
            old.unlink()
    say(f"   카드 {len(cards)}장: {card_name(1, folder)} ~ {card_name(len(cards), folder)}")
    return True


def _video_ok(proc, out: Path, start: float) -> bool:
    """영상 프로그램이 성공했고 이번에 새 영상 파일이 생겼는지 (실패해도 '완료'로 보이던 것, 프로그램 검수 2026-11-13)."""
    ok = proc.returncode == 0 and out.is_file() and out.stat().st_mtime >= start
    if not ok:
        say(f"   [주의] {out.name} 을 만들지 못했어요.")
    return ok


# ───────────────────────── 4. 유튜브 영상 ─────────────────────────

YT_RATE = "+20%"   # (보통 속도 +0% → +20%)


def spoken_line(line: str):
    """대본 한 줄 → 영상 문장. [근거: SRC-000]·[확인 필요] 같은 표시는 자막에도 목소리에도 넣지 않는다
    (2026-10-29 영상 자막에 '[근거: SRC-020]'이 그대로 나옴). 표시를 빼고 남는 말이 없으면 None."""
    line = re.sub(r"\s*\[(?:근거|확인 필요|실제 사례 필요|사진 동의|📸)[^\]]*\]", "", line).strip()
    line = line.replace("**", "").replace("__", "")   # 카드 강조 표시는 자막·목소리에 넣지 않는다
    if not line:
        return None
    spoken = line.replace("1:1", "일대일")
    return line if spoken == line else {"say": spoken, "show": line}


def youtube_segments(yt_md: Path) -> list:
    """유튜브 대본 → 그림 한 장마다 [{"name", "title", "scene", "lines"}].
    챕터 안의 '(그림: 장면)' 줄이 그림이 바뀌는 자리다.
    (그림:) 줄이 없는 옛 대본은 챕터마다 한 장(유튜브_N.png)."""
    t = yt_md.read_text(encoding="utf-8")
    body = t.split("## 전체 대본", 1)[1].split("## 설명란", 1)[0]
    segs = []
    for c, sec in enumerate(re.split(r"^### ", body, flags=re.M)[1:], 1):
        rows = sec.splitlines()
        title = re.sub(r"^\d+\.\s*", "", rows[0]).strip()
        cur = None
        for line in rows[1:]:
            line = line.strip()
            m = re.match(r"^\(그림:\s*(.+?)\)$", line)
            if m:
                k = sum(1 for x in segs if x["chapter"] == c) + 1
                cur = {"chapter": c, "name": f"유튜브_{c}_{k}.png", "title": title if k == 1 else "",
                       "scene": m.group(1), "lines": []}
                segs.append(cur)
                continue
            if not line or line.startswith("("):
                continue
            if cur is None or cur["chapter"] != c:
                cur = {"chapter": c, "name": f"유튜브_{c}.png", "title": title, "scene": "", "lines": []}
                segs.append(cur)
            item = spoken_line(line)
            if item:
                cur["lines"].append(item)
    return [x for x in segs if x["lines"]]


def youtube_json(folder: Path, yt_md: Path) -> Path:
    """유튜브 대본 → 영상이 읽을 말과 그림 목록(유튜브.json), OpenAI가 그릴 그림 목록(유튜브_그림.json)."""
    segs = youtube_segments(yt_md)
    secs = card_sections((folder / "원고.md").read_text(encoding="utf-8"))
    card_titles = [re.sub(r"\*\*", "", d.get("제목", "")).strip() for d in secs]
    # 카드가 '- 그림:'으로 유튜브 그림을 골라 쓰면(카드 8장, 2026-11-03) 카드 N ≠ 챕터 N 이라 챕터 제목을 바꾸지 않는다
    if not any(d.get("그림") for d in secs):
        for x in segs:   # 챕터 첫 그림은 카드뉴스에도 쓰므로 제목을 카드 제목으로 (2026-10-28)
            if x["title"] and x["chapter"] <= len(card_titles) and card_titles[x["chapter"] - 1]:
                x["title"] = card_titles[x["chapter"] - 1]
    p = folder / PIC / "유튜브.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"voice": config.OPENAI_TTS_VOICE, "rate": YT_RATE,
                             "cards": [x["lines"] for x in segs],
                             "images": [f"{PIC}/{x['name']}" for x in segs]}, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    (folder / PIC / "유튜브_그림.json").write_text(json.dumps(
        [{"name": x["name"], "chapter": x["chapter"], "title": x["title"], "scene": x["scene"]} for x in segs],
        ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# 유튜브 영상 제작용 데이터를 준비하고 영상 합성을 실행한다.
def step_video(folder: Path):
    say("④ 유튜브 영상 만들기 (가로, 목소리는 시험용) — 몇 분 걸려요")
    text = (folder / "원고.md").read_text(encoding="utf-8")
    yt = ROOT / header(text, "유튜브 대본")
    if not yt.is_file():
        say("   [주의] 원고.md 에 '- 유튜브 대본:' 줄이 없거나 파일이 없어 유튜브 영상을 만들지 못했어요.")
        return False   # 대본이 없으면 완료가 아니다
    youtube_json(folder, yt)
    py = config.MEDIA_PYTHON if Path(config.MEDIA_PYTHON).exists() else sys.executable
    out, start = f"youtube_{file_date(folder)}", time.time()
    proc = subprocess.run([py, "-u", str(HERE / "card_video.py"), str(folder), "--wide", "--script", f"{PIC}/유튜브.json",
                           "--out", out], check=False)
    return _video_ok(proc, folder / f"{out}.mp4", start)


# 원고에 저장된 썸네일 문구를 바탕으로 그림을 다시 만든다.
def step_thumb(folder: Path):
    say("썸네일 다시 그리기 (OpenAI) — 원고.md 의 '- 썸네일:' 글자로")
    if subprocess.run([sys.executable, "-u", str(HERE / "openai_images.py"), str(folder), "--only", "썸네일"], check=False).returncode != 0:
        say("   [주의] 유튜브 썸네일을 그리지 못했어요.")
        return False


def set_thumb(folder: Path, tag: str, line1: str, line2: str):
    """원고.md 의 '- 썸네일:' 줄을 바꾼다."""
    p = folder / "원고.md"
    text = p.read_text(encoding="utf-8")
    line = f"- 썸네일: {tag.strip()} / {line1.strip()} / {line2.strip()}"
    if re.search(r"^- 썸네일:.*$", text, re.M):
        text = re.sub(r"^- 썸네일:.*$", lambda m: line, text, count=1, flags=re.M)
    else:
        text = text.replace("\n- 상태:", f"\n{line}\n- 상태:", 1)
    p.write_text(text, encoding="utf-8")
    unapprove_pics(folder)   # 썸네일 글자가 바뀌면 그림 확인을 다시


def approve(folder: Path, key: str = "사용자 확인"):
    """사용자가 확인했다는 줄을 원고.md 에 적는다. '사용자 확인' = 대본·카드 원고, '그림 확인' = OpenAI가 그린 그림."""
    import datetime
    p = folder / "원고.md"
    text = p.read_text(encoding="utf-8")
    line = f"- {key}: {datetime.date.today().isoformat()}"
    if re.search(rf"^- {key}:.*$", text, re.M):
        text = re.sub(rf"^- {key}:.*$", lambda m: line, text, count=1, flags=re.M)
    else:
        text = text.replace("\n- 게시 전 사용자 확인 필요", f"\n{line}\n- 게시 전 사용자 확인 필요", 1)
    if key == "사용자 확인":   # 원고를 새로 확인하면 그 전에 한 그림 확인은 지운다 — 그림은 확인한 원고로 다시 본다
        text = re.sub(r"^- 그림 확인:.*\n", "", text, flags=re.M)
    p.write_text(text, encoding="utf-8")


def unapprove(folder: Path):
    """원고가 바뀌면 '사용자 확인'과 '그림 확인'을 둘 다 지운다."""
    p = folder / "원고.md"
    text = p.read_text(encoding="utf-8")
    new = re.sub(r"^- (?:사용자|그림) 확인:.*\n", "", text, flags=re.M)
    if new != text:
        p.write_text(new, encoding="utf-8")


def unapprove_pics(folder: Path):
    """그림이 새로 그려지면 사용자가 다시 보게 '그림 확인' 줄을 지운다."""
    p = folder / "원고.md"
    text = p.read_text(encoding="utf-8")
    if re.search(r"^- 그림 확인:", text, re.M):
        p.write_text(re.sub(r"^- 그림 확인:.*\n", "", text, flags=re.M), encoding="utf-8")


def upload_text(folder: Path) -> dict:
    """올릴 때 쓸 글과 파일.
    유튜브 제목 3안·설명란·태그는 유튜브 대본에서, 인스타 캡션은 원고.md 에서 그대로 가져온다."""
    text = (folder / "원고.md").read_text(encoding="utf-8")
    yt = ROOT / header(text, "유튜브 대본") if header(text, "유튜브 대본") else None
    yt_text = yt.read_text(encoding="utf-8") if yt and yt.is_file() else ""

    # 원고에서 지정한 제목 아래의 내용을 추출한다.
    def part(src: str, name: str) -> str:
        m = re.search(rf"^## {name}[^\n]*\n(.*?)(?=^## |\Z)", src, re.S | re.M)
        return m.group(1).strip() if m else ""
    titles = [re.sub(r"^\d+\.\s*", "", x).strip() for x in part(yt_text, "제목").splitlines() if re.match(r"^\d+\.", x)]
    desc = config.yt_desc_with_contact(part(yt_text, "설명란")) if yt_text else ""   # 연락처 줄 (config.YT_CONTACT)
    # 블로그 주소 자리표시는 웹에 그대로 두되, 비어 있으면 사용자가 채우도록 알린다
    tags = part(yt_text, "태그")
    caption = config.yt_desc_with_contact(part(text, "인스타 캡션")) if part(text, "인스타 캡션") else ""   # 연락처 줄 (config.YT_CONTACT)
    caption = config.with_fixed_tags(caption) if caption else ""   # 카드뉴스 캡션도 릴스와 같은 해시태그
    reels_caption = config.yt_desc_with_contact(part(text, "릴스 캡션")) if part(text, "릴스 캡션") else ""   # 릴스는 따로 (2026-11-10)
    reels_caption = config.with_fixed_tags(reels_caption) if reels_caption else ""   # 맨 끝 고정 태그 4개
    # 바탕 블로그 글 제목·본문 — 웹에서 폰 화면 모양으로 보여 주고 복사
    bp = ROOT / header(text, "블로그 글") if header(text, "블로그 글") else None
    bt = bp.read_text(encoding="utf-8") if bp and bp.is_file() else ""
    blog_title = part(bt, "제목").splitlines()[0].strip() if part(bt, "제목") else ""
    bm = re.search(r"<<<본문 시작>>>(.*?)<<<본문 끝>>>", bt, re.S)
    blog_body = bm.group(1).strip() if bm else ""
    d = file_date(folder)
    files = sorted(p.name for p in folder.iterdir() if p.is_file() and p.name.startswith(("card_", "youtube_", "reels_")))
    thumb = ROOT / "content" / "유튜브썸네일" / f"youtube_thumb_{d}.png"
    return {"yt_titles": titles, "yt_desc": desc, "yt_tags": tags, "insta_caption": caption, "reels_caption": reels_caption,
            "blog_title": blog_title, "blog_body": blog_body, "files": files, "yt_thumb": thumb.relative_to(ROOT).as_posix() if thumb.exists() else "",
            "folder_path": folder.relative_to(ROOT).as_posix()}


def script_text(folder: Path) -> dict:
    """웹에서 사용자가 읽을 대본과 카드 원고."""
    text = (folder / "원고.md").read_text(encoding="utf-8")
    yt = ROOT / header(text, "유튜브 대본")
    yt_text = yt.read_text(encoding="utf-8") if yt.is_file() else ""
    body = yt_text.split("## 전체 대본", 1)[-1].split("## 설명란", 1)[0].strip() if yt_text else ""
    cards = text.split("## 카드", 1)[-1].split("## 인스타 캡션", 1)[0].strip()
    reels = text.split("## 릴스 대본", 1)[1].split("\n## ", 1)[0] if "## 릴스 대본" in text else ""
    reels = "\n".join(re.sub(r"^\d+:\s*", "", l) for l in reels.splitlines() if re.match(r"^\d+:", l))
    # 사용자가 고칠 수 있게 그대로 준다: 유튜브는 (그림:) 줄까지, 릴스는 '카드번호: 문장' 그대로
    raw_reels = "\n".join(l for l in (text.split("## 릴스 대본", 1)[1].split("\n## ", 1)[0].splitlines()
                                     if "## 릴스 대본" in text else []) if re.match(r"^\d+:", l))
    pics = len(list((folder / PIC).glob("유튜브_*.png"))) if (folder / PIC).is_dir() else 0
    return {"approved": header(text, "사용자 확인"), "plan_wait": waiting_plan(folder),
            "pics_ok": pics_approved(text), "pics": pics, "redo_pics": pics_to_redo(folder),
            "script": body, "cards": cards, "reels": reels,
            "script_raw": body, "reels_raw": raw_reels, "cards_raw": _card_block(text)[1],
            "upload": upload_text(folder), "folder": folder.name}


def _card_block(text: str):
    """원고.md → (앞부분, 카드 칸 본문 — '### 1.'부터, 뒷부분). 카드 칸은 '## 카드 (N장)' 줄 다음부터 다음 '## ' 앞까지."""
    m = re.search(r"^## 카드[^\n]*\n", text, re.M)
    if not m:
        return text, "", ""
    rest = text[m.end():]
    n = re.search(r"^## ", rest, re.M)
    body, tail = (rest[:n.start()], rest[n.start():]) if n else (rest, "")
    return text[:m.end()], body.strip(), tail


def _reel_map(raw: str) -> dict:
    """'번호: 문장' 줄 → {번호: 문장}. 같은 번호가 여러 줄이면 한 줄로 잇는다."""
    out = {}
    for n, line in re.findall(r"^\s*(\d+):\s*(.+?)\s*$", raw, re.M):
        out[int(n)] = (out[int(n)] + " " + line) if int(n) in out else line
    return out


def _card_titles(cards: str) -> dict:
    """카드 칸 → {카드 번호: '- 제목:' 글자 그대로(** 포함)}."""
    out = {}
    for m in re.finditer(r"^###\s*(\d+)\.[^\n]*\n(.*?)(?=^###\s*\d+\.|\Z)", cards, re.M | re.S):
        t = re.search(r"^- 제목:\s*(.*)$", m.group(2), re.M)
        if t:
            out[int(m.group(1))] = t.group(1).strip()
    return out


# 강조용 마크다운 기호를 제거하고 앞뒤 공백을 정리한다.
def _plain(title: str) -> str:
    return re.sub(r"\*\*", "", title).strip()


def _rebold(old_title: str, new_text: str) -> str:
    """릴스 문장으로 카드 제목을 바꿀 때, 예전 제목의 **굵은 말**이 새 문장에도 있으면 굵게 남긴다."""
    for b in re.findall(r"\*\*(.+?)\*\*", old_title):
        if b in new_text and f"**{b}**" not in new_text:
            new_text = new_text.replace(b, f"**{b}**", 1)
    return new_text


def _set_title(cards: str, n: int, title: str) -> str:
    """카드 칸에서 n번 카드의 '- 제목:' 줄만 바꾼다."""
    m = re.search(rf"^###\s*{n}\.[^\n]*\n(.*?)(?=^###\s*\d+\.|\Z)", cards, re.M | re.S)
    if not m:
        return cards
    block = re.sub(r"^- 제목:.*$", lambda _: f"- 제목: {title}", m.group(1), count=1, flags=re.M)
    return cards[:m.start(1)] + block + cards[m.end(1):]


def save_script(folder: Path, script: str, reels: str, cards: str = "") -> bool:
    """사용자가 웹에서 고친 유튜브 대본(전체 대본 칸)과 릴스 문장(= 카드뉴스 글)을 파일에 저장한다.
    카드 칸(제목·태그·그림 장면)도 사용자가 고친다."""
    p = folder / "원고.md"
    text = p.read_text(encoding="utf-8")
    yt = ROOT / header(text, "유튜브 대본")
    before = (text, yt.read_text(encoding="utf-8") if yt.is_file() else "")
    _write_script(folder, p, text, yt, script, reels, cards)
    after = (p.read_text(encoding="utf-8"), yt.read_text(encoding="utf-8") if yt.is_file() else "")
    # 확인 뒤에 원고를 고치면 '사용자 확인'과 '그림 확인'을 둘 다 푼다 — 고친 원고를 다시 읽고, 그림을 다시 보고,
    # 그 뒤에 고친 원고로 영상·카드뉴스·릴스를 새로 만든다
    if after != before and (header(after[0], "사용자 확인") or header(after[0], "그림 확인")):
        unapprove(folder)
        return True
    return False


# 기존 초안을 보관하고 변경된 대본과 카드 원고를 저장한다.
def _write_script(folder: Path, p: Path, text: str, yt: Path, script: str, reels: str, cards: str):
    config.keep_draft(p)   # 처음 초안을 남겨 사용자가 고친 것과 비교한다
    if script.strip() and yt.is_file():
        config.keep_draft(yt)
        t = yt.read_text(encoding="utf-8")
        if "## 전체 대본" in t and "## 설명란" in t:
            head, rest = t.split("## 전체 대본", 1)
            yt.write_text(head + "## 전체 대본\n\n" + script.strip() + "\n\n## 설명란" + rest.split("## 설명란", 1)[1],
                          encoding="utf-8")
    # 카드 제목 = 릴스 문장. 한쪽을 고치면 다른 쪽도 같은 문장으로 맞춘다
    #
    cur_cards = _card_block(text)[1]
    cur_reels = _reel_map("\n".join(l for l in text.split("## 릴스 대본", 1)[-1].split("\n## ", 1)[0].splitlines())
                          if "## 릴스 대본" in text else "")
    new_cards = cards.strip() or cur_cards
    new_reels = _reel_map(reels) if reels.strip() else dict(cur_reels)
    old_t, new_t = _card_titles(cur_cards), _card_titles(new_cards)
    for n, title in new_t.items():
        plain = _plain(title)
        title_changed = plain != _plain(old_t.get(n, ""))
        reel_changed = new_reels.get(n) != cur_reels.get(n)
        if title_changed or (n in new_reels and not reel_changed and new_reels[n] != plain):
            new_reels[n] = plain                       # 카드를 고쳤으면 → 릴스도
        elif reel_changed and n in new_reels and new_reels[n] != plain:
            new_cards = _set_title(new_cards, n, _rebold(title, new_reels[n]))   # 릴스만 고쳤으면 → 카드 제목도
    if new_cards != cur_cards:
        head, body, tail = _card_block(text)
        if body:
            text = head + "\n" + new_cards.strip() + "\n\n" + tail
            p.write_text(text, encoding="utf-8")
    lines = [f"{n}: {new_reels[n]}" for n in sorted(new_reels)] if new_reels != cur_reels else []
    if lines and "## 릴스 대본" in text:
        head, rest = text.split("## 릴스 대본", 1)
        title, body = rest.split("\n", 1)
        keep = "\n".join(l for l in body.split("\n## ", 1)[0].splitlines() if not re.match(r"^\d+:", l)).strip("\n")
        tail = ("\n## " + body.split("\n## ", 1)[1]) if "\n## " in body else ""
        p.write_text(head + "## 릴스 대본" + title + "\n" + "\n".join(lines) + ("\n" + keep if keep else "") + "\n" + tail,
                     encoding="utf-8")


# 원고에서 썸네일 관련 정보를 꺼내 화면에 제공한다.
def thumb_info(folder: Path) -> dict:
    text = (folder / "원고.md").read_text(encoding="utf-8")
    split = lambda v: [x.strip() for x in (v.split("/") + ["", ""])[:3]]
    cur = header(text, "썸네일")
    blog = header(text, "블로그 썸네일")   # "위 키워드 / 키워드 // 제목 줄 / 제목 줄"
    top, hook = (blog.split("//", 1) + [""])[:2] if blog else ("", "")
    return {"current": split(cur) if cur else ["", "", ""],
            "candidates": [split(v) for v in re.findall(r"^- 썸네일 후보:\s*(.+)$", text, re.M)],
            "blog_top": [x.strip() for x in top.split("/") if x.strip()],
            "blog_hook": [x.strip() for x in hook.split("/") if x.strip()]}


_MD5 = {}   # (경로, 크기, 고친 시각) → md5


def pics_to_redo(folder: Path) -> list:
    """OpenAI가 그리다 멈춘 그림:
    유튜브_그림.json 에 있는데 파일이 없는 그림 + 다른 그림을 그대로 복사해 둔 그림(내용이 똑같은 파일) + 임시로_다시_쓴_그림.txt 에 적힌 그림."""
    import hashlib
    pic_dir = folder / PIC
    plan = folder / PIC / "유튜브_그림.json"
    names = [x.get("name", "") for x in json.loads(plan.read_text(encoding="utf-8"))] if plan.is_file() else []
    # 폴더를 한 번만 훑고, 그림 내용(md5)은 크기·고친 시각이 같으면 다시 읽지 않는다 (폴더 목록이 2.5초 걸리던 원인, 2026-11-11)
    have = {e.name: e.stat() for e in os.scandir(pic_dir) if e.is_file()} if pic_dir.is_dir() else {}
    todo = [n for n in names if n and n not in have]
    seen = {}
    for n in names:
        f = pic_dir / n
        if n in have:
            key = (str(f), have[n].st_size, have[n].st_mtime_ns)
            h = _MD5.get(key) or _MD5.setdefault(key, hashlib.md5(f.read_bytes()).hexdigest())
            if h in seen:
                todo.append(n)
            else:
                seen[h] = n
    note = pic_dir / "임시로_다시_쓴_그림.txt"
    if note.is_file():
        todo += [l.split("←")[0].strip() for l in note.read_text(encoding="utf-8").splitlines() if "←" in l]
    return sorted(set(todo), key=lambda n: [int(x) for x in re.findall(r"\d+", n)] or [0])


# 블로그 대표 사진 만들기를 실행한다.
def step_blogthumb(folder: Path):
    say("블로그 대표 사진(썸네일) 만들기")
    import blog_thumb
    try:
        say(f"   {blog_thumb.make(folder).name}")
    except (OSError, ValueError, RuntimeError) as e:
        say(f"   [주의] 블로그 썸네일을 만들지 못했어요: {e}")
        return False


def reels_scenes(text: str) -> list:
    """'## 릴스 대본'(카드번호: 문장) → [(카드 번호, [문장…])]. 같은 번호가 이어지면 한 장면으로 묶는다."""
    if "## 릴스 대본" not in text:
        return []
    rows = re.findall(r"^(\d+):\s*(.+)$", text.split("## 릴스 대본", 1)[1].split("\n## ", 1)[0], re.M)
    scenes = []
    for n, line in rows:
        item = spoken_line(line)
        if not item:
            continue
        if scenes and scenes[-1][0] == int(n):
            scenes[-1][1].append(item)
        else:
            scenes.append((int(n), [item]))
    return scenes


def reels_json(folder: Path):
    """릴스 대본 → 릴스.json. k번째 장면 = k번째 정보 카드에서 아래 로고 줄만 뺀 화면.
    읽는 말·자막은 릴스 대본 k번 줄(= 카드 k 제목)."""
    scenes = reels_scenes((folder / "원고.md").read_text(encoding="utf-8"))
    cards = [lines for _, lines in scenes]
    images = [f"{PIC}/릴스_{k}.png" if (folder / PIC / f"릴스_{k}.png").exists() else card_name(n, folder)
              for k, (n, _) in enumerate(scenes, 1)]
    if not cards:
        return None
    p = folder / PIC / "릴스.json"
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"voice": config.OPENAI_TTS_VOICE, "rate": YT_RATE, "cards": cards,
                             "images": images, "hold": config.REELS_CARD_SEC}, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# 카드 이미지와 릴스 대본으로 세로 영상을 제작한다.
def step_reels(folder: Path):
    say("⑤ 릴스 영상 만들기 (세로, 카드 그림으로)")
    if not reels_json(folder):
        say("   [건너뜀] 원고.md 에 '## 릴스 대본'이 없어요.")
        return True
    py = config.MEDIA_PYTHON if Path(config.MEDIA_PYTHON).exists() else sys.executable
    logo = ROOT / config.LOGO_FILE   # 자막 아래 로고
    extra = []
    if logo.is_file():
        # 로고 줄 — 전화번호는 마지막 장면에만, 나머지는 로고만
        #
        # 영상용 카드 페이지를 준비하는 내부 함수다.
        def strip(name: str, tel: bool) -> Path:
            page = folder / PIC / f"{name}.html"
            page.parent.mkdir(exist_ok=True)
            page.write_text(f"""<!doctype html><meta charset="utf-8"><style>
@font-face {{ font-family: "GmarketSans"; font-weight: 700; src: url("https://cdn.jsdelivr.net/gh/projectnoonnu/noonfonts_2001@1.1/GmarketSansBold.woff") format("woff"); }}
html,body {{ margin:0; width:1080px; height:230px; background:#f8f6ea; }}
div {{ height:230px; display:flex; justify-content:center; align-items:center; gap:{26 if tel else 36}px; }}
img {{ height:{88 if tel else 170}px; }} i {{ width:4px; height:80px; background:#9aa0b8; flex:none; }}
b {{ font-family:"GmarketSans",sans-serif; font-weight:700; font-size:60px; color:#10163a; letter-spacing:-1px; white-space:nowrap; }}
</style><div><img src="{logo.as_uri()}">{f'<i></i><b>{TEL}</b>' if tel and TEL else ''}</div>""", encoding="utf-8")
            out = folder / PIC / f"{name}.png"
            out.unlink(missing_ok=True)
            for _ in range(3):
                shot(page, out, 1080, 230)   # 로고 크게 170 → 230
                if out.exists():
                    break
            return out
        plain, end_strip = strip("릴스_로고", False), strip("릴스_로고_전화", True)
        if plain.exists():
            extra = ["--logo", str(plain), "--logo-w", "1080"] + (["--logo-end", str(end_strip)] if end_strip.exists() else [])
        else:
            extra = ["--logo", str(logo)]
    out, start = f"reels_{file_date(folder)}", time.time()
    proc = subprocess.run([py, "-u", str(HERE / "card_video.py"), str(folder), "--script", f"{PIC}/릴스.json", "--out", out] + extra,
                          check=False)
    return _video_ok(proc, folder / f"{out}.mp4", start)



# 선택된 그림에 수정 요청을 적용해 다시 제작한다.
def redraw(folder: Path, names: str, note: str, style: bool):
    src = folder / "원고.md"
    if style and note:
        text = re.sub(r"^- 그림 요청:.*\n", "", src.read_text(encoding="utf-8"), flags=re.M)
        text = re.sub(r"^(- 게시 전 사용자 확인 필요)", lambda m: f"- 그림 요청: {note}\n" + m.group(1), text, count=1, flags=re.M)
        src.write_text(text, encoding="utf-8")
        say(f"   그림 요청을 원고에 남겼어요: {note}")
    if waiting_plan(folder) and not step_plan(folder):
        return False
    # 그림 창에서 고른 릴스 화면(릴스_3.png)은 그 화면에 들어간 OpenAI 그림(예: 유튜브_3_2.png)을 다시 그린다 (2026-12-02)
    reels = [n for n in names.split(",") if n.startswith("릴스_")] if names != "all" else []
    if reels:
        cards, mapped = info_card_data(folder), []
        for n in reels:
            m = re.fullmatch(r"릴스_(\d+)\.png", n)
            c = cards[int(m.group(1)) - 1] if m and 0 < int(m.group(1)) <= len(cards) else {}
            if not c.get("img") or c.get("photo"):
                say(f"   [건너뜀] {n.removesuffix('.png')}: 실제 사진이거나 그림이 없는 화면이라 다시 그릴 그림이 없어요.")
                continue
            mapped.append(Path(c["img"]).name)
            say(f"   {n.removesuffix('.png')} 화면의 그림 → {Path(c['img']).stem} 을 다시 그려요")
        names = ",".join(dict.fromkeys([n for n in names.split(",") if not n.startswith("릴스_")] + mapped))
        if not names:
            say("[멈춤] 다시 그릴 그림이 없어요.")
            return False
    yt = ROOT / header(src.read_text(encoding="utf-8"), "유튜브 대본")
    if yt.is_file():
        youtube_json(folder, yt)
    cmd = [sys.executable, "-u", str(HERE / "openai_images.py"), str(folder)]
    cmd += ["--all"] if names == "all" else ["--only", names]
    if note and not style:
        cmd += ["--note", note]
    say("① 그림 다시 그리기 (OpenAI) — " + ("모든 그림" if names == "all" else names.replace(".png", "")))
    # 다른 작업이 이 폴더를 그리는 중이면 openai_images 가 [멈춤]으로 끝난다 → 영상도 다시 만들지 않는다
    if subprocess.run(cmd, check=False).returncode != 0:
        say("[멈춤] 그림을 다시 그리지 못했어요. 다른 그림 작업이 끝난 뒤에 다시 눌러 주세요.")
        return False
    note = folder / PIC / "임시로_다시_쓴_그림.txt"
    if note.is_file():   # 다시 그린 그림은 '임시로 복사해 둔 그림' 기록에서 뺀다
        done = set(names.split(",")) if names != "all" else None
        left = [l for l in note.read_text(encoding="utf-8").splitlines()
                if "←" in l and done is not None and l.split("←")[0].strip() not in done]
        note.write_text("\n".join(left) + "\n", encoding="utf-8") if left else note.unlink()
    if reels:   # 릴스 화면을 바로 다시 찍어 그림 창에서 새 화면을 보게 한다 (AI 안 씀). 릴스 영상은 '그림 확인' 뒤에 만든다
        step_cards(folder)
    return True


STEPS = {"images": step_images, "cards": step_cards, "blogthumb": step_blogthumb, "video": step_video,
         "reels": step_reels, "thumb": step_thumb}
# 블로그 썸네일은 웹에서 제목 5개 추천 → 사용자 선택 → 그 한 장만 — 여기서 같이 만들지 않는다
# 유튜브 그림을 다 그리면 같은 그림으로 카드뉴스·릴스까지 최종 모양대로 만든다
# 그림(images) → 사용자 '그림 확인' → 카드뉴스·영상·릴스. 단계를 안 주면 그림 확인 전엔 그림만, 확인 뒤엔 나머지를 만든다
DEFAULT_STEPS = ["images", "cards", "video", "reels"]
STEP_NAMES = {"images": "그림", "cards": "카드뉴스", "video": "유튜브 영상", "reels": "릴스", "blogthumb": "블로그 썸네일", "thumb": "썸네일"}
AFTER_PICS = ("cards", "video", "reels")


def building(folder: Path) -> bool:
    """이 폴더를 지금 만드는 중인지 (.제작중 표시의 프로그램이 살아 있는지)."""
    lock = folder / ".제작중"
    try:
        os.kill(int(lock.read_text(encoding="utf-8").split()[0]), 0)
        return True
    except (OSError, ValueError, IndexError):   # 표시가 없거나 이미 끝난 프로그램
        return False


def take_lock(folder: Path) -> bool:
    """폴더 제작 잠금 — 파일을 '없을 때만 만들기'로 잡아 두 작업이 동시에 들어와도 하나만 시작한다 (프로그램 검수 2026-11-15)."""
    import atexit
    lock = folder / ".제작중"
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if building(folder):
                return False
            lock.unlink(missing_ok=True)   # 끝난 프로그램이 남긴 옛 표시
            continue
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        atexit.register(lambda: lock.unlink(missing_ok=True))
        return True
    return False


def collect_outputs(folder: Path) -> list:
    """블로그 썸네일·유튜브 썸네일도 이 날짜 폴더에 모은다 — 한 편에 올릴 것이 한 폴더에 다 있게.
    웹 화면이 읽는 원래 자리(content/블로그썸네일·유튜브썸네일)는 그대로 두고 사본을 둔다. 원본이 더 새로우면 다시 복사한다."""
    import shutil
    import openai_images
    text = (folder / "원고.md").read_text(encoding="utf-8")
    blog = ROOT / header(text, "블로그 글") if header(text, "블로그 글") else None
    pairs = []
    if blog and blog.is_file():
        m = re.search(r"^- 블로그 썸네일 파일:\s*(\S+)$", blog.read_text(encoding="utf-8"), re.M)
        if m:
            pairs.append((ROOT / "content" / "블로그썸네일" / m.group(1), folder / m.group(1)))
    # 유튜브 썸네일: 이 폴더에서 그린 것과 바탕 글로 미리 그린 것 중 새것 (하루 한 개 최종본은 다른 글 것일 수 있어 쓰지 않는다)
    yt = [p for p in ((folder / PIC / "썸네일.png"), openai_images.pre_thumb(blog.name) if blog else None) if p and p.is_file()]
    if yt:
        pairs.append((max(yt, key=lambda p: p.stat().st_mtime), folder / f"youtube_thumb_{file_date(folder)}.png"))
    got = []
    for src, dst in pairs:
        if src.is_file() and (not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime):
            shutil.copy2(src, dst)
            got.append(dst.name)
    return got


# 명령행 옵션을 읽고 이 파일의 주요 작업을 실행한다.
def main():
    ap = argparse.ArgumentParser(description="유튜브 그림과 영상 제작")
    ap.add_argument("folder", help="content/카드뉴스/YYYY-MM-DD")
    ap.add_argument("--step", choices=list(STEPS), action="append", help="이 단계만 (여러 번 쓸 수 있음)")
    # 웹 그림 창에서 고칠 점을 쓰고 다시 그리기 → 유튜브 영상도 새 그림으로
    ap.add_argument("--redraw", help="다시 그릴 그림 이름(쉼표로 여러 장) 또는 all")
    ap.add_argument("--note", default="", help="고칠 점")
    ap.add_argument("--style", action="store_true", help="고칠 점을 원고.md '- 그림 요청:'에 남겨 앞으로 모든 그림에 쓴다")
    args = ap.parse_args()
    folder = Path(args.folder).resolve()
    if not (folder / "원고.md").is_file():
        say(f"[오류] {folder} 에 원고.md 가 없어요.")
        sys.exit(1)
    # 같은 폴더를 두 번 동시에 만들지 않는다 — 위·아래 단추나 창 두 개에서 눌러도 파일을 같이 덮어쓰지 않게
    if not take_lock(folder):
        say("[멈춤] 이 폴더는 지금 다른 창에서 만드는 중이에요. 끝난 뒤에 다시 눌러 주세요.")
        sys.exit(1)
    # 사용자 확인 전에는 그림·카드·영상을 만들지 않는다
    if not header((folder / "원고.md").read_text(encoding="utf-8"), "사용자 확인") and \
            any(n in ("images", "cards", "video", "reels") for n in (args.step or DEFAULT_STEPS)):
        say("[멈춤] 사용자 확인 전이에요. 웹에서 대본·카드 원고를 읽고 '확인했어요'를 눌러 주세요.")
        sys.exit(1)
    # OpenAI가 'AI 기획' 자리를 실제 장면으로 바꾸기 전에는 그림·카드·영상을 만들지 않는다
    # 장면이 비어 있으면 멈추지 말고 OpenAI에게 정하게 한 뒤 이어서 만든다
    if any(n in ("images", "cards", "video", "reels") for n in (args.step or DEFAULT_STEPS)) and waiting_plan(folder) \
            and not step_plan(folder):
        say("[멈춤] 원고에 아직 'AI 기획' 자리가 있어요. OpenAI가 원고를 읽고 장면·사진을 정해 적은 뒤에 만들어요.")
        sys.exit(1)
    # 유튜브 대본이 블로그의 3분의 2를 넘으면 그림·카드·영상을 만들지 않는다
    if any(n in ("images", "cards", "video", "reels") for n in (args.step or DEFAULT_STEPS)) or args.redraw:
        long_msg = yt_too_long(folder)
        if long_msg:
            say("[멈춤] " + long_msg)
            sys.exit(1)
    if args.redraw:
        ok = redraw(folder, args.redraw, args.note.strip(), args.style)
        unapprove_pics(folder)   # 그림이 바뀌었으니 사용자가 다시 보고 '그림 확인'을 누른 뒤 영상을 만든다 (2026-11-06)
        if not ok:
            sys.exit(1)
        say("[완료] 그림을 다시 그렸어요. 그림을 확인한 뒤 '그림 확인했어요'를 누르면 영상·카드뉴스·릴스를 만들어요.")
        return
    pics_ok = pics_approved((folder / "원고.md").read_text(encoding="utf-8"))
    steps = args.step or (list(AFTER_PICS) if pics_ok else ["images"])
    if not pics_ok and any(n in AFTER_PICS for n in steps):
        say("[멈춤] 그림 확인 전이에요. 웹에서 OpenAI가 그린 그림을 보고 '그림 확인했어요'를 누르면 영상·카드뉴스·릴스를 만들어요.")
        sys.exit(1)
    failed = []
    for name in steps:
        if name == "images":
            unapprove_pics(folder)   # 그림을 새로 그리면 다시 확인
        if STEPS[name](folder) is False:
            failed.append(name)
    got = collect_outputs(folder)
    if got:
        say("   썸네일도 이 폴더에 모았어요: " + ", ".join(got))
    # 하나라도 실패하면 '완료'가 아니라 '멈춤'으로 끝낸다 (프로그램 검수 2026-11-13 — 실패해도 완료로 보였다)
    if failed:
        say("[멈춤] 다 만들지 못했어요: " + ", ".join(STEP_NAMES.get(n, n) for n in failed) + ". 위 [주의] 줄을 보고 다시 눌러 주세요.")
        sys.exit(1)
    if steps == ["images"]:
        say("[완료] 그림을 다 그렸어요. 그림을 확인한 뒤 '그림 확인했어요'를 누르면 영상·카드뉴스·릴스를 만들어요.")
    say(f"[완료] {folder}")


if __name__ == "__main__":
    main()
