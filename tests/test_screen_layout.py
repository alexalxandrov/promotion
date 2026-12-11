"""Tests for screen detection parsing and side-by-side geometry."""
from __future__ import annotations

import unittest

from core.screen_layout import (
    WindowRect,
    _parse_xrandr_geometry,
    _parse_wlr_randr_geometry,
    split_screen,
)


class ScreenLayoutTests(unittest.TestCase):
    def test_even_width_is_split_into_equal_windows(self):
        left, right = split_screen(1920, 1080)
        self.assertEqual(left, WindowRect(0, 0, 960, 1080))
        self.assertEqual(right, WindowRect(960, 0, 960, 1080))

    def test_odd_width_has_no_gap_or_overlap(self):
        left, right = split_screen(1919, 1080)
        self.assertEqual(left.width + right.width, 1919)
        self.assertEqual(right.x, left.x + left.width)
        self.assertEqual(right.width - left.width, 1)

    def test_split_respects_primary_output_origin(self):
        left, right = split_screen(1920, 1080, origin_x=2560, origin_y=360)
        self.assertEqual(left.x, 2560)
        self.assertEqual(right.x, 3520)
        self.assertEqual(left.y, 360)
        self.assertEqual(right.y, 360)

    def test_invalid_screen_size_is_rejected(self):
        with self.assertRaises(ValueError):
            split_screen(1, 1080)
        with self.assertRaises(ValueError):
            split_screen(1920, 0)

    def test_xrandr_prefers_primary_output(self):
        output = """\
DP-1 connected 2560x1440+0+0 (normal left inverted right x axis y axis)
eDP-1 connected primary 1920x1080+2560+360 (normal left inverted right x axis y axis)
"""
        self.assertEqual(
            _parse_xrandr_geometry(output),
            WindowRect(2560, 360, 1920, 1080),
        )

    def test_wlr_randr_reads_current_mode(self):
        output = """\
eDP-1
  1920x1080 px, 60.000000 Hz (preferred, current)
"""
        self.assertEqual(
            _parse_wlr_randr_geometry(output),
            WindowRect(0, 0, 1920, 1080),
        )


if __name__ == "__main__":
    unittest.main()
