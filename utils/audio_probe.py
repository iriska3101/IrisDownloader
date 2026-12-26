"""Inspect an existing local video; never fetch or modify media."""
import re
import subprocess
from pathlib import Path
from typing import Literal

import imageio_ffmpeg

AudioStatus = Literal["present", "absent", "unknown"]
_STREAM = re.compile(
    r"^\s*Stream #0:\d+(?:\[[^\]\r\n]*\])?(?:\([^\)\r\n]*\))?:\s*(Video|Audio):",
    flags=re.MULTILINE | re.IGNORECASE,
)


def probe_audio(video_path: Path) -> AudioStatus:
    """Report audio-stream presence, not whether sound is audible."""
    try:
        result = subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-hide_banner", "-nostdin", "-i", str(video_path),
                "-map", "0:v:0", "-c", "copy", "-t", "0", "-f", "null", "-",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        return "unknown"

    if result.returncode != 0:
        return "unknown"
    # Only inspect input stream descriptions, not the output or mapping.
    stderr = result.stderr or ""
    if "Input #0," not in stderr or "Stream mapping:" not in stderr:
        return "unknown"
    metadata = stderr.split("Input #0,", 1)[1].split("Stream mapping:", 1)[0]
    streams = {kind.lower() for kind in _STREAM.findall(metadata)}
    if "video" not in streams:
        return "unknown"
    return "present" if "audio" in streams else "absent"


def audio_notice(status: AudioStatus) -> str:
    if status == "absent":
        return "⚠️ В файле нет аудиодорожки."
    if status == "unknown":
        return "⚠️ Не удалось проверить наличие аудиодорожки."
    return ""
