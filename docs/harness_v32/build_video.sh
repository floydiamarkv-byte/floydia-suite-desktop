#!/usr/bin/env bash
# Construye el vídeo v32: HTML -> PNG -> TTS -> segmentos -> MP4.
set -euo pipefail
cd "$(dirname "$0")"
S=slides
N=6
mkdir -p "$S"
python3 gen_slides.py

for i in $(seq 1 "$N"); do
  echo "[png] $i"
  chromium --headless=new --disable-gpu --no-sandbox --hide-scrollbars \
    --window-size=1920,1080 --virtual-time-budget=4000 \
    --screenshot="$S/s$i.png" "file://$PWD/$S/s$i.html" >/dev/null 2>&1
  echo "[tts] $i"
  espeak-ng -v es -s 148 -p 45 -a 175 -w "$S/a$i.wav" -f "$S/n$i.txt" >/dev/null 2>&1
  echo "[seg] $i"
  ffmpeg -y -loop 1 -framerate 30 -i "$S/s$i.png" -i "$S/a$i.wav" \
    -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -tune stillimage \
    -c:a aac -b:a 128k -shortest "$S/seg$i.mp4" >/dev/null 2>&1
done

: > "$S/list.txt"
for i in $(seq 1 "$N"); do echo "file 'seg$i.mp4'" >> "$S/list.txt"; done
ffmpeg -y -f concat -safe 0 -i "$S/list.txt" -c copy harness_floydia_v32.mp4 >/dev/null 2>&1
echo "OK -> $(pwd)/harness_floydia_v32.mp4"
