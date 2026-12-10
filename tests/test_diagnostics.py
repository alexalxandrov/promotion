"""Tests for scoped and explicitly configured diagnostic publication."""
import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from collectors.diagnostics import DiagnosticsCollector
from core.config import DiagnosticsConfig, load_config


class DiagnosticsPublicationPolicyTests(unittest.TestCase):
    def test_expected_ssh_remote_is_accepted(self):
        self.assertTrue(
            DiagnosticsCollector._is_expected_remote(
                "git@github.com:alexalxandrov/promotion.git"
            )
        )

    def test_expected_https_remote_is_accepted(self):
        self.assertTrue(
            DiagnosticsCollector._is_expected_remote(
                "https://github.com/alexalxandrov/promotion"
            )
        )

    def test_other_repository_or_host_is_rejected(self):
        for remote in (
            "git@github.com:someone-else/promotion.git",
            "https://github.com/alexalxandrov/another-repo.git",
            "https://github.example.com/alexalxandrov/promotion.git",
            "",
        ):
            with self.subTest(remote=remote):
                self.assertFalse(DiagnosticsCollector._is_expected_remote(remote))

    def test_stage_name_is_restricted_to_safe_filename_characters(self):
        self.assertEqual(
            DiagnosticsCollector._safe_stage("../room 01/player"),
            "room-01-player",
        )

    def test_publication_is_disabled_in_project_settings(self):
        self.assertFalse(load_config().diagnostics.publish_player_diagnostics)

    def test_publication_is_disabled_by_default_in_dataclass(self):
        self.assertFalse(DiagnosticsConfig().publish_player_diagnostics)

    def test_capture_writes_only_scoped_structural_json_and_player_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = SimpleNamespace(
                diagnostics=DiagnosticsConfig(enabled=True, retain_local_runs=2)
            )
            logger = logging.getLogger("diagnostics-test")
            collector = DiagnosticsCollector(config, logger, Path(temp_dir))
            collector.run_dir = Path(temp_dir) / "diagnostics" / "runs" / "test-run"
            collector.started = True

            class FakeElement:
                screenshot_as_png = b"player-image-bytes"

            class FakeDriver:
                current_url = "https://stripchat.com/sample-room"

                def execute_script(self, _script):
                    return {
                        "ready_state": "complete",
                        "origin": "https://stripchat.com",
                        "path": "/sample-room",
                        "language": "en",
                        "viewport": {"width": 1280, "height": 720},
                        "counts": {"videos": 1, "buttons": 2},
                        "candidates": [{
                            "element": FakeElement(),
                            "tag": "div",
                            "class_name": "video-player",
                            "rect": {"width": 640, "height": 360},
                            "controls": [{"label": "Play"}],
                            "videos": [{"ready_state": 2}],
                        }],
                    }

            context = SimpleNamespace(driver=FakeDriver())
            result = collector.capture_player_diagnostics(context, "room-01")

            share_dir = collector.run_dir / "share"
            structure = json.loads((share_dir / "room-01.json").read_text("utf-8"))
            self.assertTrue(result["captured"])
            self.assertTrue(result["screenshot_saved"])
            self.assertTrue((share_dir / "room-01.png").is_file())
            self.assertEqual(structure["candidate_count"], 1)
            self.assertTrue(structure["privacy"]["chat_subtrees_excluded"])
            self.assertFalse(structure["privacy"]["chat_messages_read"])
            self.assertFalse(structure["privacy"]["cookies_or_storage_read"])
            self.assertNotIn("element", structure["candidates"][0])


if __name__ == "__main__":
    unittest.main()
