# -*- coding: utf-8 -*-
# 파일 역할: 카드 이미지와 음성, 자막을 시간 순서대로 합쳐 영상 파일을 만든다.
"""카드뉴스 그림(1.png, 2.png …)과 읽을 원고로 세로 쇼츠 영상(mp4)과 자막(SRT)을 만든다.

자료/기타/05 쇼츠 실습(대본 → 음성 → 슬라이드 영상 → 자막)을 이 컴퓨터용으로 옮겼다.
음성은 OpenAI 목소리 API(automation/openai_api.py), 영상은 imageio-ffmpeg 안의 ffmpeg 를 쓴다.

사용법 (프로젝트 폴더에서):
    python automation/card_video.py content/카드뉴스/2026-10-28_2
    python automation/card_video.py content/카드뉴스/2026-10-28 --wide --script 유튜브.json --out 유튜브   (유튜브 가로 영상)

폴더 안에 1.png … 와 원고.json 이 있어야 한다. 결과는 같은 폴더의 영상.mp4, 자막.srt.
원고.json 모양:
    {"rate": "+10%",   (빠르기. 목소리는 config.OPENAI_TTS_VOICE)
     "cards": [["1번 카드에서 읽을 문장", "..."], ["2번 카드 문장"], ...]}
문장은 그냥 글자이거나, 읽는 말과 자막이 다를 때 {"say": "공이 일이삼사", "show": "02-1234-5678"}.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import openai_api  # noqa: E402

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
WIDTH, HEIGHT = 1080, 1920
CARD_TOP = 110              # 카드를 화면 위쪽에 두고 아래 남는 자리에 자막을 넣는다
LOGO_W, LOGO_BOTTOM = 470, 30   # 릴스 로고 너비·아래 여백
LOGO_SUB_V = 305                # 자막은 그림 아래 끝(1440)과 로고·전화번호 줄 위 끝(1700) 사이 가운데
LOGO_CARD_TOP = 200             # 카드 그림 아래 끝(카드 안 1080)이 화면 아래 1/3 지점(1280)에 오게
SENTENCE_PAUSE = 0.25       # 문장 사이 쉼(초)
CARD_PAUSE = 0.5            # 카드가 바뀌기 전 쉼(초)
FONT_DIR = "/usr/share/fonts/opentype/noto"
FONT_NAME = "Noto Sans CJK KR"


# FFmpeg 출력에서 파일의 재생 시간을 읽어 초 단위로 반환한다.
def duration(path: Path) -> float:
    # ffprobe 가 없어서 ffmpeg 가 알려 주는 Duration 줄을 읽는다
    out = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, encoding="utf-8").stderr
    h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out).groups()
    return int(h) * 3600 + int(m) * 60 + float(s)


# 초 단위 시간을 SRT 자막 시간 형식으로 변환한다.
def srt_time(t: float) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def speak(text: str, voice: str, speed: float, path: Path):
    """한 문장을 OpenAI 목소리로 읽어 mp3 로 저장한다."""
    openai_api.speak(text, path, voice=voice, speed=speed)


def rate_to_speed(rate: str) -> float:
    """원고.json 의 빠르기 '+10%' → 1.1 배."""
    m = re.match(r"^\s*([+-]?\d+)\s*%\s*$", str(rate or ""))
    return max(0.25, min(4.0, 1 + int(m.group(1)) / 100)) if m else 1.0


ROOT = Path(__file__).resolve().parent.parent


# 명령행 옵션을 읽고 이 파일의 주요 작업을 실행한다.
def main():
    ap = argparse.ArgumentParser(description="카드뉴스 → 음성 쇼츠 영상")
    ap.add_argument("folder", help="1.png… 와 원고.json 이 있는 폴더")
    ap.add_argument("--voice", help="config.OPENAI_TTS_VOICE 대신 쓸 OpenAI 목소리 이름 (목소리 비교용)")
    ap.add_argument("--out", default="영상", help="결과 파일 이름 (기본: 영상 → 영상.mp4, 영상.srt 는 자막.srt)")
    ap.add_argument("--script", default="원고.json", help="읽을 원고 파일 (유튜브는 유튜브.json)")
    # 릴스: 자막 아래 가운데에 로고
    ap.add_argument("--logo", help="세로 영상 자막 아래에 넣을 로고 그림 (PNG)")
    ap.add_argument("--logo-w", type=int, default=0, help="로고 너비(px). 0이면 기본값")
    # 전화번호는 마지막 장면에만: 마지막 장면에서만 이 그림으로 바꾼다
    ap.add_argument("--logo-end", help="마지막 장면에서만 쓸 로고 그림 (로고 + 전화번호)")
    ap.add_argument("--wide", action="store_true", help="유튜브용 가로 영상(1920x1080): 왼쪽 카드, 오른쪽 큰 자막")
    args = ap.parse_args()
    folder = Path(args.folder).resolve()

    script = json.loads((folder / args.script).read_text(encoding="utf-8"))
    width, height = (1920, 1080) if args.wide else (WIDTH, HEIGHT)
    voice = args.voice or config.OPENAI_TTS_VOICE
    speed = rate_to_speed(script.get("rate", "+0%"))
    cards = script["cards"]
    images = [folder / f"{i}.png" for i in range(1, len(cards) + 1)]
    # 유튜브 가로 그림(images/유튜브_N.png)이 다 있으면 화면 가득 그 그림을 쓴다
    full = ([folder / x for x in script["images"]] if script.get("images")    # 대본의 (그림:) 줄마다 한 장
            else [folder / "images" / f"유튜브_{i}.png" for i in range(1, len(cards) + 1)])
    full_screen = args.wide and all(p.exists() for p in full)
    if full_screen:
        images = full
    elif script.get("images") and not args.wide:   # 릴스: 대본에 적힌 카드 번호의 그림
        images = [folder / x for x in script["images"]]
    missing = [p.name for p in images if not p.exists()]
    if missing:
        print(f"[오류] 카드 그림이 없어요: {', '.join(missing)}")
        sys.exit(1)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        audio, slots, subs, card_lengths = [], [], [], []
        t = 0.0
        hold = float(script.get("hold") or 0)   # 카드 최소 시간 — 카드 글을 다 읽을 때까지
        for c, sentences in enumerate(cards, 1):
            start = t
            for s, sentence in enumerate(sentences, 1):
                say = sentence["say"] if isinstance(sentence, dict) else sentence
                show = sentence["show"] if isinstance(sentence, dict) else sentence
                mp3 = tmp / f"{c}_{s}.mp3"
                print(f"  음성 만드는 중 {c}-{s}: {show}")
                speak(say, voice, speed, mp3)
                length = duration(mp3)
                slot = length + (CARD_PAUSE if s == len(sentences) else SENTENCE_PAUSE)
                audio.append(mp3)
                slots.append(slot)
                subs.append((t, t + length, show))
                t += slot
            if hold and t - start < hold and slots:   # 대본을 다 읽어도 남은 시간만큼 카드에 머문다(소리는 쉼, 자막은 그대로)
                extra = hold - (t - start)
                slots[-1] += extra
                a0, b0, s0 = subs[-1]
                subs[-1] = (a0, b0 + extra - 0.1, s0)
                t += extra
            card_lengths.append(t - start)

        # 영어 이름 영상은 자막도 영어 이름으로
        srt = folder / ("자막.srt" if args.out == "영상" else f"{args.out}.srt" if args.out.isascii() else f"{args.out}_자막.srt")
        srt.write_text("\n".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n"
                                 for i, (a, b, text) in enumerate(subs, 1)), encoding="utf-8")

        # 카드 바깥 여백은 카드 왼쪽 위 색으로 채운다
        r, g, b = Image.open(images[0]).convert("RGB").getpixel((5, 5))
        bg = f"0x{r:02x}{g:02x}{b:02x}"

        cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error"]
        for img, length in zip(images, card_lengths):
            cmd += ["-loop", "1", "-t", f"{length:.3f}", "-i", str(img)]
        for mp3 in audio:
            cmd += ["-i", str(mp3)]
        logo = Path(args.logo) if args.logo and not args.wide and not full_screen else None
        if logo and logo.is_file():
            cmd += ["-loop", "1", "-i", str(logo)]
        else:
            logo = None
        logo_end = Path(args.logo_end) if logo and args.logo_end and Path(args.logo_end).is_file() else None
        if logo_end:
            cmd += ["-loop", "1", "-i", str(logo_end)]
        n, graph = len(images), []
        for i in range(n):
            if full_screen:   # 가로 그림을 화면 가득
                graph.append(f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
                             f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:{bg},setsar=1,fps=30[v{i}]")
            elif args.wide:   # 카드를 화면 높이에 맞춰 왼쪽에 둔다
                graph.append(f"[{i}:v]scale=-2:{height},pad={width}:{height}:96:0:{bg},setsar=1,fps=30[v{i}]")
            else:
                graph.append(f"[{i}:v]scale={WIDTH}:-2,pad={WIDTH}:{HEIGHT}:0:{0 if Image.open(images[i]).size[1] >= HEIGHT else (LOGO_CARD_TOP if logo else CARD_TOP)}:{bg},setsar=1,fps=30[v{i}]")
        for j, slot in enumerate(slots):
            graph.append(f"[{n + j}:a]apad=whole_dur={slot:.3f}[a{j}]")
        graph.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vc]")
        graph.append("".join(f"[a{j}]" for j in range(len(slots))) + f"concat=n={len(slots)}:v=0:a=1[ac]")
        # 화면에 넣는 자막은 ASS 로 만든다: SRT 는 글자 크기 기준이 작은 화면이라 1080x1920 에서 너무 커진다.
        # 한글 경로가 ffmpeg 필터에서 헷갈리지 않게 임시 폴더에 둔다.
        ass = [
            "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "WrapStyle: 0", "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, "
            "Outline, Shadow, Alignment, MarginL, MarginR, MarginV",
            # 가로 영상은 카드 오른쪽 빈자리 가운데에 남색 큰 글씨, 세로 영상은 카드 아래에 흰 글씨
            # 가로 그림은 아래쪽 비워 둔 크림색 자리에 남색 글씨
            # 유튜브 자막 58 → 88. 32자 한 줄이 크림색 칸(약 185px)에 들어감
            (f"Style: Default,{FONT_NAME},88,&H00522A23,&H00F0F6F8,&H00000000,1,1,4,0,2,100,100,48" if full_screen else
             f"Style: Default,{FONT_NAME},62,&H00522A23,&H00FFFFFF,&H00000000,1,1,0,0,4,1060,90,0" if args.wide else
             f"Style: Default,{FONT_NAME},60,&H00FFFFFF,&H00202A4A,&H00000000,1,1,5,0,2,70,70,{LOGO_SUB_V if logo else 190}"), "",
            "[Events]", "Format: Layer, Start, End, Style, Text",
        ]
        pos = ""
        if logo and not args.wide:   # 릴스 자막은 카드 아래 끝과 로고 줄 위 끝 사이 남색 칸의 한가운데
            card_h = round(WIDTH * Image.open(images[0]).size[1] / Image.open(images[0]).size[0])
            logo_h = round((args.logo_w or LOGO_W) * Image.open(logo).size[1] / Image.open(logo).size[0])
            top, bottom = LOGO_CARD_TOP + card_h, HEIGHT - LOGO_BOTTOM - logo_h
            pos = f"{{\\an5\\pos({WIDTH // 2},{(top + bottom) // 2})}}"
        for a, b, text in subs:
            ass.append(f"Dialogue: 0,{srt_time(a)[1:-1].replace(',', '.')},{srt_time(b)[1:-1].replace(',', '.')}"
                       f",Default,{pos}{text}")
        (tmp / "sub.ass").write_text("\n".join(ass) + "\n", encoding="utf-8")
        if logo:   # 자막 아래 가운데 로고 (자막은 조금 위로 올림)
            k = n + len(slots)
            graph.append(f"[vc]ass=sub.ass:fontsdir={FONT_DIR}[vs]")
            graph.append(f"[{k}:v]scale={args.logo_w or LOGO_W}:-1,format=rgba[lg]")
            if logo_end:   # 마지막 장면이 시작되는 때부터 로고 + 전화번호 그림으로
                last = sum(card_lengths[:-1])
                graph.append(f"[{k + 1}:v]scale={args.logo_w or LOGO_W}:-1,format=rgba[lg2]")
                graph.append(f"[vs][lg]overlay=(W-w)/2:H-h-{LOGO_BOTTOM}:shortest=1:enable='lt(t,{last:.3f})'[vl]")
                graph.append(f"[vl][lg2]overlay=(W-w)/2:H-h-{LOGO_BOTTOM}:shortest=1:enable='gte(t,{last:.3f})'[vout]")
            else:
                graph.append(f"[vs][lg]overlay=(W-w)/2:H-h-{LOGO_BOTTOM}:shortest=1[vout]")
        else:
            graph.append(f"[vc]ass=sub.ass:fontsdir={FONT_DIR}[vout]")
        out = folder / f"{args.out}.mp4"
        cmd += ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[ac]",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                "-movflags", "+faststart", str(tmp / "out.mp4")]
        print("  영상 합치는 중…")
        subprocess.run(cmd, check=True, cwd=tmp)
        # 다 만든 뒤에만 옮긴다: 중간에 멈춰도 망가진 영상 파일이 남지 않게
        shutil.move(str(tmp / "out.mp4"), out)

    print(f"[완료] {out} ({t:.1f}초)\n       {srt}")


if __name__ == "__main__":
    main()
