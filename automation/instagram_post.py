# -*- coding: utf-8 -*-
# 파일 역할: 사용자가 확인한 카드뉴스와 릴스를 인스타그램에 게시하고 기록한다.
"""인스타그램에 카드뉴스(여러 장 묶음)·릴스를 공식 API로 올린다.
사용자가 웹에서 확인하고 '인스타에 올리기'를 눌렀을 때만 실행한다.

- 열쇠는 자료/인스타_설정.txt (git 제외): 인스타_토큰=(만료 없는 시스템 사용자 토큰) / 인스타_계정번호= / imgbb_열쇠=
- 카드 그림: PNG → JPG(인스타는 JPG만 받음) → imgbb 에 1시간만 올려 공개 주소를 만든 뒤 인스타가 가져가게 한다.
- 릴스 영상: 재개 업로드(rupload)로 파일을 직접 보낸다 (공개 주소 필요 없음).
- 사용자 확인·그림 확인이 다 된 폴더만, 같은 폴더를 두 번 올리지 않는다(원고.md 의 '- 인스타 카드뉴스 게시:' / '- 인스타 릴스 게시:' 줄).
- 표준 라이브러리 + Pillow 만.

사용법 (프로젝트 폴더에서):
    python3 automation/instagram_post.py content/카드뉴스/2026-11-10_5 --cards --dry-run   # 무엇을 올릴지만 보기
    python3 automation/instagram_post.py content/카드뉴스/2026-11-10_5 --cards
    python3 automation/instagram_post.py content/카드뉴스/2026-11-10_5 --reels
"""
import argparse
import base64
import datetime
import json
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import media_build

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "자료" / "인스타_설정.txt"
GRAPH = "https://graph.facebook.com/v21.0"
LOG = ROOT / "logs" / "인스타게시.jsonl"
CAROUSEL_MAX = 10
KEYS = {"cards": "인스타 카드뉴스 게시", "reels": "인스타 릴스 게시"}


# 진행 메시지를 즉시 출력해 웹 화면에서도 진행 상황을 볼 수 있게 한다.
def say(msg: str):
    print(msg, flush=True)


def settings() -> dict:
    """인스타_설정.txt 의 '이름=값' 줄. 화면·기록에는 값을 내보내지 않는다."""
    out = {}
    if SETTINGS.is_file():
        for line in SETTINGS.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


# 게시 API에 요청을 보내고 응답 데이터를 처리한다.
def _call(method: str, url: str, data: dict = None, headers: dict = None, body: bytes = None, timeout: int = 120) -> dict:
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read())
            err = j.get("error") or j.get("debug_info") or {}   # 영상 보내기(rupload)는 debug_info 로 답한다
            msg = err.get("error_user_msg") or err.get("message") or f"HTTP {e.code}"
        except ValueError:
            msg = f"HTTP {e.code}"
        raise RuntimeError(msg) from None


# 사진을 JPEG 형식으로 변환한다.
def _jpg(png: Path, tmp: Path) -> Path:
    from PIL import Image
    out = tmp / (png.stem + ".jpg")
    with Image.open(png) as im:
        im.convert("RGB").save(out, quality=92)
    return out


def imgbb(path: Path, key: str) -> str:
    """그림 하나를 imgbb 에 1시간만 올리고 공개 주소를 돌려준다 (인스타가 가져간 뒤 저절로 지워짐)."""
    r = _call("POST", "https://api.imgbb.com/1/upload?" + urllib.parse.urlencode({"key": key, "expiration": 3600}),
              data={"image": base64.b64encode(path.read_bytes()).decode(), "name": path.stem})
    url = (r.get("data") or {}).get("url")
    if not url:
        raise RuntimeError("imgbb 에 그림을 올리지 못했어요.")
    return url


def wait_ready(cid: str, tok: str, minutes: int = 10):
    """인스타가 그림·영상 처리를 끝낼 때까지 기다린다."""
    end = time.time() + minutes * 60
    while time.time() < end:
        st = _call("GET", f"{GRAPH}/{cid}?" + urllib.parse.urlencode({"fields": "status_code,status", "access_token": tok}))
        code = st.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"인스타가 처리하지 못했어요: {st.get('status') or code}")
        time.sleep(5)
    raise RuntimeError("인스타 처리가 너무 오래 걸려요. 잠시 뒤 인스타 앱에서 올라갔는지 확인해 주세요.")


def publish(cid: str, ig: str, tok: str) -> str:
    """게시하고 게시물 주소를 돌려준다."""
    mid = _call("POST", f"{GRAPH}/{ig}/media_publish", data={"creation_id": cid, "access_token": tok})["id"]
    try:
        return _call("GET", f"{GRAPH}/{mid}?" + urllib.parse.urlencode({"fields": "permalink", "access_token": tok})).get("permalink", mid)
    except RuntimeError:
        return mid


def plan(folder: Path, kind: str, again: bool = False) -> dict:
    """올릴 파일·캡션과 막는 이유. 네트워크를 쓰지 않는다."""
    text = (folder / "원고.md").read_text(encoding="utf-8")
    up = media_build.upload_text(folder)
    files = up.get("files") or []
    if kind == "cards":
        media = [folder / n for n in files if re.fullmatch(r"card_\d{4}_\d{2}_\d{2}_\d+\.png", n)]
        caption = up.get("insta_caption") or ""
    else:
        media = [folder / n for n in files if re.fullmatch(r"reels.*\.mp4", n)][:1]
        caption = up.get("reels_caption") or ""
    why = []
    if not media_build.header(text, "사용자 확인"):
        why.append("원고 확인 전이에요")
    if not media_build.pics_approved(text):
        why.append("그림 확인 전이에요")
    if not media:
        why.append("올릴 " + ("카드 그림이" if kind == "cards" else "릴스 영상이") + " 없어요")
    if kind == "cards" and len(media) > CAROUSEL_MAX:
        why.append(f"카드가 {len(media)}장이에요(인스타는 한 번에 {CAROUSEL_MAX}장까지)")
    if not caption.strip():
        why.append("소개글(캡션)이 없어요")
    if len(caption) > 2200:
        why.append(f"소개글이 {len(caption)}자예요(인스타는 2,200자까지)")
    done = media_build.header(text, KEYS[kind])
    if done and not again:   # 사용자가 '다시 올리기'를 확인하면 한 번 더
        why.append(f"이미 올렸어요 ({done})")
    return {"media": media, "caption": caption, "why": why}


def record(folder: Path, kind: str, link: str):
    """원고.md 에 올린 날짜·주소를 적고, logs/인스타게시.jsonl 에 남긴다."""
    today = datetime.date.today().isoformat()
    p = folder / "원고.md"
    t = p.read_text(encoding="utf-8")
    line = f"- {KEYS[kind]}: {today} {link}"
    if re.search(rf"^- {KEYS[kind]}:.*$", t, re.M):   # 다시 올렸으면 새 주소로 바꾼다 (예전 주소는 logs/인스타게시.jsonl 에 남음)
        t = re.sub(rf"^- {KEYS[kind]}:.*$", lambda m: line, t, count=1, flags=re.M)
    elif "\n- 게시 전 사용자 확인 필요" in t:
        t = t.replace("\n- 게시 전 사용자 확인 필요", f"\n{line}\n- 게시 전 사용자 확인 필요", 1)
    else:
        t = t.replace("\n---", f"\n{line}\n---", 1)
    p.write_text(t, encoding="utf-8")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"때": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "폴더": folder.name,
                            "종류": kind, "주소": link}, ensure_ascii=False) + "\n")


# 카드 이미지들을 업로드하고 여러 장짜리 게시물을 만든다.
def post_cards(media: list, caption: str, cfg: dict) -> str:
    tok, ig, key = cfg["인스타_토큰"], cfg["인스타_계정번호"], cfg.get("imgbb_열쇠", "")
    if not key:
        raise RuntimeError("imgbb 열쇠가 없어요. 자료/인스타_설정.txt 의 imgbb_열쇠= 뒤에 넣어 주세요.")
    kids = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, png in enumerate(media, 1):
            say(f"  카드 {i}/{len(media)} 올리는 중…")
            url = imgbb(_jpg(png, Path(tmp)), key)
            kids.append(_call("POST", f"{GRAPH}/{ig}/media",
                              data={"image_url": url, "is_carousel_item": "true", "access_token": tok})["id"])
    for k in kids:
        wait_ready(k, tok, 3)
    say("  카드를 한 묶음으로 만드는 중…")
    cid = _call("POST", f"{GRAPH}/{ig}/media",
                data={"media_type": "CAROUSEL", "children": ",".join(kids), "caption": caption, "access_token": tok})["id"]
    wait_ready(cid, tok, 5)
    say("  게시하는 중…")
    return publish(cid, ig, tok)


# 동영상 업로드와 게시 완료 확인을 처리한다.
def post_reels(video: Path, caption: str, cfg: dict) -> str:
    tok, ig = cfg["인스타_토큰"], cfg["인스타_계정번호"]
    data = video.read_bytes()
    # 영상 보내기가 인스타 쪽에서 가끔 "ProcessingFailedError"로 실패한다(같은 파일이 다시 보내면 됨, 2026-11-18 확인)
    # → 릴스 자리를 새로 만들어 몇 번 다시 보낸다
    for n in range(1, 6):
        say("  릴스 자리를 만드는 중…" if n == 1 else f"  다시 보내는 중… ({n}번째)")
        r = _call("POST", f"{GRAPH}/{ig}/media", data={"media_type": "REELS", "upload_type": "resumable",
                                                       "caption": caption, "share_to_feed": "true", "access_token": tok})
        cid = r["id"]
        uri = f"https://rupload.facebook.com/ig-api-upload/{GRAPH.rsplit('/', 1)[1]}/{cid}"
        say(f"  영상 보내는 중… ({len(data) // 1_000_000}MB)")
        try:
            _call("POST", uri, body=data, timeout=600,
                  headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(len(data)),
                           "Content-Type": "application/octet-stream"})
            break
        except RuntimeError as e:
            if n == 5:
                raise
            say(f"  인스타가 영상을 못 받았어요({e}). 잠시 뒤 다시 보낼게요.")
            time.sleep(10)
    say("  인스타가 영상을 처리하는 중… (1~3분)")
    wait_ready(cid, tok, 10)
    say("  게시하는 중…")
    return publish(cid, ig, tok)


# 명령행 옵션을 읽고 이 파일의 주요 작업을 실행한다.
def main():
    ap = argparse.ArgumentParser(description="인스타 카드뉴스·릴스 올리기 (사용자 확인 뒤)")
    ap.add_argument("folder", help="content/카드뉴스/날짜 폴더")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--cards", action="store_true", help="카드뉴스(여러 장 묶음)")
    g.add_argument("--reels", action="store_true", help="릴스 영상")
    ap.add_argument("--again", action="store_true", help="이미 올렸어도 한 번 더 올리기 (사용자 확인 뒤)")
    ap.add_argument("--dry-run", action="store_true", help="올리지 않고 무엇을 올릴지만 보기")
    args = ap.parse_args()
    folder = Path(args.folder).resolve()
    kind = "cards" if args.cards else "reels"
    name = "카드뉴스" if kind == "cards" else "릴스"
    if not (folder / "원고.md").is_file():
        say(f"[오류] {folder} 에 원고.md 가 없어요.")
        sys.exit(1)
    p = plan(folder, kind, args.again)
    say(f"[{name}] {len(p['media'])}개 파일: " + ", ".join(m.name for m in p["media"]))
    say(f"[소개글] {len(p['caption'])}자 — " + p["caption"].splitlines()[0][:60] if p["caption"] else "[소개글] 없음")
    if p["why"]:
        say("[멈춤] " + " / ".join(p["why"]))
        sys.exit(1)
    if args.dry_run:
        say("[미리보기] 올리지 않았어요.")
        return
    cfg = settings()
    if not cfg.get("인스타_토큰") or not cfg.get("인스타_계정번호"):
        say("[멈춤] 자료/인스타_설정.txt 에 인스타_토큰·인스타_계정번호가 없어요.")
        sys.exit(1)
    if not media_build.take_lock(folder):   # 같은 폴더를 두 창에서 동시에 올리지 않게
        say("[멈춤] 이 폴더는 지금 다른 작업 중이에요. 끝난 뒤에 다시 눌러 주세요.")
        sys.exit(1)
    try:
        link = post_cards(p["media"], p["caption"], cfg) if kind == "cards" else post_reels(p["media"][0], p["caption"], cfg)
    except (RuntimeError, KeyError, OSError) as e:
        say(f"[멈춤] 인스타에 올리지 못했어요: {e}")
        sys.exit(1)
    record(folder, kind, link)
    say(f"[완료] 인스타에 {name}를 올렸어요: {link}")


if __name__ == "__main__":
    main()
