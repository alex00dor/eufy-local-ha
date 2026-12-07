"""Unit tests for segment range parsing, formatting, and blockout TLV encoding."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

from tests._ha_stubs import install_stubs

install_stubs()

from custom_components.eufy_local.segments import (  # noqa: E402
    MAX_SEGMENTS,
    disabled_segments_from_mask,
    encode_blockout_tlv,
    format_segment_ranges,
    is_segment_disabled,
    mask_from_disabled_segments,
    parse_segment_spec,
    set_segment_disabled,
)


class TestSegmentsStandaloneImport(unittest.TestCase):
    def test_segments_module_has_no_third_party_dependencies(self) -> None:
        segments_path = (
            Path(__file__).resolve().parents[1]
            / "custom_components"
            / "eufy_local"
            / "segments.py"
        )
        spec = importlib.util.spec_from_file_location("_standalone_segments", segments_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.MAX_SEGMENTS, 128)


class TestBlockoutProtocolVectors(unittest.TestCase):
    def test_protocol_md_table_vectors(self) -> None:
        cases = [
            ([1, 2, 3, 4], "a6030f0000"),
            ([5, 6, 7, 8], "a603f00000"),
            ([9, 10, 11, 12], "a603000f00"),
            ([13, 14, 15, 16], "a60300f000"),
            ([17, 18, 19, 20], "a60300000f"),
            ([1, 3, 5, 7, 9], "a603550100"),
            ([11, 13, 15, 17, 19], "a603005405"),
            ([9, 20], "a603000108"),
            ([], "a603000000"),
        ]
        for segments, expected_hex in cases:
            with self.subTest(segments=segments):
                mask = mask_from_disabled_segments(segments, max_segments=20)
                tlv = encode_blockout_tlv(mask, total_segments=20)
                self.assertEqual(tlv.hex(), expected_hex)

    def test_longer_strings_sizing(self) -> None:
        self.assertEqual(encode_blockout_tlv(0, total_segments=30), bytes.fromhex("a60400000000"))
        self.assertEqual(
            encode_blockout_tlv(1 << 59, total_segments=60),
            bytes.fromhex("a6080000000000000008"),
        )
        self.assertEqual(len(encode_blockout_tlv(0, total_segments=90)), 14)  # 2 + 12
        self.assertEqual(len(encode_blockout_tlv(1 << 127, total_segments=128)), 18)  # 2 + 16

    def test_clearing_high_bit_keeps_previous_mask_width(self) -> None:
        tlv = encode_blockout_tlv(0, total_segments=None, previous_mask=(1 << 59))
        self.assertEqual(tlv, bytes.fromhex("a6080000000000000000"))


class TestBitmaskAndRangeHelpers(unittest.TestCase):
    def test_bit_helpers(self) -> None:
        mask = 0
        mask = set_segment_disabled(mask, 1, True)
        mask = set_segment_disabled(mask, 9, True)
        mask = set_segment_disabled(mask, 20, True)
        self.assertTrue(is_segment_disabled(mask, 1))
        self.assertFalse(is_segment_disabled(mask, 2))
        self.assertTrue(is_segment_disabled(mask, 9))
        self.assertTrue(is_segment_disabled(mask, 20))

        mask = set_segment_disabled(mask, 1, False)
        self.assertFalse(is_segment_disabled(mask, 1))
        self.assertEqual(disabled_segments_from_mask(mask, total_segments=20), [9, 20])
        self.assertEqual(disabled_segments_from_mask(mask), [9, 20])

    def test_disabled_segments_respects_total_segments(self) -> None:
        mask = mask_from_disabled_segments([1, 5, 25])
        self.assertEqual(disabled_segments_from_mask(mask, total_segments=20), [1, 5])
        self.assertEqual(disabled_segments_from_mask(mask, total_segments=None), [1, 5, 25])

    def test_format_segment_ranges(self) -> None:
        self.assertEqual(format_segment_ranges([]), "")
        self.assertEqual(format_segment_ranges([5]), "5")
        self.assertEqual(format_segment_ranges([1, 2]), "1-2")
        self.assertEqual(format_segment_ranges([20, 4, 2, 1, 9, 3, 9]), "1-4, 9, 20")

    def test_parse_segment_spec_valid(self) -> None:
        self.assertEqual(parse_segment_spec(None), [])
        self.assertEqual(parse_segment_spec(""), [])
        self.assertEqual(parse_segment_spec("   "), [])
        self.assertEqual(parse_segment_spec(9, max_segments=20), [9])
        self.assertEqual(parse_segment_spec("9", max_segments=20), [9])
        self.assertEqual(
            parse_segment_spec("1 - 4, 9 20", max_segments=20),
            [1, 2, 3, 4, 9, 20],
        )
        self.assertEqual(
            parse_segment_spec("1;3-5, 2", max_segments=20),
            [1, 2, 3, 4, 5],
        )
        self.assertEqual(
            parse_segment_spec([1, "3-5", 9, "3-4"], max_segments=20),
            [1, 3, 4, 5, 9],
        )

    def test_parse_segment_spec_errors(self) -> None:
        invalid_cases = [
            (0, None),
            (-1, None),
            (True, None),
            (False, None),
            ("-3", None),
            ("1, -2", None),
            ("1 - -2", None),
            ("1 -", None),
            ("5-2", None),
            ("1-4-6", None),
            ("abc", None),
            ("1, two", None),
            (b"1-3", None),
            ([True], None),
            ("21", 20),
            ("18-22", 20),
            (MAX_SEGMENTS + 1, None),
        ]
        for spec, max_segments in invalid_cases:
            with self.subTest(spec=spec, max_segments=max_segments):
                with self.assertRaises(ValueError):
                    parse_segment_spec(spec, max_segments=max_segments)

    def test_mask_and_bit_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            is_segment_disabled(-1, 1)
        with self.assertRaises(ValueError):
            is_segment_disabled(0, 0)
        with self.assertRaises(ValueError):
            is_segment_disabled(0, True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            set_segment_disabled(0, MAX_SEGMENTS + 1, True)
        with self.assertRaises(ValueError):
            mask_from_disabled_segments([21], max_segments=20)
        with self.assertRaises(ValueError):
            encode_blockout_tlv(-1)
        with self.assertRaises(ValueError):
            encode_blockout_tlv(1 << MAX_SEGMENTS)


if __name__ == "__main__":
    unittest.main()
