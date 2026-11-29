import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from config import Config
from helpers.files import get_download_path, sanitize_filename, cleanup_old_downloads
from helpers.instance import acquire_instance_lock
from helpers.utils import progressArgs, progress_for_pyrogram


class RuntimeTests(unittest.TestCase):
    def test_multibyte_filename_is_bounded_and_keeps_extension(self):
        for label in ["گزارش" * 50, "📚" * 100]:
            name = sanitize_filename(label + ".pdf")
            self.assertLessEqual(len(name.encode("utf-8")), 180)
            self.assertTrue(name.endswith(".pdf"))
        self.assertEqual(sanitize_filename("CON.txt"), "_CON.txt")
        self.assertEqual(sanitize_filename("", "../../fallback.txt"), "fallback.txt")

    def test_cleanup_does_not_remove_fresh_transfer_directory(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(Config, "DOWNLOAD_DIR", directory):
            reservation = Path(get_download_path("1_5", "first.bin"))
            abandoned = Path(directory, "abandoned")
            abandoned.mkdir()
            os.utime(abandoned, (1, 1))
            cleanup_old_downloads(7)
            self.assertFalse(abandoned.exists())
            reservation.write_bytes(b"first chunk")

    def test_lock_rejects_overlap_and_ignores_stale_pid_text(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "bot.pid").write_text(str(os.getpid()))
            with acquire_instance_lock(directory):
                with self.assertRaises(OSError):
                    acquire_instance_lock(directory)
            with acquire_instance_lock(directory):
                pass

    def test_identical_album_names_never_overwrite_queued_files(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(Config, "DOWNLOAD_DIR", directory):
            first = Path(get_download_path("1_2", "../file.bin"))
            first.write_bytes(b"first")
            second = Path(get_download_path("1_2", "file.bin"))
            second.write_bytes(b"second")
            self.assertEqual(first.name, second.name)
            self.assertEqual(first.read_bytes(), b"first")


class ProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_edit_is_throttled_and_final_edit_is_localized(self):
        message = SimpleNamespace(edit=AsyncMock(side_effect=[RuntimeError("unavailable"), None]))
        args = progressArgs("test", message, time.time() - 2, "fa")
        with patch("helpers.utils.monotonic", return_value=20):
            for current in [1, 2, 3, 100, 100]:
                await progress_for_pyrogram(current, 100, *args)
        self.assertEqual(message.edit.await_count, 2)
        self.assertIn("باقی‌مانده", message.edit.await_args.args[0])
        self.assertIn("100%", message.edit.await_args.args[0])
