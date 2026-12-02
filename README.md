# 키워드로 블로그·영상 만들기

키워드 하나로 블로그 글을 쓰고, 그 글로 유튜브 대본·릴스 원고를 만든 뒤, 대본에 맞춘 그림·목소리로 카드뉴스와 영상을 조립하고 인스타그램에 올리는 프로그램입니다.

```
키워드 → 블로그 제목·본문 → 유튜브 대본·릴스 원고
→ 장면 그림 → 목소리 → 카드뉴스·유튜브 영상·릴스 → 인스타그램 올리기
(글·대화·그림·목소리 모든 AI 일은 OpenAI API 하나로 합니다)
```

## 실행

```bash
cd web && python3 server.py --port 8081      # 브라우저에서 http://localhost:8081
python3 automation/check.py                  # 고친 뒤 점검
```

- AI는 OpenAI API만 씁니다 (`automation/openai_api.py`): 글·대화는 GPT, 그림은 GPT Image, 목소리는 OpenAI TTS(글을 소리로 읽기).
- API 열쇠: 환경 변수 `OPENAI_API_KEY`, 또는 `자료/openai_설정.txt` 에 `OPENAI_API_KEY=열쇠` 한 줄 (git에 올리지 않음).
- 필요한 꾸러미: `pip install openai pillow imageio-ffmpeg`
- 열쇠가 되는지 확인: `python3 automation/openai_api.py test`
- 설정값은 `automation/config.py` 한 곳에 있습니다. 자세한 파일 설명은 `automation/README.md`.

## 폴더

| 위치 | 하는 일 |
|---|---|
| `web/` | 웹 화면 (이 컴퓨터에서만 열림) |
| `automation/` | 글쓰기·대본·그림·목소리·영상·인스타 프로그램 |
| `channels/인스타그램/` | 카드뉴스 틀(HTML)과 그림 모음 |
| `docs/블로그_SEO_기준.md` | 하나뿐인 글쓰기 기준 (사용자가 넣음. 없으면 일반 SEO 원칙) |
| `content/` | 만든 글·카드뉴스·영상 |
| `자료/` | 개인 자료 (OpenAI 열쇠, 인스타 열쇠, 사진) — git에 올리지 않음 |
