from __future__ import annotations

import subprocess
import unittest
from unittest.mock import Mock

from core.kwin_focus import ensure_kwin_focus_rules


class KWinFocusRulesTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "XDG_SESSION_TYPE": "x11",
            "XDG_CURRENT_DESKTOP": "KDE",
            "DISPLAY": ":0",
        }
        self.logger = Mock()
        self.commands = []
        self.values = {("General", "count"): "0"}

        def fake_run(command, **kwargs):
            self.commands.append(command)
            if command[0].startswith("kreadconfig"):
                group = command[command.index("--group") + 1]
                key = command[command.index("--key") + 1]
                default = command[command.index("--default") + 1]
                return Mock(stdout=self.values.get((group, key), default))
            if command[0].startswith("kwriteconfig"):
                group = command[command.index("--group") + 1]
                key = command[command.index("--key") + 1]
                value = command[-1]
                self.values[(group, key)] = value
            return Mock(stdout="")

        self.fake_run = fake_run
        self.which = lambda name: (
            f"/usr/bin/{name}" if name in {
                "kwriteconfig6", "kreadconfig6", "qdbus6"
            } else None
        )

    def test_adds_two_scoped_extreme_rules_and_reloads_kwin(self):
        result = ensure_kwin_focus_rules(
            ("stripchat", "chaturbate"),
            self.logger,
            environ=self.env,
            which=self.which,
            run=self.fake_run,
        )
        self.assertTrue(result)
        self.assertEqual(self.values[("General", "count")], "2")
        for group, platform in (("1", "stripchat"), ("2", "chaturbate")):
            self.assertEqual(self.values[(group, "wmclass")], f"promotion-{platform}")
            self.assertEqual(self.values[(group, "wmclassmatch")], "1")
            self.assertEqual(self.values[(group, "fsplevel")], "4")
            self.assertEqual(self.values[(group, "fsplevelrule")], "2")
            self.assertEqual(self.values[(group, "wmclasscomplete")], "false")
        self.assertEqual(
            self.commands[-1],
            ["/usr/bin/qdbus6", "org.kde.KWin", "/KWin", "reconfigure"],
        )

    def test_is_idempotent_and_preserves_existing_rules(self):
        self.values.update({
            ("General", "count"): "3",
            ("1", "Description"): "User's existing rule",
            ("2", "Description"): "Promotion focus protection - Stripchat",
            ("2", "wmclass"): "promotion-stripchat",
            ("3", "Description"): "Promotion focus protection - Chaturbate",
        })
        result = ensure_kwin_focus_rules(
            ("stripchat", "chaturbate"),
            self.logger,
            environ=self.env,
            which=self.which,
            run=self.fake_run,
        )
        self.assertTrue(result)
        self.assertEqual(self.values[("General", "count")], "3")
        self.assertEqual(self.values[("1", "Description")], "User's existing rule")
        self.assertEqual(self.values[("2", "wmclass")], "promotion-stripchat")
        self.assertEqual(self.values[("3", "wmclass")], "promotion-chaturbate")

    def test_skips_non_kde_or_non_x11_sessions_without_commands(self):
        for key, value in (
            ("XDG_SESSION_TYPE", "wayland"),
            ("XDG_CURRENT_DESKTOP", "GNOME"),
        ):
            env = dict(self.env)
            env[key] = value
            self.assertFalse(
                ensure_kwin_focus_rules(
                    ("stripchat", "chaturbate"),
                    self.logger,
                    environ=env,
                    which=self.which,
                    run=self.fake_run,
                )
            )
        self.assertEqual(self.commands, [])

    def test_missing_kde_utilities_is_non_fatal(self):
        self.assertFalse(
            ensure_kwin_focus_rules(
                ("stripchat", "chaturbate"),
                self.logger,
                environ=self.env,
                which=lambda _name: None,
                run=self.fake_run,
            )
        )
        self.logger.warning.assert_called_once()

    def test_failed_kwin_reload_is_reported_without_crashing_startup(self):
        def fail_on_reload(command, **kwargs):
            if command[0].startswith("qdbus"):
                raise subprocess.CalledProcessError(1, command)
            return self.fake_run(command, **kwargs)

        self.assertFalse(
            ensure_kwin_focus_rules(
                ("stripchat", "chaturbate"),
                self.logger,
                environ=self.env,
                which=self.which,
                run=fail_on_reload,
            )
        )
        self.logger.warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
