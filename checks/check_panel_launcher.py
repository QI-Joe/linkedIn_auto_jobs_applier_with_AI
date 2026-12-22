"""仅模拟本机启动器，不打开页面，不启动浏览器或投递任务。"""
import unittest
from unittest.mock import patch

from src.panel import launcher


class LauncherTests(unittest.TestCase):
    def test_double_click_keeps_existing_task_without_external_browser(self) -> None:
        with patch("sys.argv", ["launcher"]), patch.object(launcher, "status", return_value={"state": "running"}), \
                patch.object(launcher, "start") as start, patch.object(launcher, "request") as request, \
                patch.object(launcher.webbrowser, "open") as show:
            self.assertEqual(launcher.main(), 0)
            start.assert_not_called()
            request.assert_not_called()
            show.assert_not_called()

    def test_explicit_external_browser(self) -> None:
        with patch("sys.argv", ["launcher", "--open"]), patch.object(launcher, "status", return_value={"state": "idle"}), \
                patch.object(launcher.webbrowser, "open") as show:
            self.assertEqual(launcher.main(), 0)
            show.assert_called_once_with("http://127.0.0.1:8765/")

    def test_restart_only_when_safe(self) -> None:
        with patch.object(launcher, "request") as request:
            for state in ("paused", "running", "stopping"):
                with self.assertRaises(RuntimeError):
                    launcher.restart_idle({"state": state, "id": "test"})
            request.assert_not_called()

    def test_stopped_task_and_relaunch(self) -> None:
        with patch("sys.argv", ["launcher", "--restart", "--no-open"]), \
                patch.object(launcher, "status", side_effect=[{"state": "stopped", "id": "test"}, None]), \
                patch.object(launcher, "request") as request, patch.object(launcher, "start") as start, \
                patch.object(launcher.webbrowser, "open") as show:
            self.assertEqual(launcher.main(), 0)
            request.assert_called_once_with("shutdown", {"id": "test"})
            start.assert_called_once_with()
            show.assert_not_called()

    def test_shutdown_reset_must_still_verify_port(self) -> None:
        with patch.object(launcher, "request", side_effect=ConnectionResetError), \
                patch.object(launcher, "status", side_effect=[{"state": "stopped"}, None]) as status:
            launcher.restart_idle({"state": "done", "id": "old"})
            self.assertEqual(status.call_count, 2)

    def test_refuse_unrelated_service(self) -> None:
        with patch.object(launcher, "request", return_value={"other": True}) as request:
            with self.assertRaises(RuntimeError):
                launcher.status()
            request.assert_called_once_with("config")
