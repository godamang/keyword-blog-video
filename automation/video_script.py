# -*- coding: utf-8 -*-
# 파일 역할: 블로그 원문을 유튜브 대본과 카드뉴스, 릴스 원고로 바꾼다.
"""블로그 글 하나로 유튜브 대본(12챕터, 3~4분)과 같은 뼈대의 카드뉴스 원고·릴스 대본을 쓰고 저장한다.
쓴 원고는 금칙어·그림 수·대본 길이만 확인한다. 내용은 사용자가 읽고 확인한다.

콘솔과 웹(/api/video-script)이 같은 이 파일을 쓴다. 저장한 날짜 폴더로 media_build.py 가 그림 → 카드뉴스 → 유튜브 영상을 만든다.

사용법 (프로젝트 폴더에서):
    python automation/video_script.py content/2026-10-28_네이버블로그_주제.md
    python automation/video_script.py --cards 2026-11-02   # 사용자가 고친 유튜브 대본으로 카드뉴스 글·릴스만 다시 쓰기
"""
import argparse
import datetime
import re
import sys
from pathlib import Path

import config
import openai_api
import daily_marketing

ROOT = Path(__file__).resolve().parent.parent
# 카드뉴스 12장 = 유튜브 12챕터 = 릴스 12줄
CHAPTERS = 12
# 카드뉴스·릴스는 8장:
# 카드는 유튜브 12챕터 중 핵심 8개를 골라 그 챕터의 유튜브 그림(글자 없는 그림)을 쓴다. 카드뉴스는 정보 카드형(제목·체크·숫자·아래 한 줄, 2026-11-12), 릴스는 카드 제목 한 줄씩.
CARDS = 8
# 유튜브 그림은 12챕터 × 2장 = 24장, 모두 다른 장면.
# 챕터 첫 그림 유튜브_N_1(제목 있음) + 둘째 그림 유튜브_N_2(글자 없는 다른 장면, 카드뉴스 그림 상자에도 씀). _0 중복본은 없다.
PICS_PER_CHAPTER = 2
YT_MIN_PICS = CHAPTERS * PICS_PER_CHAPTER


def pic_issues(script: str) -> list:
    """대본의 그림 자리가 챕터마다 정확히 PICS_PER_CHAPTER개(합계 YT_MIN_PICS개)인지. 어긋난 챕터만 고칠 점으로."""
    body = script.split("## 전체 대본", 1)[-1].split("## 설명란", 1)[0]
    counts = [len(re.findall(r"^\(그림:", sec, re.M)) for sec in re.split(r"^###\s", body, flags=re.M)[1:]]
    bad = [f"{i}번 {n}개" for i, n in enumerate(counts, 1) if n != PICS_PER_CHAPTER]
    if not bad and sum(counts) == YT_MIN_PICS:
        return []
    return [{"quote": f"(그림:) {sum(counts)}개" + (f" — 챕터 {', '.join(bad)}" if bad else ""),
             "fix": f"'(그림: AI 기획)' 줄을 챕터마다 정확히 {PICS_PER_CHAPTER}개씩, 모두 {YT_MIN_PICS}개로 "
                    f"(챕터 첫 줄에 하나, 챕터 중간에 하나 — 두 그림은 서로 다른 장면)"}]
# 대본 길이: 바탕 블로그 글의 3분의 2쯤.
# 예전에는 1,100~1,300자로 고정이라 블로그가 짧아져도(당시 기준) 대본이 블로그만큼 길었다 → 블로그 글자 수에 맞춰 정한다.
YT_RATIO = (0.6, 0.7)
YT_LEN_TOL = 50   # 이만큼은 넘어도 다시 쓰지 않는다


def blog_len(blog: str) -> int:
    """바탕 블로그 본문의 공백 뺀 글자 수 ([📸 …]·[실제 사례 필요] 같은 대괄호 줄, 소제목 기호 제외)."""
    body = "\n".join(l for l in blog.splitlines() if not l.strip().startswith("["))
    return len(re.sub(r"[\s#*>`|]", "", body))


def yt_len(blog: str) -> tuple:
    """대본 목표 글자 수 = 블로그의 60~70%."""
    n = blog_len(blog)
    return (round(n * YT_RATIO[0] / 10) * 10, round(n * YT_RATIO[1] / 10) * 10)


PIC_HOLD = "AI 기획"


def hold_pictures(text: str) -> str:
    """글 작가는 그림 장면을 쓰지 않는다: '(그림: …)'·'- 그림 장면: …'을 'AI 기획' 자리표시자로 바꾼다
    (장면은 그림 담당 AI가 정한다). 모델이 장면을 써 와도 저장 전에 지운다."""
    text = re.sub(r"^\(그림:[^\n]*\)[ \t]*$", f"(그림: {PIC_HOLD})", text, flags=re.M)
    return re.sub(r"^- 그림 장면:[^\n]*$", f"- 그림 장면: {PIC_HOLD}", text, flags=re.M)


def script_len(yt_part: str) -> int:
    """'## 전체 대본' 칸의 공백 뺀 글자 수 ((그림:) 줄·### 챕터 제목 줄 제외)."""
    body = yt_part.split("## 전체 대본", 1)[-1].split("## 설명란", 1)[0]
    body = "\n".join(l for l in body.splitlines() if not l.strip().startswith(("(그림:", "#")))
    return len(re.sub(r"\s", "", body))


# 대본 길이가 블로그 원문 기준 범위에 맞는지 검사한다.
def len_issue(yt_part: str, blog: str) -> list:
    lo, hi = yt_len(blog)
    n = script_len(yt_part)
    if lo - YT_LEN_TOL <= n <= hi + YT_LEN_TOL:
        return []
    what = "줄여서" if n > hi else "늘려서"
    return [{"quote": f"대본 {n:,}자", "fix": f"'## 전체 대본'을 공백 빼고 {lo:,}~{hi:,}자로 {what} "
             f"(지금 {n:,}자, 바탕 블로그 {blog_len(blog):,}자의 3분의 2쯤) — 챕터 수·'(그림:)' 줄 수는 그대로, "
             f"블로그 문장을 옮겨 적지 말고 챕터마다 핵심 한두 문장만 남긴다"}]
MARK_YT, MARK_CARD, MARK_END = "<<<유튜브 대본>>>", "<<<카드 원고>>>", "<<<끝>>>"


# 진행 메시지를 즉시 출력해 웹 화면에서도 진행 상황을 볼 수 있게 한다.
def say(msg: str):
    print(msg, flush=True)


# 영상 작가가 읽는 참고 자료 — 따로 두지 않는다(블로그 글에 있는 사실만 쓴다)
VIDEO_FACTS = []


# 영상 작성에 사용할 참고 자료를 모은다.
def video_context() -> str:
    parts = []
    for rel in VIDEO_FACTS:
        p = ROOT / rel
        if p.exists():
            parts.append(f"===== {rel} =====\n{p.read_text(encoding='utf-8').strip()}")
    return "\n\n".join(parts)


def standards() -> str:
    """하나뿐인 기준 문서(SEO) — 없으면 빈 글자."""
    try:
        return daily_marketing.doc_bundle()
    except Exception:
        return ""


# 기준 문서·참고 자료는 프롬프트가 아니라 시스템 지시로 (대본 → 고쳐 쓰기 → 카드뉴스가 같은 자료를 캐시로 읽는다, 2026-11-10)
# 영상 작성 기준과 참고 자료를 시스템 지시로 구성한다.
def video_system() -> str:
    std, facts = standards(), video_context()
    return ("[기준 문서 — 반드시 지킬 것]\n\n" + (std or "(기준 문서 없음 — 일반적인 원칙으로 쓴다)")
            + ("\n\n[참고 자료 — 여기 없는 사실은 쓰지 말 것]\n\n" + facts if facts else "")
            + "\n\n[사실] 블로그 글에 없는 사실·숫자·사례는 쓰지 않는다.")


VIDEO_DOCS_NOTE = "(기준 문서는 시스템 지시에 있다 — 그대로 지키고, 블로그 글에 없는 사실은 쓰지 않는다)"


# 깔때기 규칙 — 유튜브 대본·카드뉴스·릴스 공통 (두 프롬프트가 같은 글을 쓴다)
FUNNEL_RULE = """- 문제를 꺼내면 이 글의 답으로 잇습니다:
  질문·걱정을 던진 챕터·카드 다음에는 블로그 글이 그 문제에 내놓은 답(글에 적힌 방법·관점)이 이어져야 합니다. 자세한 방법 전부는 블로그 글로 남깁니다.
  유튜브 대본·카드뉴스·릴스 모두 "문제와 내용을 말하고 → 이 글의 답으로 푼다"로 이어 갑니다: 문제·내용만 늘어놓고 끝나는 챕터를 쓰지 않습니다.
  블로그 문장을 옮기다 이 흐름이 끊기면 블로그보다 이 흐름을 따릅니다(블로그에 없는 사실은 더하지 않음).
- **답은 그 글의 내용으로, 틀은 글마다 다르게**: 답은 이 블로그 글이 꺼낸 바로 그 문제에, 이 글에 적힌 말·사례·방법으로 합니다.
  어느 글에나 붙는 일반 문장("차근차근 하면 돼요", "답은 여기 있어요")만으로 답하지 않습니다 — 그 글에만 맞는 말로 씁니다.
  챕터마다 끝줄을 같은 꼴로 맺지 않습니다. 답을 잇는 방식을 챕터마다 바꿉니다(글에 나온 사례로, 장면으로,
  보는 사람에게 되묻는 질문으로, 블로그의 결론 문장으로 등). 문제 하나에 답 하나가 꼭 번갈아 와야 하는 것도 아닙니다 — 문제 두세 개를 모아 한 번에 답해도 됩니다.
  카드 태그·정리 카드·마지막 안내 카드의 문장도 글마다 새로 씁니다. 아래 [최근 만든 대본·카드뉴스]와 챕터 끝맺음·카드 짝·정리·안내 문구가 같은 꼴이면 안 됩니다.
"""


def recent_works_block(n: int = 3, exclude: str = "") -> str:
    """최근에 만든 유튜브 대본의 챕터 제목과 카드뉴스의 태그·제목을 보여 준다 — 같은 틀을 되풀이하지 않게
    (블로그 작가가 최근 글 3편을 받는 것과 같은 방식)."""
    out = []
    files = sorted((p for p in (ROOT / "content").glob("*_유튜브_*.md") if exclude and exclude not in p.name or not exclude), reverse=True)[:n]
    for p in files:
        t = p.read_text(encoding="utf-8")
        chapters = re.findall(r"^### \d+\. (.+)$", t.split("## 설명란", 1)[0], re.M)
        ends = []
        for block in re.split(r"^### \d+\. .+$", t.split("## 전체 대본", 1)[-1].split("## 설명란", 1)[0], flags=re.M)[1:]:
            lines = [l for l in block.strip().splitlines() if l.strip() and not l.startswith("(그림:")]
            if lines:
                ends.append(lines[-1].strip())
        m = re.search(r"^- 카드뉴스:\s*(\S+)", t, re.M)
        cards = ""
        if m and (ROOT / m.group(1)).is_file():
            c = (ROOT / m.group(1)).read_text(encoding="utf-8")
            cards = " / ".join(f"[{tag}] {title}" for tag, title in
                               re.findall(r"^- 태그:\s*(.+)\n(?:- 번호:.*\n)?- 제목:\s*(.+)$", c, re.M))
        out.append(f"- {p.name}\n  챕터: {' · '.join(chapters)}\n  챕터 끝줄: {' / '.join(ends)}" + (f"\n  카드: {cards}" if cards else ""))
    if not out:
        return ""
    return "[최근 만든 대본·카드뉴스 — 이것들과 챕터 끝맺음·카드 짝·정리·마무리 문구를 다른 꼴로 쓴다]\n" + "\n".join(out) + "\n"


FORMAT = f"""[출력 형식 — 이 모양을 그대로. 다른 말 없이 아래 두 덩어리만]
{MARK_YT}
## 제목 3안
1. (키워드를 앞에, 뒤는 후킹)
2.
3.

## 전체 대본


### 1. (챕터 제목)
(그림: AI 기획)
짧은 문장 한 줄
짧은 문장 한 줄
짧은 문장 한 줄
(그림: AI 기획)
짧은 문장 한 줄
…
(챕터마다 '(그림: AI 기획)' 줄 정확히 {PICS_PER_CHAPTER}개 — 챕터 첫 줄에 하나, 챕터 중간에 하나. 영상 전체 그림 {YT_MIN_PICS}장, 모두 서로 다른 장면. 그림 하나에 문장 1~3줄.
 괄호 안에는 '(그림: AI 기획)' 글자 그대로만 쓴다. 배경·인물·표정·행동·소품·구도는 쓰지 않는다 — 장면은 OpenAI가 원고를 읽고 정한다.
 각 챕터의 둘째 그림(글자 없는 다른 장면)은 카드뉴스 그 장의 그림으로도 쓴다.)
(### {CHAPTERS}. 까지. 모두 합쳐 공백 뺀 글자 수는 [오늘 작업]의 '대본 길이'(바탕 블로그의 3분의 2쯤)를 지킨다. 챕터마다 2~4줄.
 블로그를 그대로 옮겨 읽지 않는다 — 필요한 것 중심으로 3분의 2쯤으로 줄인다. 블로그 한 단락을 한 챕터에 다 옮기지 않고 핵심 한두 문장만 남긴다. 같은 말 반복으로 채우지 않는다.
 마지막 챕터 끝 줄은 짧은 마무리 안내 한 줄 — 이름·전화번호는 쓰지 않는다)

## 설명란
(4줄 이내: 시선을 끄는 후킹 한 줄 요약 / 안내 한 줄 / "[블로그 글 주소 — 올린 뒤 넣기]" /
 "※ 일러스트와 AI 음성으로 만든 영상입니다." — 주소·전화·메일·블로그·홈페이지는 프로그램이 붙이므로 쓰지 않는다)

## 태그
(쉼표로)
{MARK_CARD}
- 썸네일: 블로그 둘째 줄과 같은 주제 키워드 / 큰 글자 첫 줄 / 큰 글자 둘째 줄
- 썸네일 후보: 블로그 둘째 줄과 같은 주제 키워드 / 첫 줄 / 둘째 줄
- 썸네일 후보: …
- 썸네일 후보: …
- 블로그 썸네일: 대표 키워드 / 주제 핵심 검색어 // 제목 줄 / 제목 줄
(블로그 썸네일: '//' 앞은 위쪽 키워드 두 줄(대표 키워드 + 글의 핵심 검색어), 뒤는 사진 위 흰 띠 제목 2줄, 질문·반전·결론 후킹, 한 줄 9자 안팎)
(썸네일 문구: 정답 대신 질문, 줄임말·숫자 은어 금지, 각 줄 10자 이내. 사용자가 고른 블로그 썸네일 문구가 있으면 프로그램이 그 문구로 바꾼다. '/' 는 칸 나눔에만)

## 카드 ({CARDS}장)

### 1. 표지
- 태그: (누구에게 하는 말인지 짧게)
- 제목:
- 작은 글: (제목 아래 한 줄 — 보는 사람이 품을 물음)
- 그림: 챕터 1

### 2. (이름)
- 태그: (그 챕터 이름과 같은 말)
- 제목: (2줄 안 = 띄어쓰기 포함 22자 안, 길면 끝말을 빼고 뜻만, **강조** 하나)
- 질문: 보는 사람의 물음 / 보는 사람의 물음   ← 공감 카드에만, 2개
- 목록: 살펴볼 것 / 살펴볼 것   ← 한 줄 22자 안팎, 2개까지, 줄마다 **강조** 하나
- 숫자: 이름 숫자단위 / 이름 숫자단위   ← 블로그에 숫자가 있을 때 한 장만 (예: 기간 12주 / 단계 3개)
- 숫자 설명: (그 숫자가 무엇인지 한 줄 — 출처·범위)
- 비교: 왼쪽 제목: 한 줄 / 오른쪽 제목: 한 줄   ← 둘을 견줄 때만
- 그림: 챕터 3
(### {CARDS}. 까지. 카드는 정보 카드형으로 쓴다.
 한 카드에는 질문·목록·숫자·비교 중 하나만 쓴다. 1번은 표지(작은 글), 2번은 공감(질문), 마지막 장은 태그 "꼭 기억하세요"처럼 정리 + 안내(목록 2줄, 둘째 줄은 블로그 글 안내로). 질문·목록은 2줄까지, '아래' 한 줄 요약은 쓰지 않는다.
 카드는 유튜브 {CHAPTERS}챕터 중 핵심 {CARDS}개를 챕터 순서대로 고른다. '- 그림: 챕터 N'은 그 카드가 줄인 유튜브 챕터 번호 — 프로그램이 그 챕터의 글자 없는 그림을 카드에 쓴다.
 장면은 쓰지 않는다 — 그림은 유튜브 대본의 그림 자리로 OpenAI가 정하고 그린다. '그림 장면'·'실제 사진'·'유튜브 썸네일 사진' 줄은 쓰지 않는다.
 카드뉴스 짜임은 "문제를 던지고, 이 글의 답으로 받는다"이다: 블로그가 꺼낸 문제·걱정을 카드로 던지고 이 글에 적힌 말·사례·방법으로 받는다.
 태그는 고정 꼬리표가 아니라 그 답의 내용으로 짓는다. 정보를 다 주지 않는다 — 무엇이·왜 중요한지까지, 방법·순서는 블로그 글로.
 카드만 넘겨 봐도 블로그 글의 결론이 전달되게 쓴다. 문장 중간을 잘라 앞뒤 없이 읽히는 말·뜻이 바뀌는 말을 쓰지 않는다. 썸네일 질문의 답도 카드 한 장에 담는다.)

## 인스타 캡션 (초안)
(카드뉴스에 붙일 소개글. 5~8줄 + 해시태그 — 찾을 만한 키워드로 20개 안팎. 주소·전화·메일·블로그·홈페이지는 프로그램이 붙이므로 쓰지 않는다)

## 릴스 캡션
(릴스에 붙일 소개글 — 카드뉴스 캡션과 다른 글로. 짜임:
 ① 질문형 첫 줄(릴스 1번 줄의 질문) ② 문제 설명 2~3줄 ③ ✔ 체크리스트 3~5개(이 글의 내용으로) ④ 왜 중요한지·글쓴이의 관점 1~2줄
 ⑤ 방법(블로그 글에 있는 내용만) ⑥ 관련 주제 ✔ ⑦ 마무리 안내 한 줄(릴스 마지막 줄의 말로)
 ⑧ 해시태그 — 찾을 만한 키워드로 20개 안팎. 위치·연락처는 쓰지 않는다)

## 릴스 대본 (30초 안팎)
1: (질문 하나 — 첫 2초에 멈추게)
2: (그 문제에 대한 답 — 이 글이 어떻게 풀어 주는지)
…
{CARDS}: (마무리 안내 한 줄 — 이 글의 말로, 글마다 다르게)
(한 줄 = 자막 한 줄 = 카드뉴스 글 한 줄(15~22자로 짧게), 맨 앞 숫자 = 그때 화면에 보일 카드 번호. 카드 1~{CARDS}번에 한 줄씩 {CARDS}줄, 공백 뺀 글자 110~160자.
 위 유튜브 대본의 축약이다 — 유튜브 대본 문장에서 골라 줄여 쓰고 새 내용을 더하지 않는다.
 N번째 줄은 카드 N의 '- 제목:' 문장에서 **·__만 뺀 그대로 쓴다(저장할 때 프로그램이 카드 제목으로 맞춘다). 카드의 목록·아래 줄은 릴스에 넣지 않는다.
 블로그 소제목 순서대로 [문제 → 이 글의 답]으로 잇고 → 이 글의 결론 → 마무리 안내. 숫자·방법을 늘어놓지 않는다. 촬영 없이 카드 그림으로 만든다)
{MARK_END}"""


# 블로그 원문을 영상과 카드 원고로 변환할 AI 요청문을 만든다.
def build_prompt(blog: str, topic: str) -> str:
    return f"""당신은 유튜브·카드뉴스 작가입니다. 아래 블로그 글을 바탕으로
① 유튜브 가로 영상 대본(3~4분, 챕터 {CHAPTERS}개)과 ② 그 대본을 줄인 인스타 카드뉴스 원고({CARDS}장)·릴스 대본({CARDS}줄)을 한 번에 쓰세요.
블로그 글은 사용자가 직접 고쳐 확정한 최종본입니다.
- 블로그를 그대로 옮겨 읽지 말고 **필요한 것 중심으로 줄이세요**. 블로그 소제목 순서는 지키고, 챕터마다 핵심 질문 → 글쓴이의 답만 남깁니다.
  글쓴이가 넣은 질문("진짜 혼자 준비가 가능할까요?" 같은 것)과 주장은 문장을 거의 그대로 살리고, 줄이는 건 예시·설명·부연 문단입니다(빼거나 한 문장으로).
  **이건 요약입니다**:
  블로그 문장을 차례로 옮겨 적으면 안 됩니다. 블로그 한 단락은 대본 한두 줄이 됩니다.
- 말투는 영상용 해요체. 블로그에 없는 내용·사실·예시를 더하지 마세요.
- 사진 자리([📸 …])와 [실제 사례 필요]·[확인 필요] 같은 빈자리는 반드시 빼고, 예시·부연 설명도 줄여서 블로그의 3분의 2쯤으로 만듭니다.
{FUNNEL_RULE}
카드뉴스·릴스는 유튜브 {CHAPTERS}챕터 중 핵심 {CARDS}개를 골라 줄이고, 고른 챕터의 유튜브 그림을 씁니다('- 그림: 챕터 N'). 블로그 글에 있는 사실만 씁니다(글을 그대로 읽는 대본 금지).
블로그 글의 [실제 사례 필요]·[확인 필요]·[근거 필요] 자리와 그 문장은 영상·카드에 쓰지 않습니다.
같은 주제로 이미 만든 영상·글과 제목·질문·구성이 겹치지 않게 이번 블로그 글만의 각도로 씁니다.
[블로그 글이 바탕]
- 대본은 바탕 블로그 글의 순서·질문·주장을 따르되 줄인다(위 설명). 블로그에 없는 새 주제·예시를 끌어오지 않는다.
- 블로그 글이 이미 '다 알려 주지 않기'를 지킨 최종본이므로, 아래 규칙 때문에 블로그에 없는 말을 새로 만들지는 않는다(줄이기는 한다).

[짧게 — 촬영이 아니라 그림 영상이라 기획서가 길 필요 없다]
- 기획 요약·챕터 표·확인 목록 같은 기획서는 쓰지 않는다. 위 형식의 칸만 쓴다.

[다 알려 주지 않기 — 자세한 내용은 블로그 글에서 보도록, 내용을 전부 알려 주지 않는다]
- 영상·카드는 무엇이 중요한지와 왜 그런지까지만. 구체적인 순서 전체, 체크리스트 세부, 사람마다 다른 맞춤 계획은
  풀어 주지 않고 "자세한 내용은 블로그 글에서 확인하세요"로 남긴다.
- 챕터마다 핵심 1~2개만. 카드 목록·질문은 2~3개, 방법이 아니라 '살펴볼 것'으로.
- 영상 끝과 카드 마지막 장은 "자세한 내용은 블로그 글에서"로 모이게 하되, 문장은 글마다 새로 쓴다(고정 문장 되풀이 금지).
[자주 틀리는 것 — 처음부터 지킨다]
- 증거(경력·실적·추천 등)는 영상 전체에서 1~2개만. 대본·카드에 여러 개를 늘어놓지 않는다.
- 챕터 길이를 고르게(한 챕터에 여러 이야기를 몰지 않는다). 카드 태그는 그 챕터 이름과 같은 말로.
- "따라잡을 수 있다", "~하면 됩니다"처럼 결과를 약속하는 말 대신 "~할 길이 있다", "~를 함께 살펴봅니다". ("해보·해 보세요"는 금칙어)
- 썸네일·제목에 줄인 말("준비 0")·영어("OK")를 쓰지 않는다. 기관·상품 이름은 원래 이름으로. 썸네일은 답을 숨기고 질문만.
- 일정·규정·수치처럼 블로그 글에 없는 사실은 단정하지 말고 "공식 안내에서 확인하세요"로만.
  블로그 글에 있어도 근거([근거: SRC-000])가 없는 주장은 영상에 옮기지 않는다.
- 대본과 카드의 같은 내용은 같은 낱말로(예: 대본 "생각의 흐름" ↔ 카드 "생각의 흐름").
- 블로그의 높임·뜻을 바꾸지 않는다: "전문가들이 추천해 주십니다"를 "추천해 주세요"(부탁하는 말)로 바꾸지 않는다.

{recent_works_block()}
[오늘 작업]
- 주제: {topic}
- 대본 길이: '## 전체 대본'을 공백 빼고 {yt_len(blog)[0]:,}~{yt_len(blog)[1]:,}자 (바탕 블로그 {blog_len(blog):,}자의 3분의 2쯤). 블로그와 길이가 비슷하면 안 된다.

{daily_marketing.COMMON_RULES}

{FORMAT}

[기준 문서 · 참고 자료]
{VIDEO_DOCS_NOTE}

[바탕 블로그 글]
{blog}"""


# 발견된 문제와 수정 방향을 AI 요청문에 넣는다.
def build_revise_prompt(first_prompt: str, draft: str, issues: list) -> str:
    fixes = "\n".join(f"- {i.get('quote', '')} → {i.get('fix', '')}" for i in issues) or "- 형식을 맞춰 다시 쓰기"
    return f"""{first_prompt}

[지난 원고]
{draft}

[고칠 점 — 아래 지적한 곳만 고치고, 지적받지 않은 문장·구성은 지난 원고 그대로 두세요.
 새 사실·새 주장을 더하지 마세요. 같은 형식으로 처음부터 끝까지 출력하세요]
{fixes}"""


def split_draft(text: str):
    """모델 출력 → (유튜브 본문, 카드 원고 본문). 표시가 없으면 None."""
    if MARK_YT not in text or MARK_CARD not in text:
        return None
    yt = text.split(MARK_YT, 1)[1].split(MARK_CARD, 1)[0].strip()
    card = text.split(MARK_CARD, 1)[1].split(MARK_END, 1)[0].strip()
    # 공통 규칙의 근거 표시([근거: SRC-000])가 대본·카드에 섞여 나오는 일이 있다 — 소리 내 읽고 화면에 나가는 글이라 지운다
    tag = r"[ \t]*\(?\[근거[^\]\n]*\]\)?"
    return re.sub(tag, "", yt), re.sub(tag, "", card)


# ───────────────────────── 저장 ─────────────────────────

def blog_parts(path: Path):
    """블로그 파일 → (제목, 본문). 본문은 표시 사이 글."""
    t = path.read_text(encoding="utf-8")
    title = re.search(r"^## 제목\s*\n+(.+)$", t, re.M)
    body = t.split(daily_marketing.BODY_START, 1)[-1].split(daily_marketing.BODY_END, 1)[0].strip() \
        if daily_marketing.BODY_START in t else t
    return (title.group(1).strip() if title else path.stem), body


# 날짜별 제작 결과를 저장할 폴더 경로를 준비한다.
def new_folder(date: str) -> Path:
    base = ROOT / config.CARD_DIR
    d, n = base / date, 2
    while d.exists():
        d = base / f"{date}_{n}"
        n += 1
    d.mkdir(parents=True)
    return d


# 카드 제목 = 릴스 문장
# AI가 둘을 따로 쓰면 12줄 중 1줄만 같게 나온 일이 있어서(11-03 시험), 쓴 뒤에 카드 제목을 릴스 줄에 그대로 옮긴다.
# 카드 제목과 릴스 대본 문장을 일치시킨다.
def sync_reels(card: str) -> str:
    if "## 릴스 대본" not in card:
        return card
    pre, rest = card.split("## 릴스 대본", 1)
    titles = {}
    for m in re.finditer(r"^### (\d+)\.[^\n]*\n(.*?)(?=^### |\Z)", pre, re.M | re.S):
        t = re.search(r"^- 제목:\s*(.+)$", m.group(2), re.M)
        if t:
            titles[m.group(1)] = re.sub(r"\s+", " ", t.group(1).replace("**", "").replace("__", "")).strip()
    first, _, after = rest.partition("\n")
    body, sep, more = after.partition("\n## ")   # 릴스 대본 칸 안에서만 바꾼다
    body = re.sub(r"^(\d+):[ \t]*.*$", lambda m: f"{m.group(1)}: {titles[m.group(1)]}" if m.group(1) in titles else m.group(0),
                  body, flags=re.M)
    return f"{pre}## 릴스 대본{first}\n{body}{sep}{more}"


# 작성 결과를 날짜별 폴더와 파일에 저장한다.
def save(date: str, blog_path: Path, title: str, yt: str, card: str, r: dict, log: list) -> Path:
    base = re.sub(r"^\d{4}-\d{2}-\d{2}_네이버블로그_", "", blog_path.stem) if blog_path else "주제"
    yt_path = ROOT / "content" / f"{date}_유튜브_{base}.md"
    n = 2
    while yt_path.exists():
        yt_path = ROOT / "content" / f"{date}_유튜브_{base}_{n}.md"
        n += 1
    btxt = blog_path.read_text(encoding="utf-8") if blog_path and blog_path.exists() else ""
    own = "- 작성: 사용자 직접 작성" in btxt
    edited = "- 사용자 수정:" in btxt   # 사용자가 웹에서 고친 글
    status = (("사용자가 직접 쓴 블로그 글의 요약" if own else "사용자가 고친 블로그 글의 요약" if edited
               else "블로그 글의 요약") + " · 사용자 확인 필요"
              + (f" · 확인할 곳 {len(r['left'])}개" if r.get("left") else ""))
    blog_rel = blog_path.relative_to(ROOT).as_posix() if blog_path else "(웹에서 방금 쓴 글)"
    folder = new_folder(date)
    card_rel = (folder / "원고.md").relative_to(ROOT).as_posix()
    history = "\n".join(f"- {x}" for x in log)
    yt_path.write_text(
        f"# 유튜브 기획 — {title}\n\n- 작성일: {date}\n- 바탕 블로그 글: {blog_rel}\n- 카드뉴스: {card_rel}\n"
        f"- 형식: 가로 16:9, 3~4분, 챕터 {CHAPTERS}개, 카드뉴스·릴스 {CARDS}장\n"
        f"- 상태: {status}\n- 게시 전 사용자 확인 필요\n\n{config.yt_with_contact(yt)}\n\n## 만든 기록\n{history}\n", encoding="utf-8")
    card = sync_reels(card)
    card_head, card_body = (card.split("## 카드", 1) + [""])[:2]
    (folder / "원고.md").write_text(
        f"# 카드뉴스 원고 — {title}\n\n- 작성일: {date}\n- 블로그 글: {blog_rel}\n"
        f"- 유튜브 대본: {yt_path.relative_to(ROOT).as_posix()}\n{card_head.strip()}\n- 상태: {status}\n"
        f"- 게시 전 사용자 확인 필요\n\n{with_captions('## 카드' + card_body)}\n\n## 만든 기록\n{history}\n", encoding="utf-8")
    # 바탕 블로그 글에 '유튜브: 만듦' 표시 (웹 '바탕 블로그 글' 목록 규칙)
    if blog_path:
        t = blog_path.read_text(encoding="utf-8")
        if not re.search(r"^- 유튜브: 만듦", t, re.M):
            line = f"- 유튜브: 만듦 {date} (content/{yt_path.name})"
            t = re.sub(r"^(- 게시 전 사용자 확인 필요.*)$", lambda m: line + "\n" + m.group(1), t, count=1, flags=re.M)
            blog_path.write_text(t, encoding="utf-8")
    return folder


def script_ask(p: str, where: str = "다시 쓰기") -> str:
    """대본·카드 글을 쓰는 AI (OpenAI)."""
    return openai_api.ask(p, system=video_system())


def _draft(ask, prompt: str, body: str, who: str = "OpenAI"):
    """대본+카드 원고 한 벌을 쓰고 금칙어·그림 수·대본 길이만 확인해 한 번 고쳐 쓴다. → (parts | None, 남은 확인, 기록)
    대본은 블로그 글의 요약이다 — 금칙어·형식만 확인하고, 내용은 사용자가 읽고 확인한다."""
    text, log, parts, issues = ask(prompt), [], None, []
    for attempt in range(3):   # 길이·금칙어가 안 맞으면 두 번까지 고쳐 쓴다
        parts = split_draft(text)
        # 표시가 없으면 대본과 카드를 나눌 수 없어 그때만 다시 받는다.
        issues = [] if parts else [{"quote": "표시", "fix": f"{MARK_YT} / {MARK_CARD} / {MARK_END} 표시로 두 덩어리를 나눠 쓰기"}]
        if parts:
            issues += [{"quote": w, "fix": f"금칙어 '{w}'를 다른 말로"}
                       for w in daily_marketing.banned_found(f"{parts[0]}\n{parts[1]}")]
            issues += pic_issues(parts[0])
            issues += len_issue(parts[0], body)
            nums = sorted(int(x) for x in re.findall(r"^###\s*(\d+)\.", parts[1], re.M))
            if nums != list(range(1, CARDS + 1)):   # 카드가 1~8번이 아니면 카드뉴스를 만들 수 없다
                issues.append({"quote": f"카드 번호 {nums}", "fix": f"카드를 '### 1.'부터 '### {CARDS}.'까지 빠짐·겹침 없이 {CARDS}장으로"})
        if not issues or attempt == 2:
            break
        say(f"   {who}: 금칙어·그림 수·대본 길이를 고쳐 다시 쓰는 중…")
        log.append("고칠 것: " + " / ".join(i["fix"] for i in issues))
        text = ask(build_revise_prompt(prompt, text, issues))
    return parts, issues, log


# 블로그 원문에서 영상 및 카드 원고 작성 과정을 실행한다.
def run(blog_path: Path = None, blog_text: str = "", topic: str = "", date: str = "") -> Path:
    date = date or datetime.date.today().isoformat()
    if blog_path:
        title, body = blog_parts(blog_path)
    else:
        title, body = topic or "주제", blog_text
    if not body.strip():
        raise ValueError("바탕 블로그 글이 비어 있어요.")
    prompt = build_prompt(body, topic or title)
    # 대본은 블로그 글의 요약이다. 금칙어·형식만 확인하고, 안 맞으면 고쳐 쓴다. 내용은 사용자가 읽고 확인한다.
    say("① 블로그 글을 유튜브 대본·카드뉴스·릴스로 요약하는 중… OpenAI가 써요 (1~3분)")
    parts, issues, log = _draft(script_ask, prompt, body)
    if not parts:
        raise RuntimeError("원고를 정해진 모양으로 받지 못했어요. 다시 눌러 주세요.")
    log.append("남은 확인: " + (" / ".join(i["fix"] for i in issues) if issues else "없음"))
    r = {"left": issues}
    yt, card = hold_pictures(parts[0]), hold_pictures(parts[1])
    # 썸네일 문구는 사용자가 고른 블로그 썸네일 하나로 블로그·유튜브·카드 모두 같게
    chosen = re.search(r"^- 블로그 썸네일:\s*(.+//.+)$", blog_path.read_text(encoding="utf-8"), re.M) if blog_path else None
    if chosen:
        top, hook = chosen.group(1).split("//", 1)
        top = [x.strip() for x in top.split("/") if x.strip()]
        hook = [x.strip() for x in hook.split("/") if x.strip()]
        card = re.sub(r"^- 썸네일 후보:.*\n", "", card, flags=re.M)
        yt_line = re.search(r"^- 유튜브 썸네일:\s*(.+)$", blog_path.read_text(encoding="utf-8"), re.M)   # 사용자가 고친 유튜브 칸
        yt_parts = [x.strip() for x in yt_line.group(1).split("/")] if yt_line else []
        topic_tag = top[1] if len(top) > 1 else top[0]
        thumb = " / ".join([topic_tag] + (yt_parts[1:3] if len(yt_parts) >= 2 else hook[:2]))
        card = re.sub(r"^- 썸네일:.*$", "- 썸네일: " + thumb, card, count=1, flags=re.M)
        card = re.sub(r"^- 블로그 썸네일:.*$", "- 블로그 썸네일: " + chosen.group(1).strip(), card, count=1, flags=re.M)
    # 사진은 OpenAI가 원고를 보고 고르고, 자동화 실행 전에 최종 원고.md 에 '실제 사진'·'유튜브 썸네일 사진' 줄을 적는다.
    # 초안에는 이 두 줄을 쓰지 않는다
    card = re.sub(r"^- (실제 사진|유튜브 썸네일 사진):.*\n", "", card, flags=re.M)
    folder = save(date, blog_path, title, yt, card, r, log)
    say(f"③ 저장했어요: content/카드뉴스/{folder.name}/원고.md")
    say(f"[폴더] {folder.name}")
    return folder


# ───────────────── 유튜브 대본 → 카드뉴스 글·릴스만 다시 쓰기 ─────────────────
# 대본으로 카드뉴스 글만 다시 쓰기.
# 대본은 사용자가 고친 그대로 두고, 그 대본에서 카드·인스타 캡션·릴스만 새로 쓴다 (대본까지 다시 쓰면 5~15분 걸림).
CARD_FORMAT = f"## 카드 ({CARDS}장)" + FORMAT.split(f"## 카드 ({CARDS}장)", 1)[1].split(MARK_END, 1)[0]


# 확정 영상 대본으로 카드뉴스와 릴스를 작성할 요청문을 만든다.
def build_cards_prompt(script: str, title: str) -> str:
    return f"""당신은 카드뉴스·릴스 작가입니다. 아래 유튜브 대본은 사용자가 직접 고쳐 확정한 최종본입니다.
이 대본으로 인스타 카드뉴스 원고({CARDS}장)·인스타 캡션·릴스 대본({CARDS}줄)을 새로 쓰세요.
- 카드는 대본 {CHAPTERS}챕터 중 핵심 {CARDS}개를 챕터 순서대로 고르고, 카드마다 '- 그림: 챕터 N'(줄인 챕터 번호)을 씁니다. 카드 제목 = 릴스 N번째 줄.
- 대본에 있는 말과 낱말을 그대로 살려 줄입니다. 대본에 없는 내용·사실·예시를 더하지 않습니다.
- 릴스 한 줄은 그 챕터의 핵심을 15~22자로 줄인 한 문장입니다. 앞뒤 카드를 이어 읽으면 대본의 결론이 그대로 전달돼야 합니다.
- 카드에는 '그림 장면' 줄을 쓰지 않습니다. 배경·인물·표정·행동·소품·구도는 쓰지 않습니다(그림은 유튜브 대본으로 OpenAI가 정함).
- 카드·릴스에는 [근거: …]·[근거 필요] 같은 표시를 쓰지 않습니다(화면에 그대로 나가는 글입니다).
- 대본의 높임·뜻을 바꾸지 않습니다: "전문가들이 추천해 주십니다"를 "추천해 주세요"(부탁하는 말)로 바꾸면 안 됩니다.
{FUNNEL_RULE}

{recent_works_block()}
[오늘 작업]
- 주제: {title}

{daily_marketing.COMMON_RULES}

[출력 형식 — 이 모양을 그대로. 다른 말 없이 '## 카드'부터 릴스 대본 끝까지만]
{CARD_FORMAT}

[참고 자료]
{VIDEO_DOCS_NOTE}

[사용자가 고친 유튜브 대본]
{script}"""


def rewrite_cards(folder: Path) -> Path:
    """카드뉴스 날짜 폴더의 원고.md 에서 '## 카드'~'## 만든 기록' 앞까지만 새로 쓴다. 썸네일 등 머리 줄은 그대로 둔다."""
    src = folder / "원고.md"
    text = src.read_text(encoding="utf-8")
    m = re.search(r"^- 유튜브 대본:\s*(\S+)", text, re.M)
    yt = ROOT / m.group(1) if m else None
    if not yt or not yt.is_file():
        raise ValueError("원고.md 에 '- 유튜브 대본:' 줄이 없거나 대본 파일이 없어요.")
    yt_text = yt.read_text(encoding="utf-8")
    script = yt_text.split("## 전체 대본", 1)[-1].split("## 설명란", 1)[0].strip()
    title = text.splitlines()[0].replace("# 카드뉴스 원고 — ", "").strip()
    prompt = build_cards_prompt(script, title)
    say("① 고친 유튜브 대본으로 카드뉴스 글·릴스를 다시 쓰는 중… (1~3분)")
    out, issues = "", []
    for attempt in range(2):
        out = script_ask(prompt if attempt == 0 else build_revise_prompt(prompt, out, issues))
        out = out[out.find("## 카드"):] if "## 카드" in out else ""
        out = hold_pictures(out)
        out = re.sub(r"[ \t]*\(?\[근거[^\]\n]*\]\)?", "", out)   # 공통 규칙의 근거 표시가 카드 글에 섞여 나오는 일이 있어 지운다
        out = re.sub(r"^- 실제 사진:.*\n", "", out, flags=re.M)   # 사진은 OpenAI가 정한다 (2026-11-02 역할 분담)
        reels = re.findall(r"^\d+:\s*\S", out.split("## 릴스 대본", 1)[-1], re.M) if "## 릴스 대본" in out else []
        nums = sorted(int(x) for x in re.findall(r"^###\s*(\d+)\.", out.split("## 릴스 대본", 1)[0], re.M))
        issues = [] if out and len(reels) == CARDS and nums == list(range(1, CARDS + 1)) else [
            {"quote": "형식", "fix": f"'## 카드 ({CARDS}장)'부터 쓰고, 릴스 대본은 1:~{CARDS}: 한 줄씩 {CARDS}줄"}]
        issues += [{"quote": w, "fix": f"금칙어 '{w}'를 다른 말로"} for w in daily_marketing.banned_found(out)]
        if not issues:
            break
        say("   형식·금칙어를 고쳐 다시 쓰는 중…")
    if not out:
        raise RuntimeError("카드 원고를 정해진 모양으로 받지 못했어요. 다시 눌러 주세요.")
    out = sync_reels(out)
    config.keep_draft(src)   # 처음 초안을 남겨 사용자가 고친 것과 비교한다
    head = text.split("## 카드", 1)[0]
    # 카드 글이 바뀌었으니 사용자가 다시 읽고 그림도 다시 보게 '사용자 확인'·'그림 확인' 줄을 지운다
    head = re.sub(r"^- (?:사용자|그림) 확인:.*\n", "", head, flags=re.M)
    tail = text.split("## 만든 기록", 1)[1].rstrip("\n") if "## 만든 기록" in text else ""
    note = f"- {datetime.date.today().isoformat()} 사용자가 고친 유튜브 대본으로 카드 글·릴스 다시 씀" + (
        " (남은 확인: " + " / ".join(i["fix"] for i in issues) + ")" if issues else "")
    src.write_text(f"{head}{with_captions(out).strip()}\n\n## 만든 기록{tail}\n{note}\n", encoding="utf-8")
    say(f"② 저장했어요: content/카드뉴스/{folder.name}/원고.md")
    say(f"[폴더] {folder.name}")
    return folder



def with_captions(text: str) -> str:
    """'## 인스타 캡션'(카드뉴스)과 '## 릴스 캡션' 두 칸에 연락처 줄(config.YT_CONTACT, 비어 있으면 안 붙음)을 붙인다."""
    return config.yt_with_contact(config.yt_with_contact(text, '인스타 캡션'), '릴스 캡션')


# ───────────────── 릴스 캡션만 쓰기 ─────────────────
# 릴스 소개글을 작성하기 위한 요청문을 만든다.
def build_reels_caption_prompt(title: str, cards: str, reels: str, insta: str) -> str:
    return f"""당신은 인스타 릴스 작가입니다. 아래 릴스 대본({CARDS}줄)과 카드뉴스 원고로 **릴스에 붙일 소개글(캡션) 하나만** 쓰세요.
- 카드뉴스 캡션(아래 [카드뉴스 캡션])과 같은 글이 되면 안 됩니다. 릴스 30초의 흐름(질문 → 이 글의 답 → 마무리 안내)을 따라가는 짧은 글입니다.
- 짜임: ① 질문형 첫 줄(릴스 1번 줄의 질문) ② 문제 설명 2~3줄 ③ ✔ 체크리스트 3~5개(이 글의 내용으로)
  ④ 왜 중요한지·글쓴이의 관점 1~2줄 ⑤ 방법(대본·카드에 있는 내용만) ⑥ 관련 주제 ✔
  ⑦ 마무리 안내 한 줄(릴스 마지막 줄의 말로) ⑧ 해시태그 — 찾을 만한 키워드로 20개 안팎. 위치·연락처는 쓰지 않습니다.
- 대본·카드에 없는 사실·사례·숫자를 더하지 않습니다.
{FUNNEL_RULE}
{daily_marketing.COMMON_RULES}

[출력 형식 — 다른 말 없이 이 모양만]
## 릴스 캡션
(캡션 본문)
(해시태그 한 줄)
{MARK_END}

[블로그 제목]
{title}

[릴스 대본]
{reels}

[카드뉴스 원고]
{cards}

[카드뉴스 캡션 — 이것과 다른 글로]
{insta}"""


def rewrite_reels_caption(folder: Path) -> Path:
    """원고.md 의 '## 릴스 캡션' 칸만 새로 쓴다 (없으면 '## 릴스 대본' 앞에 넣는다). 카드·릴스 대본·인스타 캡션은 그대로."""
    src = folder / "원고.md"
    text = src.read_text(encoding="utf-8")
    title = text.splitlines()[0].replace("# 카드뉴스 원고 — ", "").strip()
    section = lambda name: (re.search(rf"^## {name}[^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M) or [None, ""])[1]
    cards = text.split("## 카드", 1)[-1].split("## 인스타 캡션", 1)[0].strip()
    reels = "\n".join(l for l in section("릴스 대본").splitlines() if re.match(r"^\d+:", l))
    if not reels:
        raise ValueError("원고.md 에 릴스 대본이 없어요. 먼저 카드뉴스 원고를 쓰세요.")
    prompt = build_reels_caption_prompt(title, cards, reels, section("인스타 캡션").strip())
    say("① 릴스 대본으로 릴스 소개글(캡션)을 쓰는 중… (1분 안팎)")
    out, issues = "", []
    for attempt in range(2):
        out = script_ask(prompt if attempt == 0 else build_revise_prompt(prompt, out, issues))
        out = out.split("## 릴스 캡션", 1)[-1].split(MARK_END, 1)[0].strip() if "## 릴스 캡션" in out else ""
        out = re.sub(r"[ \t]*\(?\[근거[^\]\n]*\]\)?", "", out)   # 공통 규칙의 근거 표시가 캡션에 섞여 나오는 일이 있어 지운다 (카드 흐름과 같게)
        issues = [] if out else [{"quote": "형식", "fix": "'## 릴스 캡션'부터 쓰고 끝에 " + MARK_END}]
        issues += [{"quote": w, "fix": f"금칙어 '{w}'를 다른 말로"} for w in daily_marketing.banned_found(out)]
        if not issues:
            break
        say("   형식·금칙어를 고쳐 다시 쓰는 중…")
    if not out:
        raise RuntimeError("릴스 캡션을 정해진 모양으로 받지 못했어요. 다시 눌러 주세요.")
    block = "## 릴스 캡션\n" + config.yt_desc_with_contact(out) + "\n\n"
    if re.search(r"^## 릴스 캡션", text, re.M):
        text = re.sub(r"^## 릴스 캡션[^\n]*\n.*?(?=^## )", block, text, count=1, flags=re.S | re.M)
    else:
        text = text.replace("## 릴스 대본", block + "## 릴스 대본", 1)
    note = f"- {datetime.date.today().isoformat()} 릴스 소개글(캡션)을 따로 씀" + (
        " (남은 확인: " + " / ".join(i["fix"] for i in issues) + ")" if issues else "")
    text = text.rstrip("\n") + "\n" + note + "\n" if "## 만든 기록" in text else text + "\n## 만든 기록\n" + note + "\n"
    src.write_text(text, encoding="utf-8")
    say(f"② 저장했어요: content/카드뉴스/{folder.name}/원고.md")
    say(f"[폴더] {folder.name}")
    return folder


# ───────────────── 유튜브 대본만 다시 쓰기 ─────────────────
# 유튜브 대본과 카드뉴스 원고를 따로 다시 쓰기 — 카드 원고는 그대로 두고 대본만 블로그 글로 새로 쓴다.
# 저장된 원고를 읽어 유튜브 대본 다시 쓰기를 실행한다.
def rewrite_script(folder: Path) -> Path:
    text = (folder / "원고.md").read_text(encoding="utf-8")
    m_blog = re.search(r"^- 블로그 글:\s*(\S+)", text, re.M)
    m_yt = re.search(r"^- 유튜브 대본:\s*(\S+)", text, re.M)
    blog = ROOT / m_blog.group(1) if m_blog else None
    yt = ROOT / m_yt.group(1) if m_yt else None
    if not blog or not blog.is_file() or not yt or not yt.is_file():
        raise ValueError("원고.md 의 '- 블로그 글:'·'- 유튜브 대본:' 파일을 찾지 못했어요.")
    title, body = blog_parts(blog)
    prompt = build_prompt(body, title)
    say("① 블로그 글로 유튜브 대본만 다시 쓰는 중… (3~5분)")
    out, issues, parts = script_ask(prompt, "대본만 다시 쓰기"), [], None
    for attempt in range(2):
        parts = split_draft(out)
        issues = [] if parts else [{"quote": "표시", "fix": f"{MARK_YT} / {MARK_CARD} / {MARK_END} 표시로 두 덩어리를 나눠 쓰기"}]
        if parts:
            issues += [{"quote": w, "fix": f"금칙어 '{w}'를 다른 말로"} for w in daily_marketing.banned_found(parts[0])]
            issues += pic_issues(parts[0])
            issues += len_issue(parts[0], body)
        if not issues or attempt == 1:
            break
        say("   금칙어·그림 수·대본 길이를 고쳐 다시 쓰는 중…")
        out = script_ask(build_revise_prompt(prompt, out, issues), "대본만 다시 쓰기")
    if not parts or "## 제목" not in parts[0]:
        raise RuntimeError("대본을 정해진 모양으로 받지 못했어요. 다시 눌러 주세요.")
    config.keep_draft(yt)   # 처음 초안을 남겨 사용자가 고친 것과 비교한다
    old = yt.read_text(encoding="utf-8")
    head = old.split("## 제목", 1)[0]
    tail = old.split("## 만든 기록", 1)[1].rstrip("\n") if "## 만든 기록" in old else ""
    note = f"- {datetime.date.today().isoformat()} 유튜브 대본만 다시 씀" + (
        " (남은 확인: " + " / ".join(i["fix"] for i in issues) + ")" if issues else "")
    yt.write_text(f"{head}{config.yt_with_contact(hold_pictures(parts[0])).strip()}\n\n## 만든 기록{tail}\n{note}\n", encoding="utf-8")
    # 대본이 바뀌었으니 사용자가 다시 읽고 확인하게 '사용자 확인' 줄을 지운다
    (folder / "원고.md").write_text(re.sub(r"^- (?:사용자|그림) 확인:.*\n", "", text, flags=re.M), encoding="utf-8")   # 그림 확인도
    say(f"② 저장했어요: {yt.relative_to(ROOT).as_posix()}")
    say(f"[폴더] {folder.name}")
    return folder


# 명령행 옵션을 읽고 이 파일의 주요 작업을 실행한다.
def main():
    ap = argparse.ArgumentParser(description="블로그 글 → 유튜브 대본 + 카드뉴스 원고 + 릴스 대본 (요약)")
    ap.add_argument("blog", nargs="?", help="content/ 안의 블로그 글 파일")
    ap.add_argument("--cards", metavar="날짜폴더", help="이 카드뉴스 폴더의 카드 글·릴스만 고친 유튜브 대본으로 다시 쓰기")
    ap.add_argument("--script", metavar="날짜폴더", help="이 카드뉴스 폴더의 유튜브 대본만 블로그 글로 다시 쓰기 (카드는 그대로)")
    ap.add_argument("--reels-caption", metavar="날짜폴더", help="이 카드뉴스 폴더의 릴스 소개글(캡션)만 릴스 대본으로 새로 쓰기")
    ap.add_argument("--date", help="YYYY-MM-DD (기본: 오늘)")
    ap.add_argument("--text", action="store_true", help="blog 가 저장 안 된 글(본문만 든 임시 파일)일 때 — 바탕 글 표시를 붙이지 않음")
    ap.add_argument("--topic", default="", help="--text 일 때 주제")
    args = ap.parse_args()
    if not openai_api.available():
        say(openai_api.NOT_FOUND)
        sys.exit(1)
    try:
        if args.cards or args.script or args.reels_caption:
            name = args.cards or args.script or args.reels_caption
            folder = ROOT / config.CARD_DIR / name
            if not (folder / "원고.md").is_file():
                raise ValueError(f"content/카드뉴스/{name}/원고.md 가 없어요.")
            import media_build   # 카드뉴스·영상을 만드는 중이면 다시 쓰지 않는다 — 같은 잠금
            if not media_build.take_lock(folder.resolve()):
                raise ValueError("지금 이 폴더로 카드뉴스·영상을 만드는 중이에요. 끝난 뒤에 다시 눌러 주세요.")
            (rewrite_cards if args.cards else rewrite_script if args.script else rewrite_reels_caption)(folder)
        elif not args.blog:
            ap.error("블로그 글 파일이나 --cards 날짜폴더를 주세요.")
        elif args.text:
            run(blog_text=Path(args.blog).read_text(encoding="utf-8"), topic=args.topic, date=args.date or "")
        else:
            run(Path(args.blog).resolve(), date=args.date or "")
    except (OSError, ValueError, RuntimeError) as e:
        say(f"[오류] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
