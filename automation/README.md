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

## 실행 방법

모든 명령은 프로젝트 최상위 폴더에서 실행합니다. 예시의 파일명과 날짜 폴더는 실제 작업 대상에 맞게 바꿉니다.

```bash
# 프로그램 점검
python3 automation/check.py

# OpenAI 사용량 확인
python3 automation/openai_api.py

# API 연결 확인 (실제 AI 요청 1회)
python3 automation/openai_api.py test

# 블로그 글에서 영상·카드뉴스 원고 만들기
python3 automation/video_script.py "content/블로그글.md"

# 승인된 원고로 그림 만들기
python3 automation/media_build.py "content/카드뉴스/날짜폴더" --step images

# 그림 확인 후 카드뉴스·영상·릴스 제작
python3 automation/media_build.py "content/카드뉴스/날짜폴더"

# 썸네일 만들기
python3 automation/blog_thumb.py "content/카드뉴스/날짜폴더"

# 인스타 카드뉴스 게시 계획 확인
python3 automation/instagram_post.py "content/카드뉴스/날짜폴더" --cards --dry-run
```

원고와 그림 확인은 웹 화면에서 진행합니다. 그림·대본·음성 생성에는 API 비용이 발생할 수 있습니다. 인스타그램에 실제 게시하려면 결과를 확인하고 웹 화면의 게시 버튼을 사용합니다.

명령행 옵션이 있는 파일은 `--help`로 사용법을 볼 수 있습니다.

```bash
python3 automation/video_script.py --help
python3 automation/media_build.py --help
python3 automation/openai_images.py --help
python3 automation/card_video.py --help
python3 automation/blog_thumb.py --help
python3 automation/instagram_post.py --help
```

`config.py`, `daily_marketing.py`, `naver_api.py`, `recent_posts.py`는 다른 프로그램에서 불러 쓰는 공통 파일입니다. 웹 화면과 카드뉴스 HTML 틀은 서버와 제작 프로그램에서 사용합니다.

## 직접 넣는 개인 파일 (`자료/`, git에 올리지 않음)

| 파일 | 쓰는 곳 |
|---|---|
| `자료/openai_설정.txt` | OpenAI API — `OPENAI_API_KEY=` (환경 변수 OPENAI_API_KEY 가 있으면 그걸 씀) |
| `자료/인스타_설정.txt` | 인스타 올리기 — `인스타_토큰=` / `인스타_계정번호=` / `imgbb_열쇠=` |
| `자료/naver_api_keys.txt` | 뉴스 검색 — `CLIENT_ID=` / `CLIENT_SECRET=` |
| `자료/이미지/` | 카드뉴스·썸네일에 쓸 실제 사진 (선택) |
