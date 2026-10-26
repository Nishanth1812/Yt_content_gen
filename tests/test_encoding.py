"""Tests for portable FFmpeg encoder selection."""

import unittest

from core.config import VIDEO_PRESETS
from pipeline.encoding import choose_encoder, parse_encoder_names


class TestEncoding(unittest.TestCase):
    def test_prefers_nvenc_when_hardware_is_enabled_and_available(self):
        selected = choose_encoder({"libx264", "h264_nvenc"}, "libx264", True)
        self.assertEqual(selected, "h264_nvenc")

    def test_falls_back_to_requested_software_encoder(self):
        selected = choose_encoder({"libx264"}, "libx264", True)
        self.assertEqual(selected, "libx264")

    def test_hardware_can_be_disabled(self):
        selected = choose_encoder({"libx264", "h264_nvenc"}, "libx264", False)
        self.assertEqual(selected, "libx264")

    def test_encoder_output_parser_extracts_names(self):
        output = """
         V..... h264_nvenc           NVIDIA NVENC H.264 encoder
         V..... libx264              libx264 H.264 encoder
        """
        self.assertEqual(
            parse_encoder_names(output), {"h264_nvenc", "libx264"}
        )

    def test_nvenc_uses_constant_quality_parameter(self):
        params = VIDEO_PRESETS["quality"].get_ffmpeg_params("h264_nvenc")
        self.assertIn("-cq", params)
        self.assertNotIn("-crf", params)


if __name__ == "__main__":
    unittest.main()
