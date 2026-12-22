from __future__ import annotations

import json
import platform
import shutil
import subprocess
from pathlib import Path


def _run(cmd: list[str]) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except Exception as e:
        return 1, "", str(e)


def check_ffmpeg() -> dict:
    info = {"ffmpeg": False, "ffprobe": False, "ffmpeg_path": None, "ffprobe_path": None, "ffmpeg_version": None}
    info["ffmpeg_path"] = shutil.which("ffmpeg")
    info["ffprobe_path"] = shutil.which("ffprobe")
    info["ffmpeg"] = info["ffmpeg_path"] is not None
    info["ffprobe"] = info["ffprobe_path"] is not None
    if info["ffmpeg"]:
        code, out, _ = _run(["ffmpeg", "-version"])
        if code == 0 and out:
            info["ffmpeg_version"] = out.splitlines()[0]
    return info


def check_nvenc() -> dict:
    res = {"nvenc_available": False, "h264_nvenc": False, "hevc_nvenc": False}
    code, out, err = _run(["ffmpeg", "-hide_banner", "-encoders"])
    text = out + "\n" + err
    res["h264_nvenc"] = "h264_nvenc" in text
    res["hevc_nvenc"] = "hevc_nvenc" in text
    res["nvenc_available"] = res["h264_nvenc"]
    return res


def check_nvidia_gpu() -> dict:
    res = {"nvidia_smi": False, "gpus": [], "driver": None}
    path = shutil.which("nvidia-smi")
    res["nvidia_smi"] = path is not None
    if not path:
        return res
    code, out, _ = _run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
    if code == 0 and out:
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                res["gpus"].append({"name": parts[0], "memory": parts[1], "driver": parts[2]})
                res["driver"] = parts[2]
    return res


def check_python_packages() -> dict:
    packages = ["numpy", "cv2", "pydantic", "typer", "rich", "soundfile", "yaml"]
    result = {}
    for pkg in packages:
        try:
            __import__(pkg)
            result[pkg] = True
        except Exception:
            result[pkg] = False
    try:
        __import__("librosa")
        result["librosa"] = True
    except Exception:
        result["librosa"] = False
    return result


def collect_system_report() -> dict:
    return {
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "ffmpeg": check_ffmpeg(),
        "nvenc": check_nvenc(),
        "gpu": check_nvidia_gpu(),
        "python_packages": check_python_packages(),
    }


def main() -> None:
    report = collect_system_report()
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
