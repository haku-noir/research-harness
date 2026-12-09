"""harness/scripts/external_ai.py の単体テストおよびモック CLI 結合テスト。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "harness" / "scripts"))
import external_ai as eai  # noqa: E402


PROFILE_WITH_LAUNCH = """# プロフィール

## 使う AI

| AI（サービス） | 役（統括 / 作業 / レビュー） | 起動の既定（cli / manual） | 読み替えの場所 | 渡さないもの | 許可 |
|---|---|---|---|---|---|
| Claude Code | 統括・作業・レビュー | cli | なし | なし | 導入のとき |
| Codex CLI | 作業・レビュー | cli | `hub/codex.md` | なし | 2026-02-01 |
| Gemini CLI | レビュー | manual | `hub/gemini.md` | 文字起こし | 2026-02-02 |
"""

PROFILE_LEGACY = """# プロフィール

## 使う AI

| AI（サービス） | 役（統括 / 作業 / レビュー） | 読み替えの場所 | 渡さないもの | 許可 |
|---|---|---|---|---|
| Codex | レビュー | `hub/codex.md` | なし | 2026-02-01 |
"""


class TestExternalAI(unittest.TestCase):
    def _make_hub(self, td: str, profile_text: str) -> Path:
        hub = Path(td) / "hub"
        (hub / "hub").mkdir(parents=True)
        (hub / "hub" / "profile.md").write_text(profile_text, encoding="utf-8")
        return hub

    def test_profile_parsing_permissions_and_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            hub = self._make_hub(td, PROFILE_WITH_LAUNCH)

            p_codex_rev = eai.check_ai_permission(hub, "codex", "review")
            self.assertTrue(p_codex_rev["allowed"])
            self.assertEqual(p_codex_rev["launch_default"], "cli")

            p_codex_work = eai.check_ai_permission(hub, "codex", "work")
            self.assertTrue(p_codex_work["allowed"])

            # Gemini はレビューのみ許可（作業は未許可）で既定は manual
            p_gem_rev = eai.check_ai_permission(hub, "gemini", "review")
            self.assertTrue(p_gem_rev["allowed"])
            self.assertEqual(p_gem_rev["launch_default"], "manual")
            p_gem_work = eai.check_ai_permission(hub, "gemini", "work")
            self.assertFalse(p_gem_work["allowed"])
            self.assertIn("作業", p_gem_work["reason"])

            # Claude Code も統括を別 AI に任せた場合に作業・レビュー両方で利用可
            p_claude = eai.check_ai_permission(hub, "claude", "work")
            self.assertTrue(p_claude["allowed"])
            self.assertEqual(p_claude["launch_default"], "cli")

    def test_legacy_profile_without_launch_default_column(self):
        with tempfile.TemporaryDirectory() as td:
            hub = self._make_hub(td, PROFILE_LEGACY)
            p_codex = eai.check_ai_permission(hub, "codex", "review")
            self.assertTrue(p_codex["allowed"])
            self.assertEqual(p_codex["launch_default"], "")
            p_gemini = eai.check_ai_permission(hub, "gemini", "review")
            self.assertFalse(p_gemini["allowed"])
            self.assertIn("載っていません", p_gemini["reason"])

    def test_build_command_start_and_resume_all_three_clis(self):
        hub = Path("/tmp/research-hub")
        cwd = Path("/tmp/review-empty")

        c_start = eai.build_command("codex", cwd, hub, extra_args=["--model", "o3"], skip_git_check=True)
        self.assertEqual(c_start, ["codex", "exec", "-C", str(cwd), "--json", "--skip-git-repo-check", "--add-dir", str(hub), "--model", "o3", "-"])

        c_resume = eai.build_command("codex", cwd, hub, resume_id="0199a213-uuid", skip_git_check=False)
        self.assertEqual(c_resume, ["codex", "exec", "resume", "0199a213-uuid", "--json", "--add-dir", str(hub), "-"])

        g_start = eai.build_command("gemini", cwd, hub)
        self.assertEqual(g_start, ["gemini", "--output-format", "stream-json", "--include-directories", str(hub)])

        g_resume = eai.build_command("gemini", cwd, hub, resume_id="gem-sess-1")
        self.assertEqual(g_resume, ["gemini", "--resume", "gem-sess-1", "--output-format", "stream-json", "--include-directories", str(hub)])

        cl_start = eai.build_command("claude", cwd, hub)
        self.assertEqual(cl_start, ["claude", "-p", "--output-format", "json", "--add-dir", str(hub)])
        self.assertLess(cl_start.index("-p"), cl_start.index("--add-dir"))

        cl_resume = eai.build_command("claude", cwd, hub, resume_id="cl-sess-9")
        self.assertEqual(cl_resume, ["claude", "--resume", "cl-sess-9", "-p", "--output-format", "json", "--add-dir", str(hub)])

    def test_output_parsers_codex_gemini_claude(self):
        codex_out = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "0199-codex-thread"}),
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "reasoning", "text": "thinking"}}),
            json.dumps({"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "報告を書きました。"}}),
        ])
        sid, msg = eai.parse_output("codex", codex_out)
        self.assertEqual(sid, "0199-codex-thread")
        self.assertEqual(msg, "報告を書きました。")

        gemini_out = "\n".join([
            json.dumps({"type": "init", "session_id": "gem-uuid-42", "model": "gemini-2.5-pro"}),
            json.dumps({"type": "message", "role": "assistant", "content": "レビュー完了："}),
            json.dumps({"type": "message", "role": "assistant", "content": "指摘 2 件"}),
            json.dumps({"type": "result", "stats": {}}),
        ])
        sid, msg = eai.parse_output("gemini", gemini_out)
        self.assertEqual(sid, "gem-uuid-42")
        self.assertEqual(msg, "レビュー完了：指摘 2 件")

        claude_out = json.dumps({"type": "result", "session_id": "cl-uuid-99", "result": "実装完了しました。"})
        sid, msg = eai.parse_output("claude", claude_out)
        self.assertEqual(sid, "cl-uuid-99")
        self.assertEqual(msg, "実装完了しました。")

    def test_dry_run_blocks_unpermitted_and_warns_review_inside_hub(self):
        with tempfile.TemporaryDirectory() as td:
            hub = self._make_hub(td, PROFILE_WITH_LAUNCH)
            empty_dir = Path(td) / "review-empty"
            empty_dir.mkdir()

            # 未許可ロール（gemini に work）はブロック（returncode 2）
            blocked = eai.run_external_ai("gemini", "work", hub, empty_dir, "実装して", dry_run=True)
            self.assertFalse(blocked["ok"])
            self.assertTrue(blocked["blocked"])
            self.assertEqual(blocked["returncode"], 2)

            # レビューをハブの中で動かそうとしたら警告が出る
            in_hub_warn = eai.run_external_ai("codex", "review", hub, hub, "レビューして", dry_run=True)
            self.assertTrue(in_hub_warn["ok"])
            self.assertTrue(in_hub_warn["warnings"])

            # ハブ外の空フォルダなら警告なし
            ok = eai.run_external_ai("codex", "review", hub, empty_dir, "レビューして", dry_run=True)
            self.assertTrue(ok["ok"])
            self.assertEqual(ok["warnings"], [])

    def test_cli_end_to_end_with_mock_executable_and_prompt_file(self):
        """実際の subprocess 呼び出し（--prompt-file / --resume / JSON 抽出）をモック CLI で結合検証する。"""
        with tempfile.TemporaryDirectory() as td:
            hub = self._make_hub(td, PROFILE_WITH_LAUNCH)
            empty_dir = Path(td) / "review-empty"
            empty_dir.mkdir()
            prompt_file = Path(td) / "prompt.txt"
            prompt_file.write_text("複数行の指示\n研究者の言葉：「そのまま反映して」", encoding="utf-8")

            # モック CLI を Python スクリプト + OS 別ラッパーで用意（標準入力から複数行プロンプトを読む）
            mock_py = Path(td) / "mock_codex.py"
            mock_py.write_text(
                "import json, sys\n"
                "if hasattr(sys.stdin, 'reconfigure'): sys.stdin.reconfigure(encoding='utf-8')\n"
                "if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')\n"
                "args = sys.argv[1:]\n"
                "prompt = sys.stdin.read()\n"
                "is_resume = 'resume' in args\n"
                "tid = args[args.index('resume') + 1] if is_resume else 'mock-thread-777'\n"
                "print(json.dumps({'type': 'thread.started', 'thread_id': tid}))\n"
                "print(json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'echo:' + prompt}}))\n",
                encoding="utf-8",
            )
            if sys.platform == "win32":
                mock_bin = Path(td) / "mock_codex.cmd"
                mock_bin.write_text(f'@echo off\n"{sys.executable}" "{mock_py}" %*\n', encoding="utf-8")
            else:
                mock_bin = Path(td) / "mock_codex"
                mock_bin.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{mock_py}" "$@"\n', encoding="utf-8")
                mock_bin.chmod(0o755)

            # 初回起動（CLI エントリポイント経由）
            r1 = subprocess.run(
                [
                    sys.executable, "-X", "utf8", str(ROOT / "harness" / "scripts" / "external_ai.py"),
                    "--ai", "codex", "--role", "review",
                    "--hub", str(hub), "--cwd", str(empty_dir),
                    "--prompt-file", str(prompt_file),
                    "--cli-bin", str(mock_bin),
                    "--json",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            d1 = json.loads(r1.stdout)
            self.assertTrue(d1["ok"])
            self.assertEqual(d1["session_id"], "mock-thread-777")
            self.assertIn("そのまま反映して", d1["last_message"])

            # 再レビュー（--resume で同じ ID を渡す）
            r2 = subprocess.run(
                [
                    sys.executable, "-X", "utf8", str(ROOT / "harness" / "scripts" / "external_ai.py"),
                    "--ai", "codex", "--role", "review",
                    "--hub", str(hub), "--cwd", str(empty_dir),
                    "--resume", d1["session_id"],
                    "--prompt", "再レビューお願いします",
                    "--cli-bin", str(mock_bin),
                    "--json",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            d2 = json.loads(r2.stdout)
            self.assertTrue(d2["ok"])
            self.assertEqual(d2["mode"], "resume")
            self.assertEqual(d2["session_id"], "mock-thread-777")
            self.assertEqual(d2["last_message"], "echo:再レビューお願いします")


if __name__ == "__main__":
    unittest.main()
