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

    def test_literature_index_links_and_key_checks(self):
        rl = self.rl
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            subprocess.run(["git", "init", "-q", str(hub)], check=True)
            (hub / ".gitignore").write_text("/literature/*\n!/literature/README.md\n!/literature/index.md\n", encoding="utf-8")
            for d in ("hub/briefs", "hub/reports", "chats", "records/meetings/2026-01-15_ゼミ",
                      "records/experiments", "records/sessions", "records/history", "papers/p1", "literature"):
                (hub / d).mkdir(parents=True)

            (hub / "records/meetings/2026-01-15_ゼミ/README.md").write_text(
                "# 相談：2026-01-15 ゼミ\n\n対照条件の先行研究を調べることになった。\n",
                encoding="utf-8",
            )
            (hub / "hub/reports/lit-eval.md").write_text(
                "# 報告：lit-eval\n\n## 2026-02-01 10:00 文献調査\n"
                "- やったこと：author2024 を調査した。\n"
                "- 関連：[literature/index.md](../../literature/index.md)（追加：author2024）、"
                "[2026-01-15_ゼミ](../../records/meetings/2026-01-15_ゼミ/README.md)\n",
                encoding="utf-8",
            )
            (hub / "papers/p1/argument.md").write_text(
                "# 論旨：テスト\n\n## 9. 文献の使い方\n"
                "一覧：[literature/index.md](../../literature/index.md)\n\n"
                "| キー | 文献 | 論旨のどこで |\n|---|---|---|\n| author2024 | Author 2024 | 2.2 |\n",
                encoding="utf-8",
            )
            (hub / "literature/index.md").write_text(
                "# 文献の一覧\n\n"
                "<!--\n"
                "| author2024 | 例（コメント内は重複やリンクとして読まれない） | 論文 | - | 原文 | - | 例 | 2026-01-01 | [broken](../hub/reports/nope.md) |\n"
                "-->\n\n"
                "| キー | 書誌（著者 年, 題, 媒体） | 種類 | DOI・URL | 入手 | 手元の写し（git の外） | 話題 | 追加日 | 獲得の経緯・理由（リンク） |\n"
                "|---|---|---|---|---|---|---|---|---|\n"
                "| author2024 | Author et al. 2024, Title, Conf | 論文 | https://doi.org/10.1/x | 原文 | [pdf](eval/sources/author2024.pdf) | 評価 | 2026-02-01 | 対照条件の裏付け（[lit-eval](../hub/reports/lit-eval.md)／[2026-01-15_ゼミ](../records/meetings/2026-01-15_ゼミ/README.md)） |\n",
                encoding="utf-8",
            )

            rl.HUB = hub
            rl.LOCK = hub / ".git" / "hub-scripts.lock"
            rl._LOCK.path = rl.LOCK
            for col in (rl.unreadable, rl.unwritable, rl._texts, rl._analyzed, rl._resolved, rl._exists, rl._relpaths):
                col.clear()

            orig_argv = sys.argv
            try:
                # 正常系：双方向リンクが生成され、git 外の PDF リンクは切れず、コメント内の例も無視される
                sys.argv = ["record_links.py", "--strict"]
                with redirect_stdout(io.StringIO()):
                    rl.main()

                links_md = (hub / "records/links.md").read_text(encoding="utf-8")
                self.assertIn("## 文献", links_md)
                self.assertIn("### [literature/index.md](../literature/index.md)", links_md)
                self.assertNotIn("## 切れたリンク", links_md)
                self.assertNotIn("## 文献キーの重複・未記入", links_md)

                # 相談の記録の末尾に「文献：literature/index.md（#author2024）」の逆リンクが入る
                meeting_md = (hub / "records/meetings/2026-01-15_ゼミ/README.md").read_text(encoding="utf-8")
                self.assertIn("- 文献：[literature/index.md](../../../literature/index.md)（#author2024）", meeting_md)

                # literature/index.md の末尾に、参照している報告・論旨の逆リンクが文献キー付きで入る
                lit_md = (hub / "literature/index.md").read_text(encoding="utf-8")
                self.assertIn("<!-- links:start", lit_md)
                self.assertIn("reports/lit-eval", lit_md)
                self.assertIn("papers/p1/argument.md)（#author2024）", lit_md)

                # 重複キー（大文字小文字違い）と未記入キーを検出し、--check --strict が終了コード 1 で終わる
                (hub / "literature/index.md").write_text(
                    "# 文献の一覧\n\n"
                    "| キー | 書誌 | 種類 | DOI・URL | 入手 | 手元の写し | 話題 | 追加日 | 獲得の経緯・理由（リンク） |\n"
                    "|---|---|---|---|---|---|---|---|---|\n"
                    "| author2024 | Author 2024 | 論文 | - | 原文 | - | 評価 | 2026-02-01 | [lit-eval](../hub/reports/lit-eval.md) |\n"
                    "| Author2024 | Author 2024b | 論文 | - | 原文 | - | 評価 | 2026-02-02 | [missing](../hub/reports/missing.md) |\n"
                    "|  | Sample 2025 | 論文 | - | 原文 | - | 評価 | 2026-02-03 | - |\n",
                    encoding="utf-8",
                )
                issues = rl.check_literature_keys(hub)
                self.assertEqual(len(issues), 2)
                self.assertIn("Author2024", issues[0])
                self.assertIn("未記入", issues[1])

                for col in (rl.unreadable, rl.unwritable, rl._texts, rl._analyzed, rl._resolved, rl._exists, rl._relpaths):
                    col.clear()
                sys.argv = ["record_links.py", "--check", "--strict"]
                buf = io.StringIO()
                with redirect_stdout(buf):
                    with self.assertRaises(SystemExit) as cm:
                        rl.main()
                self.assertEqual(cm.exception.code, 1)
                out = buf.getvalue()
                self.assertIn("文献キーの重複・未記入：2", out)
                self.assertIn("missing.md", out)

                # 後方互換：「キー」列が無い旧形式の表ではキー検査は何も出さない
                (hub / "literature/index.md").write_text(
                    "# 文献の一覧\n\n"
                    "| 書誌（著者 年, 題, 媒体） | 種類 | DOI・URL | 入手 | 手元の写し（git の外） | 話題 |\n"
                    "|---|---|---|---|---|---|\n"
                    "| Author 2024 | 論文 | - | 原文 | - | 評価 |\n",
                    encoding="utf-8",
                )
                self.assertEqual(rl.check_literature_keys(hub), [])
            finally:
                sys.argv = orig_argv

    def test_seminar_slide_literature_meeting_transcript_chain(self):
        """調べた論文 → スライド → ゼミ発表の記録 → 文字起こし の一連のリンクと文献キー検証。"""
        rl = self.rl
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            subprocess.run(["git", "init", "-q", str(hub)], check=True)
            for d in ("hub/briefs", "hub/reports", "chats",
                      "records/meetings/2026-02-10_輪講ゼミ",
                      "slides/2026-02-10_輪講ゼミ",
                      "records/experiments", "records/sessions", "records/history", "papers/p1", "literature"):
                (hub / d).mkdir(parents=True)

            # 同じ日付・題のフォルダが slides/ と records/meetings/ の両方にあっても衝突しないこと
            (hub / "chats/輪講ゼミ_20260210.md").write_text("# 輪講ゼミ 2026-02-10\n", encoding="utf-8")
            (hub / "literature/index.md").write_text(
                "# 文献の一覧\n\n"
                "| キー | 書誌 | 種類 | DOI・URL | 入手 | 手元の写し | 話題 | 追加日 | 獲得の経緯・理由（リンク） |\n"
                "|---|---|---|---|---|---|---|---|---|\n"
                "| author2024 | Author 2024 | 論文 | - | 原文 | - | 評価 | 2026-02-01 | 輪講で紹介（[slides/2026-02-10_輪講ゼミ](../slides/2026-02-10_輪講ゼミ/README.md)） |\n"
                "| author2024a | Author 2024a | 論文 | - | 原文 | - | 評価 | 2026-02-02 | 追加比較 |\n",
                encoding="utf-8",
            )
            (hub / "slides/2026-02-10_輪講ゼミ/README.md").write_text(
                "# 発表：2026-02-10 輪講ゼミ\n\n"
                "## 扱った文献\n\n| キー | 文献 | 位置づけ |\n|---|---|---|\n| author2024 | Author 2024 | 主紹介 |\n\n"
                "## 関連\n"
                "- 相談・ゼミ：[2026-02-10_輪講ゼミ](../../records/meetings/2026-02-10_輪講ゼミ/README.md)\n"
                "- 文字起こし：[輪講ゼミ_20260210](../../chats/輪講ゼミ_20260210.md)\n"
                "- 文献：[author2024](../../literature/index.md#author2024)\n",
                encoding="utf-8",
            )
            (hub / "records/meetings/2026-02-10_輪講ゼミ/README.md").write_text(
                "# 相談：2026-02-10 輪講ゼミ\n\n"
                "## 指導教員の反応・レビュー\n- author2024 の条件設定について議論。\n\n"
                "## 関連\n"
                "- 文字起こし：[輪講ゼミ_20260210](../../../chats/輪講ゼミ_20260210.md)\n"
                "- 発表：[slides/2026-02-10_輪講ゼミ](../../../slides/2026-02-10_輪講ゼミ/README.md)\n",
                encoding="utf-8",
            )
            # author2024a だけを書いた論旨は author2024 を誤検出しなこと
            (hub / "papers/p1/argument.md").write_text(
                "# 論旨：v1\n\n## 9. 文献の使い方\n| キー | 文献 |\n|---|---|\n| author2024a | Author 2024a |\n",
                encoding="utf-8",
            )

            rl.HUB = hub
            rl.LOCK = hub / ".git" / "hub-scripts.lock"
            rl._LOCK.path = rl.LOCK
            for col in (rl.unreadable, rl.unwritable, rl._texts, rl._analyzed, rl._resolved, rl._exists, rl._relpaths):
                col.clear()

            orig_argv = sys.argv
            try:
                sys.argv = ["record_links.py", "--strict"]
                with redirect_stdout(io.StringIO()):
                    rl.main()

                # スライドの末尾に相談と文献（#author2024）の逆リンクが入る
                slide_md = (hub / "slides/2026-02-10_輪講ゼミ/README.md").read_text(encoding="utf-8")
                self.assertIn("- 相談：[2026-02-10_輪講ゼミ](../../records/meetings/2026-02-10_輪講ゼミ/README.md)", slide_md)
                self.assertIn("- 文献：[literature/index.md](../../literature/index.md)（#author2024）", slide_md)

                # ゼミ相談の末尾に発表の逆リンクが入る
                meeting_md = (hub / "records/meetings/2026-02-10_輪講ゼミ/README.md").read_text(encoding="utf-8")
                self.assertIn("- 発表：[2026-02-10_輪講ゼミ](../../../slides/2026-02-10_輪講ゼミ/README.md)", meeting_md)

                # 文字起こし一覧に相談と発表の両方が載る
                chats_md = (hub / "chats/README.md").read_text(encoding="utf-8")
                self.assertIn("相談：[2026-02-10_輪講ゼミ]", chats_md)
                self.assertIn("発表：[2026-02-10_輪講ゼミ]", chats_md)

                # 文献一覧の末尾に、相談・発表（#author2024）と論旨（#author2024a のみ）が正しく付く
                lit_md = (hub / "literature/index.md").read_text(encoding="utf-8")
                self.assertIn("2026-02-10_輪講ゼミ](../records/meetings/2026-02-10_輪講ゼミ/README.md)（#author2024）", lit_md)
                self.assertIn("2026-02-10_輪講ゼミ](../slides/2026-02-10_輪講ゼミ/README.md)（#author2024）", lit_md)
                self.assertIn("papers/p1/argument.md](../papers/p1/argument.md)（#author2024a）", lit_md)

                # 存在しない文献キーへの明示リンク #author2099 は切れたリンク（文献キーが無い）として検出される
                (hub / "slides/2026-02-10_輪講ゼミ/README.md").write_text(
                    "# 発表：2026-02-10 輪講ゼミ\n\n"
                    "- 壊れ：[author2099](../../literature/index.md#author2099)\n",
                    encoding="utf-8",
                )
                for col in (rl.unreadable, rl.unwritable, rl._texts, rl._analyzed, rl._resolved, rl._exists, rl._relpaths):
                    col.clear()
                sys.argv = ["record_links.py", "--check", "--strict"]
                buf = io.StringIO()
                with redirect_stdout(buf):
                    with self.assertRaises(SystemExit) as cm:
                        rl.main()
                self.assertEqual(cm.exception.code, 1)
                self.assertIn("literature/index.md#author2099", buf.getvalue())
                self.assertIn("文献キーが無い", buf.getvalue())
            finally:
                sys.argv = orig_argv


if __name__ == "__main__":
    unittest.main()
