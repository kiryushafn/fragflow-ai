from __future__ import annotations

"""Генерирует синтетические тестовые клипы и музыку для воспроизводимых тестов.

Не требует игровых записей. Создаёт:
- несколько коротких MP4-клипов с движением/цветовыми вспышками и звуковыми пиками
- WAV-трек с простым ритмом (метроном + бас-импульсы) с известным BPM
"""

import math
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fragflow.engine.media.ffmpeg import run_ffmpeg
ASSETS = ROOT / "assets" / "test_media"
CLIPS_DIR = ASSETS / "clips"
MUSIC_DIR = ASSETS / "music"


def ensure_dirs() -> None:
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)


def make_clip(name: str, color: str, label: str, duration: int = 6, fps: int = 30, size: str = "1280x720") -> Path:
    out = CLIPS_DIR / name
    # Видео: движущийся объект + периодическая вспышка (имитация "события").
    # Без drawtext, чтобы не зависеть от fontconfig/шрифтов в сборке ffmpeg.
    width = int(size.split("x")[0])
    height = int(size.split("x")[1])
    vf = (
        f"drawbox=x='mod(t*220,{width}-140)':y={int(height*0.45)}:w=140:h=140:color={color}@0.9:t=fill,"
        f"drawbox=x='({width}-260)+40*sin(t*2)':y=80:w=180:h=60:color=white@0.15:t=fill,"
        f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.35:t=fill:enable='between(t,3.14,3.26)',"
        f"format=yuv420p"
    )
    # Аудио: синус + шумовой фон + короткий "удар" в момент вспышки.
    af = (
        f"sine=frequency=220:sample_rate=48000:duration={duration},volume=0.10[base];"
        f"sine=frequency=880:sample_rate=48000:duration={duration},volume='if(lt(abs(t-3.2),0.05),0.8,0)'[hit];"
        f"anoisesrc=d={duration}:c=white:r=48000:a=0.02[noise];"
        f"[base][noise]amix=inputs=2:duration=first[m1];"
        f"[m1][hit]amix=inputs=2:duration=first,atrim=duration={duration},aformat=sample_rates=48000:channel_layouts=stereo"
    )
    args = [
        "-f", "lavfi", "-i", f"color=c=0x101418:s={size}:r={fps}:d={duration}",
        "-f", "lavfi", "-i", af,
        "-vf", vf,
        "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "192k",
        "-t", str(duration),
        str(out),
    ]
    run_ffmpeg(args, timeout=120)
    return out


def make_music(name: str = "test_track.wav", duration: float = 20.0, bpm: int = 128, sr: int = 48000) -> Path:
    """Создаёт простой ритмичный WAV-трек с известным BPM (удары по сетке)."""
    out = MUSIC_DIR / name
    total_samples = int(duration * sr)
    beat_interval = 60.0 / bpm
    samples = bytearray()
    for i in range(total_samples):
        t = i / sr
        # базовая гармоника
        val = 0.08 * math.sin(2 * math.pi * 110 * t)
        val += 0.04 * math.sin(2 * math.pi * 220 * t)
        # удар на каждом бите (короткий экспоненциальный импульс + низкая синусоида)
        beat_phase = (t % beat_interval) / beat_interval
        if beat_phase < 0.08:
            env = math.exp(-beat_phase * 45.0)
            val += 0.75 * env * math.sin(2 * math.pi * 70 * t)
            val += 0.25 * env * math.sin(2 * math.pi * 140 * t)
        # лёгкий "бэкбит"
        half = beat_interval / 2
        off_phase = ((t + half) % beat_interval) / beat_interval
        if off_phase < 0.03:
            env = math.exp(-off_phase * 60.0)
            val += 0.25 * env * math.sin(2 * math.pi * 1200 * t)
        # ограничение
        val = max(-1.0, min(1.0, val))
        s = int(val * 32767)
        samples += int(s).to_bytes(2, byteorder="little", signed=True)

    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(samples))
    return out


def main() -> None:
    ensure_dirs()
    clips = [
        make_clip("clip_01.mp4", "red", "CLIP 01", duration=6),
        make_clip("clip_02.mp4", "lime", "CLIP 02", duration=6),
        make_clip("clip_03.mp4", "cyan", "CLIP 03", duration=6),
    ]
    music = make_music("test_track.wav", duration=20.0, bpm=128)
    print("Созданы тестовые клипы:")
    for c in clips:
        print(f" - {c}")
    print(f"Музыка: {music}")


if __name__ == "__main__":
    main()
