"""Unit tests for safe public-room URL matching in the BongaCams adapter."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import ANY, Mock

from platforms.bongacams.adapter import BongaCamsAdapter


class PublicRoomUrlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = BongaCamsAdapter()
        self.adapter.allowed_hosts = {"bongacams.com", "bongacamsc.com"}

    def test_accepts_regional_subdomain_room_url(self) -> None:
        self.assertTrue(
            self.adapter.is_allowed_public_room_url(
                "https://en2.bongacamsc.com/auroraduval"
            )
        )

    def test_matches_configured_room_across_regional_subdomains(self) -> None:
        self.assertTrue(
            self.adapter.matches_preferred_room_url(
                "https://en2.bongacamsc.com/auroraduval/",
                "https://bongacamsc.com/auroraduval",
            )
        )

    def test_does_not_match_a_different_room_path(self) -> None:
        self.assertFalse(
            self.adapter.matches_preferred_room_url(
                "https://en2.bongacamsc.com/another-room",
                "https://bongacamsc.com/auroraduval",
            )
        )

    def test_rejects_untrusted_host_even_when_path_matches(self) -> None:
        self.assertFalse(
            self.adapter.matches_preferred_room_url(
                "https://untrusted.example/auroraduval",
                "https://bongacamsc.com/auroraduval",
            )
        )

    def test_rejects_private_or_payment_routes(self) -> None:
        for path in ("/private", "/login", "/checkout", "/purchase"):
            with self.subTest(path=path):
                self.assertFalse(
                    self.adapter.is_allowed_public_room_url(
                        "https://bongacamsc.com" + path
                    )
                )

    def test_site_root_is_allowed_as_navigation_but_not_as_a_room(self) -> None:
        self.assertTrue(
            self.adapter.is_allowed_public_landing_url(
                "https://en2.bongacamsc.com/"
            )
        )
        self.assertFalse(
            self.adapter.is_allowed_public_room_url(
                "https://en2.bongacamsc.com/"
            )
        )


class PageKeywordMirrorSwitchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = BongaCamsAdapter(
            page_keywords=("Room Offline", "stream unavailable")
        )

    def _context(self):
        return SimpleNamespace(
            driver=SimpleNamespace(current_url="https://mirror-a.example/"),
            logger=Mock(),
        )

    def test_lowercase_sex_trigger_matches_all_page_case_variants(self) -> None:
        for page_variant in ("sex", "Sex", "SEX"):
            with self.subTest(page_variant=page_variant):
                adapter = BongaCamsAdapter(page_keywords=("sex",))
                adapter._page_text = Mock(
                    return_value=f"The page contains {page_variant} as a label."
                )
                adapter._switch_to_next_mirror = Mock(return_value=True)

                self.assertTrue(
                    adapter.handle_page_keyword_match(self._context())
                )
                adapter._switch_to_next_mirror.assert_called_once_with(
                    ANY, "sex"
                )

    def test_matching_is_case_insensitive_for_multiword_phrases(self) -> None:
        self.adapter._page_text = Mock(
            return_value="The ROOM OFFLINE notice is shown on this page."
        )
        self.adapter._switch_to_next_mirror = Mock(return_value=True)

        self.assertTrue(
            self.adapter.handle_page_keyword_match(self._context())
        )
        self.adapter._switch_to_next_mirror.assert_called_once_with(
            ANY, "room offline"
        )

    def test_any_configured_phrase_can_trigger(self) -> None:
        self.adapter._page_text = Mock(
            return_value="Current status: STREAM UNAVAILABLE"
        )
        self.adapter._switch_to_next_mirror = Mock(return_value=True)

        self.assertTrue(
            self.adapter.handle_page_keyword_match(self._context())
        )
        self.adapter._switch_to_next_mirror.assert_called_once()

    def test_unmatched_page_does_not_switch(self) -> None:
        self.adapter._page_text = Mock(return_value="Everything is operating normally.")
        self.adapter._switch_to_next_mirror = Mock(return_value=True)

        self.assertFalse(
            self.adapter.handle_page_keyword_match(self._context())
        )
        self.adapter._switch_to_next_mirror.assert_not_called()

    def test_empty_keyword_list_disables_page_matching(self) -> None:
        self.adapter = BongaCamsAdapter(page_keywords=())
        self.adapter._page_text = Mock(return_value="Room Offline")
        self.adapter._switch_to_next_mirror = Mock(return_value=True)

        self.assertFalse(
            self.adapter.handle_page_keyword_match(self._context())
        )
        self.adapter._page_text.assert_not_called()
        self.adapter._switch_to_next_mirror.assert_not_called()

    def test_same_match_on_same_host_is_not_retried_without_a_state_change(self) -> None:
        self.adapter._page_text = Mock(return_value="Room Offline")
        self.adapter._switch_to_next_mirror = Mock(return_value=False)
        context = self._context()

        self.assertFalse(self.adapter.handle_page_keyword_match(context))
        self.assertFalse(self.adapter.handle_page_keyword_match(context))
        self.adapter._switch_to_next_mirror.assert_called_once()



class PublicVideoInspectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = BongaCamsAdapter()

    def test_detects_decoded_visible_video_frame(self) -> None:
        context = SimpleNamespace(driver=SimpleNamespace(
            execute_script=Mock(return_value={
                "video_element_count": 1,
                "visible_video_count": 1,
                "ready_video_count": 1,
                "playable_video_found": True,
                "videos": [{"ready_state": 4, "width": 1280, "height": 720}],
            })
        ))
        result = self.adapter.inspect_video_player(context)
        self.assertTrue(result["playable_video_found"])
        self.assertEqual(result["ready_video_count"], 1)

    def test_does_not_accept_video_without_decoded_frame(self) -> None:
        context = SimpleNamespace(driver=SimpleNamespace(
            execute_script=Mock(return_value={
                "video_element_count": 1,
                "visible_video_count": 1,
                "ready_video_count": 0,
                "playable_video_found": False,
                "videos": [{"ready_state": 1, "width": 0, "height": 0}],
            })
        ))
        result = self.adapter.inspect_video_player(context)
        self.assertFalse(result["playable_video_found"])
        self.assertEqual(result["visible_video_count"], 1)

    def test_handles_no_video_element(self) -> None:
        context = SimpleNamespace(driver=SimpleNamespace(
            execute_script=Mock(return_value={
                "video_element_count": 0,
                "visible_video_count": 0,
                "ready_video_count": 0,
                "playable_video_found": False,
                "videos": [],
            })
        ))
        result = self.adapter.inspect_video_player(context)
        self.assertFalse(result["playable_video_found"])
        self.assertEqual(result["video_element_count"], 0)


if __name__ == "__main__":
    unittest.main()
