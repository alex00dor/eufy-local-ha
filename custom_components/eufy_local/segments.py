"""Helpers for encoding, decoding, and formatting hardware segment blockout masks."""
from __future__ import annotations

from collections.abc import Iterable
import re

MAX_SEGMENTS = 128
MIN_BLOCKOUT_BYTES = 3
MAX_BLOCKOUT_BYTES = 16


def _is_valid_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _segment_limit(max_segments: int | None) -> int:
    if max_segments is not None and _is_valid_int(max_segments) and max_segments > 0:
        return min(max_segments, MAX_SEGMENTS)
    return MAX_SEGMENTS


def is_segment_disabled(mask: int, segment: int) -> bool:
    """Return True if 1-based segment is disabled in the blockout bitmask."""
    if not _is_valid_int(mask) or mask < 0:
        raise ValueError(f"Invalid blockout mask: {mask!r}")
    if not _is_valid_int(segment) or not 1 <= segment <= MAX_SEGMENTS:
        raise ValueError(f"Segment {segment!r} out of range (1..{MAX_SEGMENTS})")
    return bool(mask & (1 << (segment - 1)))


def set_segment_disabled(mask: int, segment: int, disabled: bool) -> int:
    """Return an updated blockout bitmask with 1-based segment enabled or disabled."""
    if not _is_valid_int(mask) or mask < 0:
        raise ValueError(f"Invalid blockout mask: {mask!r}")
    if not _is_valid_int(segment) or not 1 <= segment <= MAX_SEGMENTS:
        raise ValueError(f"Segment {segment!r} out of range (1..{MAX_SEGMENTS})")
    bit = 1 << (segment - 1)
    return (mask | bit) if disabled else (mask & ~bit)


def disabled_segments_from_mask(
    mask: int, total_segments: int | None = None
) -> list[int]:
    """Return sorted 1-based disabled segment numbers from a blockout bitmask."""
    if not _is_valid_int(mask) or mask < 0:
        raise ValueError(f"Invalid blockout mask: {mask!r}")
    if total_segments is not None and _is_valid_int(total_segments) and total_segments > 0:
        upper = min(total_segments, MAX_SEGMENTS)
    else:
        upper = min(mask.bit_length(), MAX_SEGMENTS)
    return [seg for seg in range(1, upper + 1) if mask & (1 << (seg - 1))]


def mask_from_disabled_segments(
    segments: Iterable[int], *, max_segments: int | None = None
) -> int:
    """Build a blockout bitmask from 1-based disabled segment numbers."""
    limit = _segment_limit(max_segments)
    mask = 0
    for seg in segments:
        if not _is_valid_int(seg) or not 1 <= seg <= limit:
            raise ValueError(f"Segment {seg} out of range (1..{limit})")
        mask |= 1 << (seg - 1)
    return mask


def format_segment_ranges(segments: Iterable[int]) -> str:
    """Format 1-based segment numbers as compact ranges (e.g. '1-4, 9, 20')."""
    ordered = sorted(set(segments))
    if not ordered:
        return ""
    ranges: list[str] = []
    start = end = ordered[0]
    for seg in ordered[1:]:
        if seg == end + 1:
            end = seg
        else:
            ranges.append(str(start) if start == end else f"{start}-{end}")
            start = end = seg
    ranges.append(str(start) if start == end else f"{start}-{end}")
    return ", ".join(ranges)


def parse_segment_spec(
    spec: str | Iterable[int | str] | int | None,
    *,
    max_segments: int | None = None,
) -> list[int]:
    """Parse segment numbers or ranges (e.g. '1-4, 9, 20' or [1, '3-5']) into sorted 1-based ints."""
    limit = _segment_limit(max_segments)
    if spec is None:
        return []
    if isinstance(spec, bool):
        raise ValueError("Segment specification cannot be a boolean")
    if isinstance(spec, int):
        if not 1 <= spec <= limit:
            raise ValueError(f"Segment {spec} out of range (1..{limit})")
        return [spec]

    result: set[int] = set()
    if isinstance(spec, str):
        text = spec.strip()
        if not text:
            return []
        normalized = re.sub(r"(?<=\d)\s*-\s*(?=\d)", "-", text)
        for token in re.split(r"[,;\s]+", normalized):
            if not token:
                continue
            if "-" in token:
                parts = token.split("-")
                if (
                    len(parts) != 2
                    or not (parts[0].isascii() and parts[0].isdigit())
                    or not (parts[1].isascii() and parts[1].isdigit())
                ):
                    raise ValueError(f"Invalid segment range '{token}'")
                start, end = int(parts[0]), int(parts[1])
                if start > end:
                    raise ValueError(
                        f"Invalid range '{token}': start must be <= end"
                    )
                if not (1 <= start <= limit and 1 <= end <= limit):
                    raise ValueError(
                        f"Segment range '{token}' out of range (1..{limit})"
                    )
                result.update(range(start, end + 1))
            else:
                if not (token.isascii() and token.isdigit()):
                    raise ValueError(f"Invalid segment '{token}'")
                num = int(token)
                if not 1 <= num <= limit:
                    raise ValueError(f"Segment {num} out of range (1..{limit})")
                result.add(num)
        return sorted(result)

    if isinstance(spec, (bytes, bytearray)) or not isinstance(spec, Iterable):
        raise ValueError(f"Invalid segment specification: {spec!r}")

    for item in spec:
        if isinstance(item, (int, str)) and not isinstance(item, bool):
            result.update(parse_segment_spec(item, max_segments=max_segments))
        else:
            raise ValueError(f"Invalid segment entry: {item!r}")
    return sorted(result)


def encode_blockout_tlv(
    mask: int,
    total_segments: int | None = None,
    *,
    previous_mask: int | None = None,
) -> bytes:
    """Encode a 0x0201 blockout TLV (tag 0xA6, little-endian mask)."""
    if not _is_valid_int(mask) or not 0 <= mask < (1 << MAX_SEGMENTS):
        raise ValueError(f"Blockout mask out of range: {mask!r}")
    total_bits = (
        min(total_segments, MAX_SEGMENTS)
        if total_segments is not None
        and _is_valid_int(total_segments)
        and total_segments > 0
        else 0
    )
    prev_bits = (
        min(previous_mask.bit_length(), MAX_SEGMENTS)
        if previous_mask is not None
        and _is_valid_int(previous_mask)
        and previous_mask > 0
        else 0
    )
    bit_count = max(total_bits, mask.bit_length(), prev_bits)
    byte_len = max(MIN_BLOCKOUT_BYTES, (bit_count + 7) // 8)
    if byte_len > MAX_BLOCKOUT_BYTES:
        raise ValueError(
            f"Blockout mask requires {byte_len} bytes, max is {MAX_BLOCKOUT_BYTES}"
        )
    return bytes([0xA6, byte_len]) + mask.to_bytes(byte_len, "little")
