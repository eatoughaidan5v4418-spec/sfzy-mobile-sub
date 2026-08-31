from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path


CUE_WORDS = ("密码", "暗号", "口令", "验证码", "解锁")
TODAY_WORDS = ("今天", "今日", "当天")
CHINESE_DIGITS = {
    "零": "0",
    "〇": "0",
    "一": "1",
    "幺": "1",
    "二": "2",
    "两": "2",
    "三": "3",
    "四": "4",
    "五": "5",
    "六": "6",
    "七": "7",
    "八": "8",
    "九": "9",
}


class OcrError(RuntimeError):
    """Raised when no confidently disclosed daily code can be found."""


@dataclass(frozen=True)
class OcrResult:
    code: str
    timestamp_seconds: float
    context: str
    confidence: float
    sampled_frames: int
    recognised_frames: int


def _four_digit_candidates(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    for match in re.finditer(r"(?<!\d)\d{4}(?!\d)", text):
        value = match.group(0)
        if value not in seen:
            seen.add(value)
            found.append(value)

    for match in re.finditer(r"(?<!\d)(?:\d[\s,，。.:：、-]*){4}(?!\d)", text):
        value = "".join(character for character in match.group(0) if character.isdigit())
        if len(value) == 4 and value not in seen:
            seen.add(value)
            found.append(value)

    for match in re.finditer(r"[零〇一二两三四五六七八九幺]{4}", text):
        value = "".join(CHINESE_DIGITS[character] for character in match.group(0))
        if value not in seen:
            seen.add(value)
            found.append(value)
    return found


def extract_daily_code(video_path: Path, sample_interval: float = 0.25) -> OcrResult:
    try:
        import cv2
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise OcrError(
            "OCR dependencies are missing; install packages from requirements.txt"
        ) from exc

    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise OcrError(f"OpenCV could not open video: {video_path}")

    fps = float(capture.get(cv2.CAP_PROP_FPS) or 30.0)
    stride = max(1, round(fps * sample_interval))
    recogniser = RapidOCR(use_text_det=False, use_angle_cls=False)

    frame_index = 0
    sampled = 0
    recognised = 0
    observations: list[tuple[float, str, float]] = []
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if frame_index % stride != 0:
                frame_index += 1
                continue

            sampled += 1
            height, width = frame.shape[:2]
            y_start = max(0, height - max(42, round(height * 0.135)))
            y_end = max(y_start + 1, height - max(2, round(height * 0.008)))
            x_start = max(0, round(width * 0.04))
            x_end = min(width, round(width * 0.96))
            subtitle_band = frame[y_start:y_end, x_start:x_end]

            result, _ = recogniser(subtitle_band)
            if result:
                texts = [item for item in result if float(item[2]) >= 0.32]
                if texts:
                    text = " ".join(str(item[1]) for item in texts).strip()
                    confidence = max(float(item[2]) for item in texts)
                    if text:
                        recognised += 1
                        observations.append((frame_index / fps, text, confidence))
            frame_index += 1
    finally:
        capture.release()

    if not observations:
        raise OcrError("No burned-in subtitle text was recognised in the video")

    scored: dict[str, list[tuple[float, float, str, float]]] = defaultdict(list)
    previous_cue_time: float | None = None
    for timestamp, text, confidence in observations:
        has_cue = any(word in text for word in CUE_WORDS)
        has_today = any(word in text for word in TODAY_WORDS)
        if has_cue:
            previous_cue_time = timestamp

        for code in _four_digit_candidates(text):
            score = confidence * 10
            if has_cue:
                score += 60
            elif previous_cue_time is not None and timestamp - previous_cue_time <= 8:
                score += 35
            if has_today:
                score += 20
            if text.count(code) > 1:
                score += 10
            if code in {str(year) for year in range(2020, 2036)} and not has_cue:
                score -= 50
            scored[code].append((score, timestamp, text, confidence))

    if not scored:
        raise OcrError("No four-digit code appeared near a password cue in the subtitles")

    ranked: list[tuple[float, str, tuple[float, float, str, float]]] = []
    for code, hits in scored.items():
        best = max(hits, key=lambda item: item[0])
        aggregate = best[0] + min(len(hits), 5) * 2
        ranked.append((aggregate, code, best))
    ranked.sort(reverse=True)

    aggregate, code, best = ranked[0]
    score, timestamp, context, confidence = best
    if aggregate < 35:
        raise OcrError(
            "Four-digit text was seen, but it was not confidently tied to a disclosed password"
        )
    return OcrResult(
        code=code,
        timestamp_seconds=round(timestamp, 2),
        context=context[:160],
        confidence=round(confidence, 4),
        sampled_frames=sampled,
        recognised_frames=recognised,
    )


__all__ = ["OcrError", "OcrResult", "extract_daily_code", "_four_digit_candidates"]
