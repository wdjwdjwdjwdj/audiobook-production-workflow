"""Order-preserving sentence-level alignment for the MVP."""

from __future__ import annotations

from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path
from typing import Iterable

from audiobook.audio.ffmpeg import probe_duration
from audiobook.domain.models import AlignmentItem, ScriptSegment, TranscriptSegment
from audiobook.pipeline.text import similarity


def _best_window(expected: str, transcript: list[TranscriptSegment], start_index: int, max_window: int = 5):
    if start_index >= len(transcript):
        return None
    best = None
    for width in range(1, min(max_window, len(transcript) - start_index) + 1):
        window = transcript[start_index : start_index + width]
        heard = "".join(item.text for item in window)
        score = similarity(expected, heard)
        candidate = (score, width, window)
        if best is None or candidate[0] > best[0]:
            best = candidate
    return best


def align_long_transcript(
    script_segments: Iterable[ScriptSegment], transcript_segments: list[TranscriptSegment], audio_file: str
) -> list[AlignmentItem]:
    """Map ordered script segments to contiguous ASR windows."""

    result: list[AlignmentItem] = []
    cursor = 0
    for script_segment in script_segments:
        candidate = _best_window(script_segment.text, transcript_segments, cursor)
        if candidate is None:
            result.append(
                AlignmentItem(
                    segment_id=script_segment.segment_id,
                    audio_file=audio_file,
                    start=None,
                    end=None,
                    match_type="asr_alignment",
                    confidence=0.0,
                    status="missing",
                    notes="没有剩余 ASR 片段可供匹配。",
                )
            )
            continue

        score, width, window = candidate
        cursor += width
        status = "matched" if score >= 0.65 else "review_required"
        result.append(
            AlignmentItem(
                segment_id=script_segment.segment_id,
                audio_file=audio_file,
                start=window[0].start,
                end=window[-1].end,
                match_type="asr_alignment",
                confidence=score,
                status=status,
                notes="句子级顺序匹配；低分结果必须人工复核。" if status != "matched" else "",
            )
        )
    return result


def align_short_files(
    script_segments: list[ScriptSegment], audio_files: list[str | Path]
) -> list[AlignmentItem]:
    """Reserve unique filename-ID matches before suggesting order-based fallbacks."""

    paths = list(dict.fromkeys(Path(path) for path in audio_files))
    by_id: dict[str, list[Path]] = defaultdict(list)
    for path in paths:
        by_id[path.stem].append(path)
    script_ids = Counter(segment.segment_id for segment in script_segments)
    unmatched = iter(path for path in paths if path.stem not in script_ids)
    result: list[AlignmentItem] = []
    for segment in script_segments:
        candidates = by_id.get(segment.segment_id, [])
        if script_ids[segment.segment_id] > 1 or len(candidates) > 1:
            note = (
                "画本片段 ID 重复；请先为每个片段指定唯一 ID。"
                if script_ids[segment.segment_id] > 1
                else "多个音频文件匹配同一片段 ID；请人工确认，不自动择一。"
            )
            result.append(AlignmentItem(segment.segment_id, None, None, None, "metadata",
                                        0.0, "review_required", note))
            continue

        named = bool(candidates)
        path = candidates[0] if named else next(unmatched, None)
        if path is None:
            result.append(AlignmentItem(segment.segment_id, None, None, None, "metadata",
                                        0.0, "missing", "没有找到对应音频文件。"))
            continue

        duration = probe_duration(path)
        if duration is not None and (not isfinite(duration) or duration <= 0.0):
            duration = None
        notes = []
        if not named:
            notes.append("按剩余音频的上传顺序提出候选；请人工确认，不能视为已对轨。")
        if duration is None:
            notes.append("未取得有效音频时长；不生成时间码。")
        result.append(
            AlignmentItem(
                segment_id=segment.segment_id,
                audio_file=str(path),
                start=0.0 if duration is not None else None,
                end=duration,
                match_type="metadata" if named else "manual",
                confidence=(0.99 if named else 0.75) if duration is not None else 0.0,
                status="matched" if named and duration is not None else "review_required",
                notes="".join(notes),
            )
        )
    return result
