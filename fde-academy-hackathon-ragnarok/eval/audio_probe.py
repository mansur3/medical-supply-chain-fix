"""Transcribe the call recording with faster-whisper (CPU, int8)."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "data" / "documents" / "19_Helpline_Recordings" / "helpline_recording_0412.wav"
OUT = ROOT / "eval" / "audio_transcript.txt"

model = WhisperModel("small.en", device="cpu", compute_type="int8")
with wave.open(str(AUDIO), "rb") as wav:
    assert wav.getframerate() == 16000 and wav.getnchannels() == 1 and wav.getsampwidth() == 2, (
        wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
    )
    audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
segments, info = model.transcribe(audio, beam_size=5, word_timestamps=True)
lines = [f"language={info.language} duration={info.duration:.1f}s"]
for seg in segments:
    lines.append(f"[{seg.start:6.2f} -> {seg.end:6.2f}] {seg.text.strip()}")
OUT.write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines))
