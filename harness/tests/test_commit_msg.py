"""harness/hooks/commit-msg の結合テスト（sh 経由・実 git commit の両方で検証）。"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "harness" / "hooks" / "commit-msg"


def find_sh() -> str | None:
    cands = []
    if sh := shutil.which("sh"):
        cands.append(sh)
    if git := shutil.which("git"):
        p = Path(git).resolve()
        for cand in (p.parent.parent / "bin" / "sh.exe", p.parent.parent / "usr" / "bin" / "sh.exe"):
            if cand.exists():
                cands.append(str(cand))
    for cand in dict.fromkeys(cands):
        try:
            r = subprocess.run([cand, "-c", "true"], capture_output=True, timeout=5)
            if r.returncode == 0:
                return cand
        except OSError:
            continue
    return None


class TestCommitMsgHook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sh = find_sh()
        if shutil.which("git") is None or cls.sh is None:
            raise unittest.SkipTest("git または sh が見つからない")

    def run_hook(self, msg_text: str, session_id: str | None):
        with tempfile.TemporaryDirectory() as td:
            msg_file = Path(td) / "COMMIT_EDITMSG"
            msg_file.write_bytes(msg_text.encode("utf-8"))
            env = dict(os.environ)
            if session_id is None:
                env.pop("CLAUDE_CODE_SESSION_ID", None)
            else:
                env["CLAUDE_CODE_SESSION_ID"] = session_id
            r = subprocess.run(
                [self.sh, HOOK.as_posix(), msg_file.as_posix()],
                env=env,
                capture_output=True,
            )
            r.stdout = r.stdout.decode("utf-8", "replace")
            r.stderr = r.stderr.decode("utf-8", "replace")
            return r

    def test_matching_and_stale_session_id_and_short_id(self):
        cur = "f3e12c43-1111-4222-8333-444455556666"
        old = "e7d906d1-0000-4000-8000-000000000000"

        # 一致していれば通過（CRLF 改行でも通る）
        ok_msg = (
            "論旨を更新した\r\n\r\n"
            "- 理由：確認を反映\r\n"
            "- きっかけ：研究者の指示\r\n\r\n"
            "Hub-Agent: claude-code\r\n"
            f"Hub-Session: {cur}\r\n"
        )
        r = self.run_hook(ok_msg, cur)
        self.assertEqual(r.returncode, 0, r.stderr)

        # 自動要約前の古い ID を書き写したらブロックされる
        stale_msg = (
            "論旨を更新した\n\n"
            "Hub-Agent: claude-code\n"
            f"Hub-Session: {old}\n"
        )
        r2 = self.run_hook(stale_msg, cur)
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn(old, r2.stderr)
        self.assertIn(cur, r2.stderr)

        # 先頭 8 文字だけの省略も不一致としてブロック（session_archive.py は完全一致で紐づけるため）
        short_msg = (
            "論旨を更新した\n\n"
            "Hub-Agent: claude-code\n"
            "Hub-Session: f3e12c43\n"
        )
        r3 = self.run_hook(short_msg, cur)
        self.assertNotEqual(r3.returncode, 0)
        self.assertIn("一致しません", r3.stderr)

        # 本文中の箇条書きで過去の Hub-Session に触れても、正しいトレイラがあれば通る
        note_msg = (
            "片付けの注記を追加\n\n"
            "- 注：前のコミットは誤って Hub-Session: e7d906d1 を書いていた\n\n"
            "Hub-Agent: claude-code\n"
            f"Hub-Session: {cur}\n"
        )
        r4 = self.run_hook(note_msg, cur)
        self.assertEqual(r4.returncode, 0, r4.stderr)

    def test_chore_exception_missing_trailer_and_unset_env(self):
        cur = "f3e12c43-1111-4222-8333-444455556666"

        # chore(sessions): / chore(links): は Hub-Session 無しなら通過、付いていればブロック
        r_chore_ok = self.run_hook("chore(links): リンクを更新\n\nHub-Agent: claude-code\n", cur)
        self.assertEqual(r_chore_ok.returncode, 0, r_chore_ok.stderr)

        r_chore_ng = self.run_hook(f"chore(sessions): 要約を更新\n\nHub-Agent: claude-code\nHub-Session: {cur}\n", cur)
        self.assertNotEqual(r_chore_ng.returncode, 0)
        self.assertIn("付けない約束", r_chore_ng.stderr)

        # Claude の通常コミットで Hub-Session を書き忘れたらブロック
        r_missing = self.run_hook("実験記録を追加\n\nHub-Agent: claude-code\n", cur)
        self.assertNotEqual(r_missing.returncode, 0)
        self.assertIn(f"Hub-Session: {cur}", r_missing.stderr)

        # Hub-Agent の無い手動コミットや CLAUDE_CODE_SESSION_ID 未設定時は妨げない
        r_human = self.run_hook("人が手で直したメモ\n", cur)
        self.assertEqual(r_human.returncode, 0, r_human.stderr)

        r_unset = self.run_hook("他 AI のコミット\n\nHub-Agent: codex\nHub-Session: any-id\n", None)
        self.assertEqual(r_unset.returncode, 0, r_unset.stderr)

        # Hub-Session が 2 行あればブロック
        r_dup = self.run_hook(f"二重\n\nHub-Agent: claude-code\nHub-Session: {cur}\nHub-Session: {cur}\n", cur)
        self.assertNotEqual(r_dup.returncode, 0)
        self.assertIn("複数", r_dup.stderr)

    def test_real_git_commit_with_core_hooks_path(self):
        """実リポジトリで core.hooksPath に harness/hooks を設定し、古い ID が実際にコミット前に止まることを検証。"""
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "hub"
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath", (ROOT / "harness" / "hooks").as_posix()], check=True)
            (repo / "note.md").write_text("# test\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "note.md"], check=True)

            env = dict(os.environ)
            env["CLAUDE_CODE_SESSION_ID"] = "f3e12c43-1111-4222-8333-444455556666"

            # 古い ID でコミットを試みると失敗する
            bad = subprocess.run(
                [
                    "git", "-C", str(repo), "commit", "-m",
                    "更新\n\nHub-Agent: claude-code\nHub-Session: e7d906d1-0000-4000-8000-000000000000",
                ],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("一致しません", bad.stderr)

            # 正しい ID に直してコミットすると成功する
            good = subprocess.run(
                [
                    "git", "-C", str(repo), "commit", "-m",
                    "更新\n\nHub-Agent: claude-code\nHub-Session: f3e12c43-1111-4222-8333-444455556666",
                ],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(good.returncode, 0, good.stderr)


if __name__ == "__main__":
    unittest.main()
