#!/bin/bash
# 코덱스(OpenAI)에게 웹 서버를 켜 달라고 한다. 켜는 순서는 AGENTS.md 의 '서버 켜기'에 있다.
# 쓰는 법:  ./서버켜기.sh          (8081)
#           ./서버켜기.sh 8082     (다른 포트)
# 첫 번째 실행 인자가 없으면 기본 포트 8081을 사용한다.
PORT="${1:-8081}"
# 스크립트가 있는 프로젝트 폴더로 이동한다.
cd "$(dirname "$0")" || exit 1
# 코덱스에 서버 실행 절차를 맡긴다.
codex exec --skip-git-repo-check -s danger-full-access \
  "AGENTS.md 의 '서버 켜기' 순서대로 포트 ${PORT} 에 웹 서버를 켜 주세요. 다른 일은 하지 마세요."
