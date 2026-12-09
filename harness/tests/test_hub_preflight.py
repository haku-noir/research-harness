"""harness/scripts/hub_preflight.py の単体テスト。"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "harness" / "scripts"))
import hub_preflight as hp  # noqa: E402


def run_git(repo: Path, *args: str):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def init_sample_hub(hub: Path):
    run_git(hub.parent, "init", "-q", "-b", "main", str(hub))
    run_git(hub, "config", "user.name", "Test")
    run_git(hub, "config", "user.email", "test@example.com")
    run_git(hub, "remote", "add", "template", "https://github.com/haku-noir/research-harness.git")
    run_git(hub, "remote", "set-url", "--push", "template", "no-push-to-template")
    run_git(hub, "config", "core.hooksPath", "harness/hooks")

    for d in ("hub/briefs", "hub/reports", "harness/hooks", "records/sessions", "records/experiments/exp-pilot"):
        (hub / d).mkdir(parents=True, exist_ok=True)
    (hub / "harness" / "hooks" / "pre-push").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (hub / "hub" / "state.md").write_text(
        "# 現在地\n\n## 進行中の作業\n\n| id | 種類 | 目的 | 状態 |\n|---|---|---|---|\n",
        encoding="utf-8",
    )
    (hub / "hub" / "workstreams.md").write_text(
        "# 作業の一覧\n\n| id | 種類 | 目的 | 場所 | 担う AI | セッション | 状態 |\n"
        "|---|---|---|---|---|---|---|\n",
        encoding="utf-8",
    )
    (hub / "hub" / "profile.md").write_text("# プロフィール\n", encoding="utf-8")
    (hub / "records" / "links.md").write_text("# 記録どうしのリンク\n", encoding="utf-8")

    run_git(hub, "add", ".")
    run_git(hub, "commit", "-q", "-m", "研究ハブを導入する：骨組みを作った")


class TestHubPreflight(unittest.TestCase):
    def test_not_initialized_template(self):
        with tempfile.TemporaryDirectory() as td:
            data = hp.inspect_hub(Path(td))
            self.assertEqual(data["status"], "not_initialized")
            self.assertIn("導入前のひな形", hp.render_report(data))

    def test_clean_hub_passes_and_is_read_only(self):
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td) / "hub"
            init_sample_hub(hub)
            before = sorted(str(p) for p in hub.rglob("*") if ".git" not in p.parts)

            data = hp.inspect_hub(hub)
            after = sorted(str(p) for p in hub.rglob("*") if ".git" not in p.parts)
            self.assertEqual(before, after)  # 副作用なし

            self.assertEqual(data["status"], "ok")
            self.assertTrue(data["push_guards"]["ok"])
            self.assertEqual(data["workstreams"]["install_remaining"], [])
            self.assertEqual(data["workstreams"]["sync_diffs"], [])
            self.assertEqual(data["git"]["other_orchestrator_signals"], [])
            report = hp.render_report(data)
            self.assertIn("[OK] push の守り", report)
            self.assertIn("[OK] ほかの統括の兆候：なし", report)

    def test_missing_guards_install_remaining_and_workstream_drift(self):
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td) / "hub"
            init_sample_hub(hub)
            run_git(hub, "config", "--unset", "core.hooksPath")
            run_git(hub, "config", "--unset", "remote.template.pushurl")

            (hub / "hub" / "workstreams.md").write_text(
                "# 作業の一覧\n\n"
                "| id | 種類 | 目的 | 場所 | 担う AI | セッション | 状態 |\n"
                "|---|---|---|---|---|---|---|\n"
                "| imp-chats | 導入 | 文字起こし取り込み | - | Claude Code | - | 準備 |\n"
                "| impl-pilot | 実装 | 予備実験 | /repo | Claude Code | s1 | 進行 |\n",
                encoding="utf-8",
            )
            data = hp.inspect_hub(hub)
            self.assertFalse(data["push_guards"]["ok"])
            self.assertEqual(len(data["push_guards"]["missing"]), 2)
            self.assertEqual(len(data["workstreams"]["install_remaining"]), 1)
            self.assertEqual(data["workstreams"]["install_remaining"][0]["label"], "相談の文字起こし・コメントを写す")
            report = hp.render_report(data)
            self.assertIn("相談の文字起こし・コメントを写す", report)
            self.assertEqual(len(data["workstreams"]["active"]), 1)
            self.assertEqual(len(data["workstreams"]["sync_diffs"]), 1)
            self.assertTrue(data["git"]["other_orchestrator_signals"])

    def test_worker_commits_do_not_trigger_other_orchestrator_signal(self):
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td) / "hub"
            init_sample_hub(hub)

            # 作業セッションが書いてよいファイルだけのコミット
            (hub / "hub" / "reports" / "impl-pilot.md").write_text("# 報告：impl-pilot\n", encoding="utf-8")
            (hub / "records" / "experiments" / "exp-pilot" / "README.md").write_text("# 実験\n", encoding="utf-8")
            run_git(hub, "add", "hub/reports/impl-pilot.md", "records/experiments/exp-pilot/README.md")
            run_git(hub, "commit", "-q", "-m", "impl-pilot の報告を追加")

            data = hp.inspect_hub(hub)
            self.assertEqual(data["git"]["other_orchestrator_signals"], [])

            # 一方、統括所有ファイルを別会話がコミットして引き継ぎが無い場合は兆候として検出される
            (hub / "hub" / "decisions.md").write_text("# 決定\n\n## 方針\n- 決定：A\n", encoding="utf-8")
            run_git(hub, "add", "hub/decisions.md")
            run_git(hub, "commit", "-q", "-m", "決定を追加")

            data2 = hp.inspect_hub(hub)
            self.assertTrue(data2["git"]["other_orchestrator_signals"])
            self.assertEqual(len(data2["git"]["orchestrator_commits_after_handoff"]), 1)

            # 引き継ぎコミットを積めば兆候は消える
            run_git(hub, "commit", "-q", "--allow-empty", "-m", "統括を引き継ぐ：現在地を最新にした")
            data3 = hp.inspect_hub(hub)
            self.assertEqual(data3["git"]["other_orchestrator_signals"], [])

    def test_unselected_session_template_and_links_alerts(self):
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td) / "hub"
            init_sample_hub(hub)

            # 未追跡の要約待ちひな形
            (hub / "records" / "sessions" / "2026-03-10_1a2b3c4d.md").write_text(
                "# 会話の要約：新規\n\n- 要約した範囲：（要約待ち）\n\n## 何をした会話か\n",
                encoding="utf-8",
            )
            # 異常節を含む records/links.md
            (hub / "records" / "links.md").write_text(
                "# 記録どうしのリンク\n\n## 切れたリンク\n\n- a.md → `b.md`（ファイルが無い）\n\n"
                "## 文献キーの重複・未記入\n\n- `author2024`：文献キーが重複している\n",
                encoding="utf-8",
            )
            data = hp.inspect_hub(hub)
            self.assertEqual(data["git"]["uncommitted_unselected_templates"], ["records/sessions/2026-03-10_1a2b3c4d.md"])
            self.assertEqual(data["sessions"]["waiting_templates"], ["records/sessions/2026-03-10_1a2b3c4d.md"])
            self.assertIn("切れたリンク", data["links"]["alerts"])
            self.assertEqual(len(data["links"]["alerts"]["切れたリンク"]), 1)
            self.assertIn("文献キーの重複・未記入", data["links"]["alerts"])
            self.assertTrue(hp._is_auto_target("literature/index.md"))
            self.assertTrue(hp._is_auto_target("slides/2026-02-10_輪講ゼミ/README.md"))


if __name__ == "__main__":
    unittest.main()
