"""claude_history.py の単体テスト。"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".claude" / "skills" / "harness-progress-timeline" / "scripts" / "claude_history.py"


def load_module():
    spec = importlib.util.spec_from_file_location("_test_claude_history", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = keep
    return mod


class TestClaudeHistory(unittest.TestCase):
    def setUp(self):
        self.ch = load_module()

    def test_clean_and_user_text_filtering(self):
        ch = self.ch
        self.assertEqual(ch.clean("<system-reminder>x</system-reminder>本文です"), "本文です")
        # 引数ありスラッシュコマンドは残し、引数なしは落とす
        self.assertEqual(
            ch.clean("<command-name>/dispatch</command-name><command-args>実装を進める</command-args>"),
            "/dispatch 実装を進める",
        )
        self.assertEqual(ch.clean("<command-name>/exit</command-name><command-args></command-args>"), "")
        # host_synthetic と sidechain は除外
        self.assertEqual(
            ch.user_text({"type": "user", "turnOrigin": "host_synthetic", "message": {"content": "起動文"}}),
            "",
        )
        self.assertEqual(
            ch.user_text({"type": "user", "isSidechain": True, "message": {"content": "sub"}}),
            "",
        )
        self.assertEqual(
            ch.user_text({"type": "user", "message": {"content": "通常の依頼"}}),
            "通常の依頼",
        )

    def test_scan_deduplicates_queued_and_forks(self):
        ch = self.ch
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            s1 = "aaaaaaaa-0000-0000-0000-000000000001"
            s2 = "bbbbbbbb-0000-0000-0000-000000000002"
            f1 = d / f"{s1}.jsonl"
            f2 = d / f"{s2}.jsonl"
            f1.write_text("\n".join([
                json.dumps({
                    "type": "attachment", "uuid": "q1", "sessionId": s1,
                    "timestamp": "2026-03-10T01:00:00Z",
                    "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": "続けてください"},
                }),
                json.dumps({
                    "type": "user", "uuid": "u1", "sessionId": s1,
                    "timestamp": "2026-03-10T01:00:30Z",
                    "message": {"content": "続けてください"},
                }),
            ]) + "\n", encoding="utf-8")
            f2.write_text("\n".join([
                json.dumps({
                    "type": "user", "uuid": "u1", "sessionId": s1,
                    "timestamp": "2026-03-10T01:00:30Z",
                    "message": {"content": "続けてください"},
                }),
                json.dumps({
                    "type": "user", "uuid": "u2", "sessionId": s2,
                    "timestamp": "2026-03-10T01:05:00Z",
                    "message": {"content": "分岐後の依頼"},
                }),
            ]) + "\n", encoding="utf-8")

            rows = ch.scan([f1, f2])
            texts = [r[3] for r in rows]
            self.assertEqual(texts, ["続けてください", "分岐後の依頼"])
            self.assertEqual(rows[0][1], s1[:8])
            self.assertEqual(rows[1][1], s2[:8])

    def test_windows_long_path_over_260_chars(self):
        """Windows の MAX_PATH (260 字) を超える会話ファイルでも --list と scan が止まらないこと。"""
        import io
        import shutil
        from contextlib import redirect_stdout

        ch = self.ch
        with tempfile.TemporaryDirectory() as td:
            # Linux の /tmp/tmpXXXXXXXX（約 16 字）でも全パス長が 260 字を超え、かつ単一フォルダ名は 255 字未満に収める
            base = Path(td) / ("b" * 30)
            long_folder = base / ("C--Users-test-" + ("segment-" * 22) + "end")
            sid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            jf = long_folder / f"{sid}.jsonl"
            self.assertGreater(len(str(jf)), 260)
            cwd_str = str(base / "proj")
            try:
                ch.fs_path(long_folder).mkdir(parents=True, exist_ok=True)
                with open(ch.fs_path(jf), "w", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "user", "uuid": "u-long-1", "sessionId": sid,
                        "cwd": cwd_str, "timestamp": "2026-03-10T01:00:00Z",
                        "message": {"content": "260字超のパスにある会話です"},
                    }) + "\n")

                buf = io.StringIO()
                with redirect_stdout(buf):
                    ch.cmd_list(base)
                out = buf.getvalue()
                self.assertIn(long_folder.name, out)
                self.assertIn("会話 1", out)
                self.assertIn(cwd_str, out)

                rows = ch.scan([jf])
                self.assertEqual([r[3] for r in rows], ["260字超のパスにある会話です"])
            finally:
                shutil.rmtree(ch.fs_path(long_folder), ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
