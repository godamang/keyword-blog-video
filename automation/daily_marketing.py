# -*- coding: utf-8 -*-
# 파일 역할: 글쓰기 기준을 불러와 AI에 블로그 작성 요청을 보낸다.
"""
키워드로 블로그·영상 만들기 — 블로그 글 작가 공통 부품

- doc_bundle(): 작가가 읽는 하나뿐인 기준 문서(config.SEO_DOC). 없으면 일반 SEO 원칙.
- ask_writer(): 블로그 글을 쓰는 AI (OpenAI API)
- banned_found(): 글에 들어 있는 금칙어 (config.BANNED_WORDS)

글은 OpenAI API(automation/openai_api.py)가 씁니다.
"""

from pathlib import Path

import config
import openai_api

ROOT = Path(__file__).resolve().parent.parent


# 작가가 읽는 기준 문서 — 하나뿐인 SEO 기준 (config.SEO_DOC). 없으면 일반 SEO 원칙을 따른다.
SEO_TITLE = "[블로그 SEO 기준 — 반드시 지킬 것]"
SEO_MISSING = ("[블로그 SEO 기준]\n기준 문서(" + config.SEO_DOC + ")가 아직 없다. "
               "네이버·구글 블로그 검색의 일반적인 검색 최적화(SEO) 원칙을 따른다: 검색 의도에 먼저 답하기, "
               "제목·첫 문단·소제목에 키워드를 자연스럽게, 읽기 쉬운 짧은 문단, 출처가 분명한 정보.")


def doc_bundle() -> str:
    """작가가 openai_api 의 system= 으로 받는 자료 한 덩어리."""
    path = ROOT / config.SEO_DOC
    text = path.read_text(encoding="utf-8").strip() if path.exists() else ""
    return (SEO_TITLE + "\n\n" + text) if text else SEO_MISSING


COMMON_RULES = """[반드시 지킬 규칙]
1. 사실(실적·수치·가격·이름·도구)은 사용자가 준 메모나 확인된 공식 자료에 있는 것만 쓴다. 없으면 지어내지 않고 '확인 필요'에 적는다.
   '[확인 필요]'로 표시된 항목은 사실로 쓰지 않는다.
2. 사용자가 메모로 준 이름(가게·채널·사람)이 있으면 그 이름을 쓴다. 글 끝에 연락처 블록(상호·주소·전화·메일)은 넣지 않는다.
   사용자가 넣은 키워드는 모두 제목에 넣는다.
3. 경력·연혁 숫자는 사용자가 준 것만 쓴다.
4. 과장·최상급·결과보장 금지("최고", "1등", "유일", "100%", "무조건", "반드시"). 결과를 보장하지 않는다.
5. 실적을 인용하면 연도와 출처를 함께 쓴다. 확인되지 않은 수치는 쓰지 않는다.
6. 다른 업체·사람 비방 금지. 남의 실명·사진은 쓰지 않는다(필요하면 [사진 동의 확인] 표기).
7. 특정 인물의 이야기·대화·후기·성공 사례를 지어내지 않는다. 실제 사례가 필요한 자리는
   본문에 빈칸([실제 사례 필요])을 넣지 말고 일반 서술로 쓰며, 필요한 사례는 '확인 필요'에만 적는다. 일반 원리 설명과 실제 사례를 구분한다.
8. 실제로 제공하지 않는 상품·서비스를 홍보하지 않는다.
9. 외부 강의·광고·링크를 넣지 않는다. 실재하지 않는 링크를 만들지 않는다.
10. 강점·실적을 말할 때는 근거(출처)를 [근거: …] 형식으로 붙인다. 근거가 없으면 [근거 필요]로 표시한다.
11. 새 강점을 지어내지 않는다.
12. 불안 조장 금지.
13. 네이버 상위노출 보장이나 확인되지 않은 검색 알고리즘 수치·체류시간 수치를 주장하지 않는다.
"""


def ask_writer(prompt: str, research: bool = False, where: str = "블로그 글") -> str:
    """블로그 글을 쓰는 AI (OpenAI) — 웹 작가와 자동 작가가 같이 쓴다."""
    return openai_api.ask(prompt, research=research, system=doc_bundle())


BODY_START, BODY_END = "<<<본문 시작>>>", "<<<본문 끝>>>"


# 금칙어 (무조건 뺀다). 목록은 config.BANNED_WORDS 한 곳에만 둔다.
def banned_found(draft: str) -> list:
    """글(제목·본문·해시태그 등 전체)에 들어 있는 금칙어."""
    return [w for w in config.BANNED_WORDS if w in draft]
