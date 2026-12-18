# -*- coding: utf-8 -*-
# 파일 역할: 글, 이미지, 음성 생성 요청과 API 사용 기록을 공통 처리한다.
"""
OpenAI API 호출 — 프로그램의 모든 AI 일(글·대화·그림·그림 보기·목소리)을 이 파일 하나로 부른다.

- ask(prompt):     다 쓴 글을 한 번에 돌려준다
- stream(prompt):  쓰는 글을 조각으로 차례로 내놓는다 (웹 화면에 바로 보여 줄 때)
- look(prompt, 그림들):  그림을 보여 주고 글로 답을 받는다 (장면 기획·사진 고르기·글자 검사)
- draw(prompt, 저장할곳, 가로, 세로, 기준그림들):  그림 한 장을 그려 PNG 로 저장한다
- speak(text, 저장할곳):  글을 소리(mp3)로 읽는다

API 열쇠는 환경 변수 OPENAI_API_KEY, 없으면 자료/openai_설정.txt 의 `OPENAI_API_KEY=...` 줄에서 읽는다.
모델 이름은 config.py 의 OPENAI_* 값 한 곳에서 바꾼다.
"""
import base64
import io
import json
import os
import re
import time
from pathlib import Path

import config

REPO_ROOT = Path(__file__).resolve().parent.parent
KEY_FILE = REPO_ROOT / "자료" / "openai_설정.txt"
USAGE_LOG = REPO_ROOT / "logs" / "토큰기록.jsonl"   # 호출마다 한 줄. git에 안 올림
FAIL_LOG = REPO_ROOT / "logs" / "AI_실패.jsonl"

NOT_FOUND = ("OpenAI API 열쇠가 없어요. 환경 변수 OPENAI_API_KEY 를 넣거나 "
             "자료/openai_설정.txt 에 'OPENAI_API_KEY=열쇠' 한 줄을 적어 주세요.")
NAME = "OpenAI"   # 화면·기록에 보이는 AI 이름

_client = None


# OpenAI API 인증에 사용할 키를 확인한다.
def _key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if key or not KEY_FILE.is_file():
        return key
    for line in KEY_FILE.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("OPENAI_API_KEY="):
            return line.split("=", 1)[1].strip()
    return ""


# OpenAI 호출에 필요한 환경을 사용할 수 있는지 확인한다.
def available() -> bool:
    try:
        import openai  # noqa: F401
    except ImportError:
        return False
    return bool(_key())


# 공통 OpenAI 클라이언트를 준비하고 재사용한다.
def client():
    global _client
    if _client is None:
        if not available():
            raise RuntimeError(NOT_FOUND)
        from openai import OpenAI
        _client = OpenAI(api_key=_key(), timeout=config.OPENAI_TIMEOUT, max_retries=2)
    return _client


def _error(e: Exception) -> RuntimeError:
    """OpenAI 오류를 사용자가 읽을 한 줄로."""
    import openai
    if isinstance(e, openai.AuthenticationError):
        return RuntimeError("OpenAI API 열쇠가 맞지 않아요. 열쇠를 다시 확인해 주세요.")
    if isinstance(e, openai.RateLimitError):
        return RuntimeError("OpenAI 사용 한도에 걸렸거나 잔액이 없어요. platform.openai.com 에서 확인해 주세요.")
    if isinstance(e, openai.APITimeoutError):
        return RuntimeError("OpenAI가 너무 오래 걸려 멈췄어요. 다시 시도해 주세요.")
    if isinstance(e, openai.APIStatusError):
        return RuntimeError(f"OpenAI 오류 ({e.status_code}): {str(e.message)[:200]}")
    if isinstance(e, openai.APIConnectionError):
        return RuntimeError("OpenAI에 연결하지 못했어요. 인터넷 연결을 확인해 주세요.")
    return RuntimeError(f"OpenAI 오류: {str(e)[:200]}")


def _log_usage(kind: str, model: str, usage, prompt: str, system: str, sec: float) -> None:
    """토큰 수를 logs/토큰기록.jsonl 에 남긴다. 기록이 안 돼도 일은 멈추지 않는다."""
    try:
        get = (lambda k: getattr(usage, k, None)) if usage is not None else (lambda k: None)
        row = {"때": time.strftime("%Y-%m-%d %H:%M:%S"), "종류": kind, "모델": model,
               "프롬프트자수": len(prompt or ""), "시스템자수": len(system or ""), "초": round(sec),
               "입력": get("input_tokens"), "출력": get("output_tokens")}
        USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with USAGE_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def usage_summary(day: str = None) -> str:
    """그날(기본: 오늘) 호출별 토큰 합계 — 콘솔: python3 automation/openai_api.py"""
    day = day or time.strftime("%Y-%m-%d")
    rows = []
    if USAGE_LOG.is_file():
        for line in USAGE_LOG.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("때", "").startswith(day) and r.get("모델"):
                rows.append(r)
    if not rows:
        return f"{day} 기록 없음"
    tot = lambda k: sum(r.get(k) or 0 for r in rows)
    lines = [f"{day} — {len(rows)}번 호출 | 입력 {tot('입력'):,} · 출력 {tot('출력'):,} 토큰"]
    for r in rows:
        lines.append(f"  {r['때'][11:]} {r['종류']:<8} {r['모델']:<18} 프롬프트 {r['프롬프트자수']:>7,}자 · {r['초']}초 | "
                     f"입력 {r.get('입력') or 0:,} 출력 {r.get('출력') or 0:,}")
    return "\n".join(lines)


# ───────────────── 글 ─────────────────

# 이미지 파일을 API 입력에 사용할 데이터 형식으로 바꾼다.
def _image_part(path: Path) -> dict:
    mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(Path(path).suffix.lower(), "image/png")
    data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return {"type": "input_image", "image_url": f"data:{mime};base64,{data}"}


# 웹 검색으로 쓴 글에 OpenAI가 붙이는 출처 주소 — ([사이트](https://…)) — 는 블로그에 넣지 않는다 (2026-12-02 사용자 결정)
_CITE = re.compile(r" ?\(\[[^\]\n]*\]\(https?://[^)\s]*\)\)|\[([^\]\n]*)\]\(https?://[^)\s]*\)")
_CITE_PART = re.compile(r" ?\((?:\[[^\]\n]*(?:\](?:\([^)\s]*\)?)?)?)?$|\[[^\]\n]*(?:\](?:\([^)\s]*)?)?$| $")


def strip_cites(text: str) -> str:
    """글에서 출처 주소(마크다운 링크)를 뺀다. 링크 글자는 '[이름](주소)'면 이름만, '([이름](주소))'면 통째로 지운다."""
    return _CITE.sub(lambda m: m.group(1) or "", text)


def _no_cites(chunks):
    """흘러오는 글 조각에서 출처 주소를 걸러 낸다. 주소가 될 수도 있는 끝부분은 다음 조각이 올 때까지 잡아 둔다."""
    buf = ""
    for c in chunks:
        buf += c
        m = _CITE_PART.search(buf)   # 끝에 덜 온 주소가 있으면 그 앞까지만 내보낸다 (덜 온 것을 먼저 지우면 바깥 괄호가 남는다)
        hold = m.start() if m and len(buf) - m.start() < 800 else len(buf)
        if hold:
            out = strip_cites(buf[:hold])
            if out:
                yield out
        buf = buf[hold:]
    if buf:
        yield strip_cites(buf)


# 글과 이미지 입력을 묶어 API 요청 옵션을 구성한다.
def _request(prompt: str, system: str = None, research: bool = False, model: str = None, images=None) -> dict:
    content = [{"type": "input_text", "text": prompt}] + [_image_part(p) for p in (images or [])]
    req = {"model": model or config.OPENAI_MODEL, "input": [{"role": "user", "content": content}]}
    if system:
        req["instructions"] = system
    if research:   # 인터넷에서 자료를 찾으며 쓴다 (OpenAI 웹 검색 도구)
        req["tools"] = [{"type": "web_search"}]
    if config.OPENAI_REASONING:
        req["reasoning"] = {"effort": config.OPENAI_REASONING}
    return req


def stream(prompt: str, system: str = None, research: bool = False, model: str = None, images=None, **_ignored):
    """글 조각을 차례로 yield 한다. 실패하면 RuntimeError (이미 내놓은 조각은 그대로 둔 채)."""
    req = _request(prompt, system, research, model, images)
    t0, usage = time.time(), None
    try:
        with client().responses.stream(**req) as s:
            deltas = (e.delta for e in s if e.type == "response.output_text.delta")
            yield from (_no_cites(deltas) if research else deltas)
            final = s.get_final_response()
            usage = final.usage
    except RuntimeError:
        raise
    except Exception as e:
        raise _error(e)
    finally:
        _log_usage("웹검색글" if research else "그림보기" if images else "글", req["model"], usage, prompt, system, time.time() - t0)


def ask(prompt: str, system: str = None, research: bool = False, model: str = None, images=None, **_ignored) -> str:
    """다 쓴 글을 한 번에 돌려준다. 다른 인자(옛 호출의 timeout·effort 등)는 무시한다."""
    req = _request(prompt, system, research, model, images)
    t0, usage = time.time(), None
    try:
        res = client().responses.create(**req)
        usage = res.usage
        text = (res.output_text or "").strip()
        return strip_cites(text).strip() if research else text
    except RuntimeError:
        raise
    except Exception as e:
        raise _error(e)
    finally:
        _log_usage("웹검색글" if research else "그림보기" if images else "글", req["model"], usage, prompt, system, time.time() - t0)


def look(prompt: str, images: list, system: str = None) -> str:
    """그림을 보여 주고 글로 답을 받는다 (그림 보기 모델)."""
    return ask(prompt, system=system, images=[Path(p) for p in images if Path(p).is_file()], model=config.OPENAI_VISION_MODEL)


# ───────────────── 그림 ─────────────────

def _size_for(w: int, h: int) -> str:
    """원하는 가로·세로에 맞는 OpenAI 그림 크기.
    gpt-image-2 계열은 아무 크기(가로·세로 16의 배수, 2560x1440 이하)나 받으므로 같은 비율로 바로 받는다
    — 다른 비율로 받아 잘라 내면 위아래 글자가 잘린다."""
    if config.OPENAI_IMAGE_MODEL.startswith("gpt-image-2"):
        scale = min(1.0, 2560 / max(w, h), 1440 / min(w, h))
        return f"{round(w * scale / 16) * 16}x{round(h * scale / 16) * 16}"
    if abs(w - h) < min(w, h) * 0.15:
        return "1024x1024"
    return "1536x1024" if w > h else "1024x1536"


def draw(prompt: str, dest: Path, width: int = 1024, height: int = 1024, refs=None) -> Path:
    """그림 한 장을 그려 dest(PNG)에 width×height 로 저장한다. refs(기준 그림)가 있으면 그 그림을 보고 그린다."""
    from PIL import Image
    refs = [Path(r) for r in (refs or []) if r and Path(r).is_file()]
    size = _size_for(width, height)
    t0, usage = time.time(), None
    try:
        if refs:
            files = [open(r, "rb") for r in refs]
            try:
                res = client().images.edit(model=config.OPENAI_IMAGE_MODEL, image=files, prompt=prompt[:30000],
                                           size=size, quality=config.OPENAI_IMAGE_QUALITY)
            finally:
                for f in files:
                    f.close()
        else:
            res = client().images.generate(model=config.OPENAI_IMAGE_MODEL, prompt=prompt[:30000],
                                           size=size, quality=config.OPENAI_IMAGE_QUALITY)
        usage = getattr(res, "usage", None)
    except RuntimeError:
        raise
    except Exception as e:
        raise _error(e)
    finally:
        _log_usage("그림", config.OPENAI_IMAGE_MODEL, usage, prompt, "", time.time() - t0)
    if not res.data or not res.data[0].b64_json:
        raise RuntimeError("OpenAI가 그림을 돌려주지 않았어요.")
    img = Image.open(io.BytesIO(base64.b64decode(res.data[0].b64_json))).convert("RGB")
    if img.size != (width, height):   # 비율이 다르면 가운데를 잘라 맞춘다
        scale = max(width / img.width, height / img.height)
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
        left, top = (img.width - width) // 2, (img.height - height) // 2
        img = img.crop((left, top, left + width, top + height))
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "PNG")
    return dest


# ───────────────── 목소리 ─────────────────

def speak(text: str, dest: Path, voice: str = None, speed: float = 1.0) -> Path:
    """글을 OpenAI 목소리로 읽어 mp3 로 저장한다."""
    t0 = time.time()
    try:
        with client().audio.speech.with_streaming_response.create(
                model=config.OPENAI_TTS_MODEL, voice=voice or config.OPENAI_TTS_VOICE, input=text,
                instructions=config.OPENAI_TTS_STYLE, response_format="mp3", speed=speed) as res:
            res.stream_to_file(str(dest))
    except RuntimeError:
        raise
    except Exception as e:
        raise _error(e)
    finally:
        _log_usage("목소리", config.OPENAI_TTS_MODEL, None, text, "", time.time() - t0)
    return Path(dest)


# ───────────────── 기록 ─────────────────


def log_fail(where: str, why: str) -> None:
    """AI가 일을 못 했을 때 까닭을 남긴다 — 웹 진행 칸에만 보이고 사라지지 않게."""
    FAIL_LOG.parent.mkdir(parents=True, exist_ok=True)
    with FAIL_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"때": time.strftime("%Y-%m-%d %H:%M:%S"), "어디": where, "까닭": str(why)[:500]},
                           ensure_ascii=False) + "\n")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "test":   # 열쇠·모델이 되는지 짧게 확인: python3 automation/openai_api.py test
        print(ask("한 단어로만 답하세요: 안녕?"))
    else:
        print(usage_summary(sys.argv[1] if len(sys.argv) > 1 else None))
