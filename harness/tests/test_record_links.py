"""record_links.py の単体テストおよび結合テスト。"""
from __future__ import annotations

import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".claude" / "skills" / "harness-record-links" / "scripts" / "record_links.py"


def load_module():
    spec = importlib.util.spec_from_file_location("_test_record_links", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = keep
    return mod


class TestRecordLinks(unittest.TestCase):
    def setUp(self):
        self.rl = load_module()

    def test_bare_path_exists_japanese_bug_regression(self):
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            (hub / "records" / "meetings" / "2026-01-15_ゼミ").mkdir(parents=True)
            (hub / "records" / "meetings" / "2026-01-15_相談 #2").mkdir(parents=True)
            (hub / "records" / "history").mkdir(parents=True)
            (hub / "records" / "history" / "2026-01-01_経緯.md").write_text("# 経緯\n", encoding="utf-8")

            self.rl.HUB = hub
            # 実在するパス
            self.assertTrue(self.rl.bare_path_exists("records/history/2026-01-01_経緯.md"))
            self.assertTrue(self.rl.bare_path_exists("records/meetings/2026-01-15_ゼミ"))
            # 実在フォルダの後ろにひらがな・全角括弧の説明が続く表現
            self.assertTrue(self.rl.bare_path_exists("records/meetings/（未作成）"))
            self.assertTrue(self.rl.bare_path_exists("records/meetings/の記録"))
            self.assertTrue(self.rl.bare_path_exists("records/meetings/2026-01-15_ゼミ/の結果"))
            # 名前の中の空白・# で切れたパス
            self.assertTrue(self.rl.bare_path_exists("records/meetings/2026-01-15_相談"))

            # 回帰テスト：存在しない日本語始まりのファイル・フォルダは False（切れたリンクとして検出される）
            self.assertFalse(self.rl.bare_path_exists("records/history/存在しない記録.md"))
            self.assertFalse(self.rl.bare_path_exists("records/meetings/存在しない相談/README.md"))
            self.assertFalse(self.rl.bare_path_exists("records/meetings/存在しない相談"))

    def test_collect_nodes_strict_session_filename(self):
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            for d in ("chats", "records/meetings", "records/experiments", "records/sessions", "records/history", "hub/briefs", "hub/reports", "papers"):
                (hub / d).mkdir(parents=True)
            (hub / "records/sessions/2026-01-10_1a2b3c4d.md").write_text("# 会話の要約：ok\n", encoding="utf-8")
            (hub / "records/sessions/2026-01-10_memo.md").write_text("# 雑記\n", encoding="utf-8")
            (hub / "records/sessions/2026-01-10_1A2B3C4D.md").write_text("# 大文字\n", encoding="utf-8")

            self.rl.HUB = hub
            nodes = self.rl.collect_nodes()
            self.assertIn("records/sessions/2026-01-10_1a2b3c4d.md", nodes)
            self.assertEqual(
                nodes["records/sessions/2026-01-10_1a2b3c4d.md"]["keys"],
                ["2026-01-10_1a2b3c4d.md", "1a2b3c4d"],
            )
            self.assertNotIn("records/sessions/2026-01-10_memo.md", nodes)
            self.assertNotIn("records/sessions/2026-01-10_1A2B3C4D.md", nodes)

    def test_find_block_valid_broken_and_conflict(self):
        rl = self.rl
        valid = f"# 題\n\n{rl.HEAD}\n\n{rl.START}\n- 相談：[a](a.md)\n{rl.END}\n"
        self.assertIsInstance(rl.find_block(valid), tuple)

        # 囲み内に人が書き足したら broken
        tampered = f"# 題\n\n{rl.HEAD}\n\n{rl.START}\n- 相談：[a](a.md)\n勝手な追記\n{rl.END}\n"
        self.assertEqual(rl.find_block(tampered), "broken")

        # 囲み内に組のそろった git 衝突マーカーだけなら許容（作り直せる）
        conflict_ok = (
            f"# 題\n\n{rl.HEAD}\n\n{rl.START}\n"
            "<<<<<<< HEAD\n- 相談：[a](a.md)\n=======\n- 相談：[b](b.md)\n>>>>>>> origin/main\n"
            f"{rl.END}\n"
        )
        self.assertIsInstance(rl.find_block(conflict_ok), tuple)

        # 囲み内に崩れた git 衝突マーカーなら broken
        conflict_bad = (
            f"# 題\n\n{rl.HEAD}\n\n{rl.START}\n"
            "<<<<<<< HEAD\n- 相談：[a](a.md)\n"
            f"{rl.END}\n"
        )
        self.assertEqual(rl.find_block(conflict_bad), "broken")

        # コードブロック内の例は囲みとみなさない
        in_code = f"# 題\n\n```md\n{rl.HEAD}\n\n{rl.START}\n- （まだ無い）\n{rl.END}\n```\n"
        self.assertIsNone(rl.find_block(in_code))

    def test_end_to_end_link_generation_and_check(self):
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            subprocess.run(["git", "init", "-q", str(hub)], check=True)
            for d in ("hub/briefs", "hub/reports", "chats", "records/meetings/2026-01-15_初回",
                      "records/experiments/exp-pilot", "records/sessions", "records/history", "papers/p1"):
                (hub / d).mkdir(parents=True)
            (hub / "chats/相談A.md").write_text("# 相談A\n\n- 相談の記録：`records/meetings/2026-01-15_初回/`\n", encoding="utf-8")
            (hub / "chats/独り言.md").write_text("# 独り言\n\n- 相談の記録：なし\n", encoding="utf-8")
            (hub / "chats/未接続.md").write_text("# 未接続\n", encoding="utf-8")
            (hub / "records/meetings/2026-01-15_初回/README.md").write_text(
                "# 相談：2026-01-15 初回\n\n## 関連\n- 文字起こし：[相談A](../../../chats/相談A.md)\n"
                "- 実験：[exp-pilot](../../experiments/exp-pilot/README.md)\n",
                encoding="utf-8",
            )
            (hub / "records/experiments/exp-pilot/README.md").write_text(
                "# 実験：exp-pilot 予備\n\n## 関連\n- 壊れ：records/history/存在しない記録.md\n",
                encoding="utf-8",
            )
            # スクリプト本体は HUB 配下に配置されている前提のため、harness と .claude を参照する代わりにモジュール変数を差し替え
            rl = self.rl
            rl.HUB = hub
            rl.LOCK = hub / ".git" / "hub-scripts.lock"
            rl._LOCK.path = rl.LOCK
            rl.unreadable.clear()
            rl.unwritable.clear()
            rl._texts.clear()
            rl._analyzed.clear()
            rl._resolved.clear()
            rl._exists.clear()
            rl._relpaths.clear()

            orig_argv = sys.argv
            try:
                sys.argv = ["record_links.py"]
                with redirect_stdout(io.StringIO()):
                    rl.main()
            finally:
                sys.argv = orig_argv

            links_md = (hub / "records/links.md").read_text(encoding="utf-8")
            self.assertIn("records/history/存在しない記録.md", links_md)
            self.assertIn("未接続", links_md)
            self.assertNotIn("独り言](", links_md.split("## 相談の記録につながっていない文字起こし")[-1].split("## ")[0])
            exp_md = (hub / "records/experiments/exp-pilot/README.md").read_text(encoding="utf-8")
            self.assertIn("2026-01-15_初回", exp_md)
            self.assertTrue((hub / "chats/README.md").exists())

    def test_check_workstreams_sync(self):
        rl = self.rl
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            (hub / "hub").mkdir(parents=True)
            # 一致しているケース（導入の imp-chats は state.md に無くてよい）
            (hub / "hub" / "workstreams.md").write_text(
                "# 作業の一覧\n\n"
                "| id | 種類 | 目的 | 場所 | 担う AI | セッション | 状態 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| imp-chats | 導入 | 取り込み | - | Claude Code | - | 準備 |\n"
                "| `impl-pilot` | 実装 | 予備実験 | /repo | Claude Code | s1 | 進行 |\n",
                encoding="utf-8",
            )
            (hub / "hub" / "state.md").write_text(
                "# 現在地\n\n## 進行中の作業\n\n"
                "| id | 種類 | 目的 | 状態 |\n"
                "|---|---|---|---|\n"
                "| impl-pilot | 実装 | 予備実験 | 進行 |\n",
                encoding="utf-8",
            )
            self.assertEqual(rl.check_workstreams_sync(hub), [])

            # 食い違いケース：片方欠け・余分・状態ずれ
            (hub / "hub" / "workstreams.md").write_text(
                "# 作業の一覧\n\n"
                "| id | 種類 | 目的 | 場所 | 担う AI | セッション | 状態 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| impl-pilot | 実装 | 予備実験 | /repo | Claude Code | s1 | 研究者待ち |\n"
                "| ana-pilot | 解析 | 図作成 | /repo | Claude Code | s2 | 進行 |\n",
                encoding="utf-8",
            )
            (hub / "hub" / "state.md").write_text(
                "# 現在地\n\n## 進行中の作業\n\n"
                "| id | 種類 | 目的 | 状態 |\n"
                "|---|---|---|---|\n"
                "| impl-pilot | 実装 | 予備実験 | 進行 |\n"
                "| arg-old | 論旨 | 旧改訂 | 進行 |\n",
                encoding="utf-8",
            )
            diffs = rl.check_workstreams_sync(hub)
            self.assertEqual(len(diffs), 3)
            joined = "\n".join(diffs)
            self.assertIn("`ana-pilot`", joined)
            self.assertIn("`arg-old`", joined)
            self.assertIn("`impl-pilot`", joined)
            self.assertIn("研究者待ち", joined)

    def test_check_workstreams_sync_placeholders_and_formatting(self):
        rl = self.rl
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            (hub / "hub").mkdir(parents=True)
            # 片方に空行プレースホルダ（「（なし）」「—」）、もう片方が空表でも食い違いにならない
            (hub / "hub" / "workstreams.md").write_text(
                "# 作業の一覧\n\n"
                "| id | 種類 | 目的 | 場所 | 担う AI | セッション | 状態 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| （なし） | — | — | — | — | — | — |\n",
                encoding="utf-8",
            )
            (hub / "hub" / "state.md").write_text(
                "# 現在地\n\n## 進行中の作業\n\n"
                "| id | 種類 | 目的 | 状態 |\n"
                "|---|---|---|---|\n",
                encoding="utf-8",
            )
            self.assertEqual(rl.check_workstreams_sync(hub), [])

            # 太字・コード装飾のゆれがあっても一致とみなす
            (hub / "hub" / "workstreams.md").write_text(
                "# 作業の一覧\n\n"
                "| id | 種類 | 目的 | 場所 | 担う AI | セッション | 状態 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| **impl-pilot** | 実装 | 予備実験 | /repo | Claude Code | s1 | `進行` |\n",
                encoding="utf-8",
            )
            (hub / "hub" / "state.md").write_text(
                "# 現在地\n\n## 進行中の作業\n\n"
                "| id | 種類 | 目的 | 状態 |\n"
                "|---|---|---|---|\n"
                "| `impl-pilot` | 実装 | 予備実験 | **進行** |\n",
                encoding="utf-8",
            )
            self.assertEqual(rl.check_workstreams_sync(hub), [])

    def test_percent_hash_encoding_and_anchor_validation(self):
        rl = self.rl
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            subprocess.run(["git", "init", "-q", str(hub)], check=True)
            for d in ("hub/briefs", "hub/reports", "chats", "records/meetings/2026-01-20_相談",
                      "records/experiments", "records/sessions", "records/history", "papers"):
                (hub / d).mkdir(parents=True)
            (hub / "chats/メモ#2 100%.md").write_text("# メモ\n", encoding="utf-8")
            (hub / "records/sessions/2026-01-20_deadbeef.md").write_text(
                "# 会話の要約：確認\n\n## 決まったこと\n"
                '<a id="d-20260120-120000"></a>\n- 決定A\n',
                encoding="utf-8",
            )
            (hub / "records/meetings/2026-01-20_相談/README.md").write_text(
                "# 相談：2026-01-20 相談\n\n## 関連\n"
                "- 文字起こし：[メモ](<../../../chats/メモ%232 100%25.md>)\n"
                "- 会話 OK：[deadbeef](../../sessions/2026-01-20_deadbeef.md#d-20260120-120000)\n"
                "- 会話 見出し：[deadbeef](../../sessions/2026-01-20_deadbeef.md#決まったこと)\n"
                "- 会話 NG：[deadbeef](../../sessions/2026-01-20_deadbeef.md#d-20260120-999999)\n",
                encoding="utf-8",
            )

            rl.HUB = hub
            rl.LOCK = hub / ".git" / "hub-scripts.lock"
            rl._LOCK.path = rl.LOCK
            for col in (rl.unreadable, rl.unwritable, rl._texts, rl._analyzed, rl._resolved, rl._exists, rl._relpaths):
                col.clear()

            orig_argv = sys.argv
            try:
                sys.argv = ["record_links.py"]
                with redirect_stdout(io.StringIO()):
                    rl.main()
            finally:
                sys.argv = orig_argv

            links_md = (hub / "records/links.md").read_text(encoding="utf-8")
            broken_sec = links_md.split("## 切れたリンク", 1)[1].split("\n## ", 1)[0]
            # %23・%25 のファイルは切れたリンクにならず、chats/README.md の生成リンクもエスケープされる
            self.assertNotIn("メモ", broken_sec)
            self.assertIn("メモ%232 100%25.md", (hub / "chats/README.md").read_text(encoding="utf-8"))
            # 存在する d- 印と見出しアンカーは切れたリンクに入らず、存在しない d- 印だけ切れたリンクになる
            self.assertNotIn("d-20260120-120000", broken_sec)
            self.assertNotIn("#決まったこと", broken_sec)
            self.assertIn("d-20260120-999999", broken_sec)
            self.assertIn("印が無い", broken_sec)

    def test_ignored_by_git_with_crlf_gitignore(self):
        rl = self.rl
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            subprocess.run(["git", "init", "-q", str(hub)], check=True)
            # CRLF 改行と空行を含む .gitignore
            (hub / ".gitignore").write_bytes(b"papers/*/export/\r\n\r\nchats/raw/\r\n")
            rl.HUB = hub
            rl._resolved.clear()
            ignored = rl.ignored_by_git([
                hub / "papers/p1/export/review.pdf",
                hub / "records/history/missing.md",
            ])
            self.assertIn("papers/p1/export/review.pdf", ignored)
            self.assertNotIn("records/history/missing.md", ignored)

    def test_collect_nodes_windows_long_path(self):
        import os
        import shutil

        rl = self.rl
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td) / "h"
            # Linux の /tmp/tmpXXXXXXXX でも全パス長が 260 字を超え、かつ各フォルダ名は 255 字未満に収める
            deep_dir = hub / "papers" / ("p" * 100) / ("q" * 100) / ("r" * 60)
            target = deep_dir / "argument.md"
            self.assertGreater(len(str(target)), 260)
            try:
                rl.fs_path(deep_dir).mkdir(parents=True, exist_ok=True)
                with open(rl.fs_path(target), "w", encoding="utf-8") as fh:
                    fh.write("# 論旨\n")
                rl.HUB = hub
                nodes = rl.collect_nodes()
                expected_rel = f"papers/{'p' * 100}/{'q' * 100}/{'r' * 60}/argument.md"
                self.assertIn(expected_rel, nodes)
            finally:
                rm_t = Path("\\\\?\\" + os.path.abspath(str(hub))) if os.name == "nt" else hub
                shutil.rmtree(rm_t, ignore_errors=True)

    def test_check_strict_exit_code(self):
        rl = self.rl
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            subprocess.run(["git", "init", "-q", str(hub)], check=True)
            for d in ("hub/briefs", "hub/reports", "chats", "records/meetings",
                      "records/experiments", "records/sessions", "records/history", "papers"):
                (hub / d).mkdir(parents=True)
            (hub / "chats/独り言.md").write_text("# 独り言\n\n- 相談の記録：なし\n", encoding="utf-8")

            rl.HUB = hub
            rl.LOCK = hub / ".git" / "hub-scripts.lock"
            rl._LOCK.path = rl.LOCK
            for col in (rl.unreadable, rl.unwritable, rl._texts, rl._analyzed, rl._resolved, rl._exists, rl._relpaths):
                col.clear()

            orig_argv = sys.argv
            try:
                # 異常なし：--check --strict は終了コード 0（例外なし）
                sys.argv = ["record_links.py", "--check", "--strict"]
                with redirect_stdout(io.StringIO()):
                    rl.main()

                # 未接続文字起こしを追加：--check --strict は SystemExit(1)
                (hub / "chats/未接続.md").write_text("# 未接続\n", encoding="utf-8")
                for col in (rl.unreadable, rl.unwritable, rl._texts, rl._analyzed, rl._resolved, rl._exists, rl._relpaths):
                    col.clear()
                with redirect_stdout(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        rl.main()
                self.assertEqual(cm.exception.code, 1)
            finally:
                sys.argv = orig_argv


if __name__ == "__main__":
    unittest.main()
