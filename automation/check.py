# -*- coding: utf-8 -*-
# 파일 역할: 외부 AI 호출 없이 소스 문법과 프로젝트 설정을 검사한다.
"""
고친 뒤 한 번 돌리는 점검 — 서로 어긋난 곳이 없는지 본다.

    python3 automation/check.py

보는 것: 파이썬 문법 / 웹 화면 스크립트 문법 / 화면의 중복 id / OpenAI·그림·영상 말고 다른 꾸러미 / 꼭 있어야 하는 프로그램 파일.
문제가 있으면 [문제] 줄을 보여 주고 끝 코드 1로 끝난다. AI는 부르지 않는다(비용 없음).
"""
import collections
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "automation"))
import config  # noqa: E402

problems = []


# 발견한 문제를 목록에 추가하고 화면에 표시한다.
def bad(msg):
    problems.append(msg)
    print("[문제]", msg)


# 프로젝트 기준 상대 경로의 텍스트를 읽는다.
def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


# 1. 파이썬 문법
for f in sorted(list((ROOT / "automation").glob("*.py")) + list((ROOT / "web").glob("*.py"))):
    try:
        py_compile.compile(str(f), doraise=True)
    except py_compile.PyCompileError as e:
        bad(f"파이썬 문법 오류: {f.relative_to(ROOT)} — {e.msg.strip().splitlines()[-1]}")

# 2. 웹 화면: 스크립트 문법, 중복 id
PAGE = "web/키워드달력.html"
if (ROOT / PAGE).is_file():
    page = read(PAGE)
    node = shutil.which("node")
    if node:
        for i, js in enumerate(re.findall(r"<script[^>]*>(.*?)</script>", page, re.S)):
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as t:
                t.write(js)
            r = subprocess.run([node, "--check", t.name], capture_output=True, text=True)
            Path(t.name).unlink(missing_ok=True)
            if r.returncode != 0:
                bad(f"웹 화면 스크립트 {i + 1}번 문법 오류: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ''}")
    else:
        print("[알림] node 가 없어 웹 화면 스크립트 문법은 건너뜀")
    dup = [k for k, v in collections.Counter(re.findall(r'\bid="([^"]+)"', page)).items() if v > 1]
    if dup:
        bad(f"웹 화면에 같은 id가 두 번: {', '.join(dup)}")

# 3. 설정값
if not config.BODY_LEN_MIN < config.BODY_LEN_MAX:
    bad("config.BODY_LEN_MIN 이 BODY_LEN_MAX 보다 작아야 해요.")

# 4. AI는 OpenAI API 하나만: 바깥 꾸러미는 OpenAI·그림(PIL)·영상(imageio_ffmpeg)만 쓴다
ALLOWED = {"openai", "PIL", "imageio_ffmpeg"}
OWN = {f.stem for d in ("automation", "web") for f in (ROOT / d).glob("*.py")}
IMPORT = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_]\w*)", re.M)
for f in sorted((ROOT / "automation").glob("*.py")) + sorted((ROOT / "web").glob("*.py")):
    for name in IMPORT.findall(f.read_text(encoding="utf-8")):
        if name not in ALLOWED and name not in OWN and name not in sys.stdlib_module_names:
            bad(f"{f.relative_to(ROOT)} 에 OpenAI·그림·영상 말고 다른 꾸러미가 있어요: {name}")

# 5. 꼭 있어야 하는 프로그램 파일
MUST = ["web/server.py", PAGE, "automation/daily_marketing.py", "automation/video_script.py", "automation/media_build.py",
        "automation/openai_images.py", "automation/openai_api.py", "automation/instagram_post.py", config.INFO_CARD_TEMPLATE]
for rel in dict.fromkeys(MUST):
    if not (ROOT / rel).is_file():
        bad(f"파일이 없어요: {rel}")

# 6. 알림 (문제는 아님): 사용자가 넣을 파일
if not (ROOT / config.SEO_DOC).is_file():
    print(f"[알림] {config.SEO_DOC} 이 없어요 — 일반 SEO 원칙으로 써요")

print(f"\n점검 끝: 문제 {len(problems)}개" if problems else "\n점검 끝: 문제 없음")
sys.exit(1 if problems else 0)
