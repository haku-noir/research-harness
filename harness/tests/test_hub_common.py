"""harness/scripts/hub_common.py の単体テスト。"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "harness" / "scripts"))
import hub_common as hc  # noqa: E402


class TestHubCommon(unittest.TestCase):
    def test_conflict_ok(self):
        self.assertTrue(hc.conflict_ok(["<<<<<<< HEAD", "=======", ">>>>>>> other"]))
        self.assertTrue(hc.conflict_ok(["<<<<<<< HEAD", "||||||| base", "=======", ">>>>>>> other"]))
        self.assertTrue(hc.conflict_ok([
            "<<<<<<< HEAD", "=======", ">>>>>>> other",
            "<<<<<<< HEAD", "=======", ">>>>>>> other",
        ]))
        self.assertFalse(hc.conflict_ok(["<<<<<<< HEAD", "======="]))
        self.assertFalse(hc.conflict_ok(["=======", ">>>>>>> other"]))
        self.assertFalse(hc.conflict_ok(["<<<<<<< HEAD", "<<<<<<< nested", "=======", ">>>>>>> other"]))

    def test_hub_lock_lifecycle_and_stale_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            lock_path = Path(td) / "hub-scripts.lock"
            lock = hc.HubLock(lock_path, stale_sec=1)
            self.assertTrue(lock.acquire(wait=0.5))
            self.assertTrue(lock.held)
            self.assertEqual(lock.owner(), str(os.getpid()))

            # 別のロックインスタンスは、生きているロックを取れない
            other = hc.HubLock(lock_path, stale_sec=60)
            self.assertFalse(other.acquire(wait=0.1))

            # held でないインスタンスの keep() は時刻を動かさない
            old_mtime = lock_path.stat().st_mtime - 50
            os.utime(lock_path, (old_mtime, old_mtime))
            other.keep()
            self.assertAlmostEqual(lock_path.stat().st_mtime, old_mtime, delta=1.0)

            # 古くなったロックは再取得で回収される
            stale_lock = hc.HubLock(lock_path, stale_sec=1)
            self.assertTrue(stale_lock.acquire(wait=0.5))
            stale_lock.release()
            self.assertFalse(lock_path.exists())

            # 他プロセスの PID が書かれたロックを誤って消さない
            lock_path.write_text("99999999", encoding="ascii")
            stale_lock.release()
            self.assertTrue(lock_path.exists())

    def test_write_text_and_clean_temps(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sub" / "doc.md"
            hc.write_text(p, "hello\nworld\n")
            self.assertEqual(p.read_bytes(), b"hello\nworld\n")

            # BOM 付きの同一テキスト：bom_ok=True なら書き直さず、bom_ok=False なら BOM を外す
            p.write_bytes(b"\xef\xbb\xbfhello\nworld\n")
            hc.write_text(p, "hello\nworld\n", bom_ok=True)
            self.assertTrue(p.read_bytes().startswith(b"\xef\xbb\xbf"))
            hc.write_text(p, "hello\nworld\n", bom_ok=False)
            self.assertEqual(p.read_bytes(), b"hello\nworld\n")

            # サロゲート文字でも落ちずに書ける
            hc.write_text(p, "bad \ud83d char\n")
            self.assertIn("char", p.read_text(encoding="utf-8"))

            # 読み取り専用ファイルは PermissionError
            ro = Path(td) / "readonly.md"
            ro.write_text("x", encoding="utf-8")
            os.chmod(ro, stat.S_IREAD)
            try:
                with self.assertRaises(PermissionError):
                    hc.write_text(ro, "y")
            finally:
                os.chmod(ro, stat.S_IREAD | stat.S_IWRITE)

            # clean_temps は古い一時ファイルだけを消す
            old_tmp = Path(td) / ".tab.tmp"
            new_tmp = Path(td) / ".tcd.tmp"
            keep_file = Path(td) / "notes.tmp"
            for f in (old_tmp, new_tmp, keep_file):
                f.write_text("x", encoding="utf-8")
            # mtime と ctime の両方が古い条件のテスト（Windows では ctime が作成時刻なので直接閾値を調整）
            old_t = time.time() - 1000
            os.utime(old_tmp, (old_t, old_t))
            orig = hc.TEMP_STALE_SEC
            try:
                if os.name != "nt":
                    hc.clean_temps([td])
                    self.assertFalse(old_tmp.exists())
                else:
                    # Windows では新規作成直後の ctime が現在時刻なので、閾値を負にして一致ルールだけ検証
                    hc.TEMP_STALE_SEC = -1
                    hc.clean_temps([td])
                    self.assertFalse(old_tmp.exists())
                    self.assertFalse(new_tmp.exists())
                self.assertTrue(keep_file.exists())
            finally:
                hc.TEMP_STALE_SEC = orig

    def test_strip_reminders_tag_text_and_not_typed(self):
        self.assertEqual(
            hc.strip_reminders("a<system-reminder>secret</system-reminder>b"),
            "ab",
        )
        # 閉じていないタグでも落ちずに残す
        self.assertEqual(hc.strip_reminders("a<system-reminder>open"), "a<system-reminder>open")
        self.assertEqual(hc.tag_text("<command-name>/foo</command-name>", "command-name"), "/foo")
        self.assertIsNone(hc.tag_text("<command-name>/foo", "command-name"))

        self.assertTrue(hc.not_typed({"turnOrigin": "host_synthetic"}))
        self.assertTrue(hc.not_typed({"turnOrigin": "sdk", "entrypoint": "sdk-cli"}))
        self.assertTrue(hc.not_typed({"turnOrigin": "sdk", "turnPosition": {"promptIndex": 0}}))
        self.assertFalse(hc.not_typed({"turnOrigin": "sdk", "turnPosition": {"promptIndex": 1}}))
        self.assertFalse(hc.not_typed({"turnOrigin": "user"}))

    def test_fs_path_and_strip_long_prefix(self):
        if os.name == "nt":
            long_p = "C:\\" + ("a" * 130) + "\\" + ("b" * 130) + "\\file.jsonl"
            fp = hc.fs_path(long_p)
            self.assertTrue(str(fp).startswith("\\\\?\\"))
            self.assertEqual(hc.strip_long_prefix(str(fp)), long_p)
            unc = "\\\\server\\share\\" + ("x" * 250) + "\\f.jsonl"
            fp_unc = hc.fs_path(unc)
            self.assertTrue(str(fp_unc).startswith("\\\\?\\UNC\\server\\share\\"))
            self.assertEqual(hc.strip_long_prefix(str(fp_unc)), unc)
            # 短いパスは接頭辞を付けない
            short_p = "C:\\short\\a.txt"
            self.assertEqual(str(hc.fs_path(short_p)), short_p)

        # 実際に 270 字超のパスへ write_text / read できること
        with tempfile.TemporaryDirectory() as td:
            deep = Path(td) / ("d" * 110) / ("e" * 110)
            target = deep / "11111111-2222-3333-4444-555555555555.jsonl"
            self.assertGreater(len(str(target)), 260)
            try:
                hc.write_text(target, "ok\n")
                self.assertEqual(hc.fs_path(target).read_text(encoding="utf-8"), "ok\n")
            finally:
                import shutil
                rm_root = Path("\\\\?\\" + os.path.abspath(str(Path(td) / ("d" * 110)))) if os.name == "nt" else Path(td) / ("d" * 110)
                shutil.rmtree(rm_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
