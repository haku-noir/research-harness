"""harness/hooks/pre-push の結合テスト（sh 経由でフック本体を実リポジトリに対して検証）。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "harness" / "hooks" / "pre-push"
ZERO = "0" * 40


def find_sh() -> str | None:
    cands = []
    if sh := shutil.which("sh"):
        cands.append(sh)
    if git := shutil.which("git"):
        # Git for Windows では git.exe の近くに bin/sh.exe や usr/bin/sh.exe がある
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


def run_git(repo: Path, *args: str):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )


class TestPrePushHook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sh = find_sh()
        if shutil.which("git") is None or cls.sh is None:
            raise unittest.SkipTest("git または sh が見つからない")

    def run_hook(self, repo: Path, remote: str, url: str, stdin: str = ""):
        # git がフックに渡す標準入力は LF 区切りなので、Windows で CRLF 化されないよう bytes で渡す
        r = subprocess.run(
            [self.sh, HOOK.as_posix(), remote, url],
            cwd=str(repo), input=stdin.encode("utf-8"),
            capture_output=True,
        )
        r.stdout = r.stdout.decode("utf-8", "replace")
        r.stderr = r.stderr.decode("utf-8", "replace")
        return r

    def _init_hub(self, base: Path):
        hub = base / "hub"
        run_git(base, "init", "-q", "-b", "main", str(hub))
        run_git(hub, "config", "user.name", "Test")
        run_git(hub, "config", "user.email", "test@example.com")
        run_git(hub, "remote", "add", "template", "https://github.com/haku-noir/research-harness.git")
        run_git(hub, "remote", "set-url", "--push", "template", "no-push-to-template")
        run_git(hub, "remote", "add", "origin", "https://github.com/example/private-hub.git")
        (hub / "a.txt").write_text("v1\n", encoding="utf-8")
        run_git(hub, "add", "a.txt")
        run_git(hub, "commit", "-q", "-m", "init")
        sha1 = run_git(hub, "rev-parse", "HEAD").stdout.strip()
        (hub / "a.txt").write_text("v2\n", encoding="utf-8")
        run_git(hub, "add", "a.txt")
        run_git(hub, "commit", "-q", "-m", "v2")
        sha2 = run_git(hub, "rev-parse", "HEAD").stdout.strip()
        return hub, sha1, sha2

    def test_template_and_allowlist_and_direct_url_guidance(self):
        with tempfile.TemporaryDirectory() as td:
            hub, sha1, sha2 = self._init_hub(Path(td))
            line = f"refs/heads/main {sha2} refs/heads/main {sha1}\n"

            # 1. template リモートは止まる
            r = self.run_hook(hub, "template", "no-push-to-template", line)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("ひな形のリポジトリ", r.stderr)

            # 2. URL 表記ゆれ（HTTPS vs SSH）でもひな形と同一なら許可済み別名リモートでも止まる
            run_git(hub, "remote", "add", "sneaky", "git@github.com:haku-noir/research-harness")
            run_git(hub, "config", "--add", "hub.pushAllowed", "sneaky")
            r = self.run_hook(hub, "sneaky", "git@github.com:haku-noir/research-harness", line)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("ひな形のリポジトリ", r.stderr)

            # 3. 未許可の登録済みリモート origin は hub.pushAllowed origin を案内
            r = self.run_hook(hub, "origin", "https://github.com/example/private-hub.git", line)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("git config --add hub.pushAllowed origin", r.stderr)

            # 4. URL 直指定の push は、URL を pushAllowed に入れる案内をせずリモート登録を案内（Bug #11 回帰テスト）
            direct_url = "https://github.com/example/other-private.git"
            r = self.run_hook(hub, direct_url, direct_url, line)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("git remote add origin", r.stderr)
            self.assertNotIn(f"hub.pushAllowed {direct_url}", r.stderr)

    def test_allowed_remote_history_and_tag_protections(self):
        with tempfile.TemporaryDirectory() as td:
            hub, sha1, sha2 = self._init_hub(Path(td))
            run_git(hub, "config", "--add", "hub.pushAllowed", "origin")
            url = "https://github.com/example/private-hub.git"

            # 5. fast-forward push は通る
            r = self.run_hook(hub, "origin", url, f"refs/heads/main {sha2} refs/heads/main {sha1}\n")
            self.assertEqual(r.returncode, 0, msg=r.stderr)

            # 6. 新しいタグは通るが、既存タグの移動は止まる
            r = self.run_hook(hub, "origin", url, f"refs/tags/review-v1 {sha1} refs/tags/review-v1 {ZERO}\n")
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            r = self.run_hook(hub, "origin", url, f"refs/tags/review-v1 {sha2} refs/tags/review-v1 {sha1}\n")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("タグ", r.stderr)

            # 7. force push（非祖先への書き換え）は止まる
            r = self.run_hook(hub, "origin", url, f"refs/heads/main {sha1} refs/heads/main {sha2}\n")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("force push", r.stderr)

            # 8. 手元に無いコミットを送り先が持つときは止まる
            r = self.run_hook(hub, "origin", url, f"refs/heads/main {sha2} refs/heads/main {'a' * 40}\n")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("手元に無いコミット", r.stderr)

            # 9. リモートブランチの削除は止まる
            r = self.run_hook(hub, "origin", url, f"(delete) {ZERO} refs/heads/main {sha2}\n")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("消そうとしています", r.stderr)


if __name__ == "__main__":
    unittest.main()
