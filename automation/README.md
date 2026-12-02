# automation — 키워드로 블로그·영상 만들기의 자동화 부분

웹 화면(`web/server.py`)과 콘솔이 같이 쓰는 프로그램입니다. 자동 게시는 인스타그램(사용자가 버튼을 누를 때)만 하고, 블로그·유튜브는 사용자가 직접 올립니다.

## 파일

| 파일 | 하는 일 |
|---|---|
| `config.py` | 설정값 (OpenAI 모델, 분량, 금칙어 등) — 숫자는 여기 한 곳에만 |
| `openai_api.py` | OpenAI API 호출 한 곳 — 글(ask·stream), 그림 보기(look), 그림 그리기(draw), 목소리(speak) |
| `daily_marketing.py` | 블로그 글 작가 공통 부품 (기준 문서 읽기, 글 쓰는 AI 부르기, 금칙어 찾기) |
| `video_script.py` | 블로그 글 → 유튜브 대본·릴스·카드뉴스 원고 |
| `openai_images.py` · `blog_thumb.py` | 대본 장면 그림·썸네일 그리기 (OpenAI 그림 API) |
| `media_build.py` · `card_video.py` | 카드뉴스·유튜브 영상·릴스 조립, 목소리(OpenAI TTS) |
| `instagram_post.py` | 인스타그램 공식 API로 카드뉴스·릴스 올리기 |
| `naver_api.py` | 글쓰기 참고용 최근 뉴스 (키가 없으면 건너뜀) |
| `recent_posts.py` | 최근에 쓴 글 묶음 (새 글이 앞 글과 겹치지 않게 작가에게 보여 줌) |
| `check.py` | 고친 뒤 점검 |

## 글쓰기 기준
`docs/블로그_SEO_기준.md` 하나만 읽습니다(사용자가 넣음). 없으면 일반 SEO 원칙으로 씁니다.

## 실행

```bash
python3 automation/check.py                              # 고친 뒤 점검
```

- 호출마다 쓴 토큰은 `logs/토큰기록.jsonl`에 쌓이고 `python3 automation/openai_api.py`로 합계를 봅니다.

## 직접 넣는 개인 파일 (`자료/`, git에 올리지 않음)

| 파일 | 쓰는 곳 |
|---|---|
| `자료/openai_설정.txt` | OpenAI API — `OPENAI_API_KEY=` (환경 변수 OPENAI_API_KEY 가 있으면 그걸 씀) |
| `자료/인스타_설정.txt` | 인스타 올리기 — `인스타_토큰=` / `인스타_계정번호=` / `imgbb_열쇠=` |
| `자료/naver_api_keys.txt` | 뉴스 검색 — `CLIENT_ID=` / `CLIENT_SECRET=` |
| `자료/이미지/` | 카드뉴스·썸네일에 쓸 실제 사진 (선택) |
