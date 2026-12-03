"""session_archive.py の単体テストおよび結合テスト。"""
from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".claude" / "skills" / "harness-session-archive" / "scripts" / "session_archive.py"


def load_module():
    spec = importlib.util.spec_from_file_location("_test_session_archive", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = keep
    return mod


class TestSessionArchive(unittest.TestCase):
    def setUp(self):
        self.sa = load_module()

    def test_redact_secrets_and_preserve_safe_strings(self):
        sa = self.sa
        self.assertEqual(sa.redact("連絡先は alice@example.com です"), "連絡先は <メールアドレス> です")
        # git SSH URL と package@version は伏せない
        self.assertEqual(sa.redact("git@github.com:lab/repo.git"), "git@github.com:lab/repo.git")
        self.assertEqual(sa.redact("com.example.pkg@69.0.0"), "com.example.pkg@69.0.0")
        # API キー・トークン・PEM は伏せる
        self.assertEqual(sa.redact("key=sk-ant-1234567890abcdef"), "key=<秘密の値>")
        self.assertEqual(sa.redact("tok ghp_12345678901234567890ab"), "tok <秘密の値>")
        self.assertEqual(sa.redact("Bearer abcdef1234567890abcdef"), "Bearer <秘密の値>")
        # 普通の英語は伏せない
        self.assertEqual(sa.redact("bearer of verygoodnewsindeed"), "bearer of verygoodnewsindeed")
        pem = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC\n-----END PRIVATE KEY-----"
        self.assertEqual(sa.redact(pem), "<秘密の値>")

    def test_summarized_until_and_offsets(self):
        sa = self.sa
        self.assertEqual(sa.summarized_until("- 要約した範囲：〜 2026-03-10 00:10 +09:00\n"), "2026-03-10 00:10 +09:00")
        self.assertEqual(sa.summarized_until("- 要約した範囲：2026-03-10 23:30 〜 00:10 +09:00\n"), "2026-03-11 00:10 +09:00")
        # 存在しない時差 -11:30 は時差として読まない
        self.assertEqual(sa.summarized_until("- 要約した範囲：2026-03-10 10:00 -11:30\n"), "2026-03-10 10:00")
        # 空白のないハイフン幅は時差にしない
        self.assertEqual(sa.summarized_until("- 要約した範囲：2026-03-10 10:00-11:30\n"), "2026-03-10 10:00")
        self.assertIsNotNone(sa.until_instant("- 要約した範囲：〜 2026-03-10 00:10 (+09:00)\n"))

    def test_find_auto_and_insert_auto(self):
        sa = self.sa
        valid = f"# 会話の要約：test\n\n{sa.AUTO_START}\n- 会話の ID：`12345678`\n{sa.AUTO_END}\n\n## 何をした会話か\n"
        self.assertIsInstance(sa.find_auto(valid), tuple)

        # 囲みが無い場合は None → insert_auto で題の下に挿入
        no_auto = "# 会話の要約：test\n\n- 要約した範囲：〜 2026-03-10 00:10 +09:00\n\n## 何をした会話か\n"
        self.assertIsNone(sa.find_auto(no_auto))
        inserted = sa.insert_auto(no_auto, f"{sa.AUTO_START}\n- 会話の ID：`12345678`\n{sa.AUTO_END}")
        self.assertIsInstance(sa.find_auto(inserted), tuple)

        # 囲みの中に人が書き足したら broken
        broken = f"# 会話の要約：test\n\n{sa.AUTO_START}\n- 会話の ID：`12345678`\n手動メモ\n{sa.AUTO_END}\n\n## 何をした会話か\n"
        self.assertEqual(sa.find_auto(broken), "broken")

        # 二重の囲みは broken
        dup = (
            f"# 会話の要約：test\n\n{sa.AUTO_START}\n- 会話の ID：`12345678`\n{sa.AUTO_END}\n\n"
            f"{sa.AUTO_START}\n- 会話の ID：`12345678`\n{sa.AUTO_END}\n\n## 何をした会話か\n"
        )
        self.assertEqual(sa.find_auto(dup), "broken")

    def test_copied_block_and_ownership_fork(self):
        sa = self.sa
        # 親会話と分岐会話（fork_briefing 付き）で、共有行が二重計上されないこと
        s_parent = {
            "id": "aaaaaaaa-0000-0000-0000-000000000001",
            "raw": ["u1", "u2"],
            "blk": 0,
            "fl": [],
            "ri": [[0], [1]],
            "ts": ["2026-03-01T01:00:00Z", "2026-03-01T01:01:00Z"],
        }
        s_fork = {
            "id": "bbbbbbbb-0000-0000-0000-000000000002",
            "raw": ["u1", "u2", "fb1", "u3"],
            "blk": 2,
            "fl": [],
            "ri": [[0], [1], [3]],
            "ts": ["2026-03-01T01:00:00Z", "2026-03-01T01:01:00Z", "2026-03-01T01:05:00Z"],
        }
        runs, chain = sa.ownership([s_parent, s_fork])
        self.assertEqual(len(runs[s_parent["id"]]), 2)
        self.assertEqual(len(runs[s_fork["id"]]), 1)
        self.assertEqual(chain[s_fork["id"]], [s_parent["id"]])

    def test_copied_block_compact_boundary_and_birth_time(self):
        sa = self.sa
        from datetime import datetime, timezone

        sid = "cccccccc-0000-0000-0000-000000000003"
        # compact_boundary 始まりの続き会話：nou（uuid なし時刻行）より前が copied_block になる
        raw = [
            ("u0", sid, "2026-03-01T10:00:00Z", "cb"),
            ("u1", sid, "2026-03-01T10:05:00Z", None),
            ("u2", sid, "2026-03-01T10:15:00Z", None),
            ("u3", sid, "2026-03-01T10:20:00Z", None),
        ]
        self.assertEqual(sa.copied_block(raw, sid, "2026-03-01T10:12:00Z"), 2)

        # CLI 再開で nou が後ろにずれた場合でも、妥当な birth_time が前なら copied_block を縮められる
        birth_1014 = datetime(2026, 3, 1, 10, 14, 50, tzinfo=timezone.utc).timestamp()
        self.assertEqual(sa.copied_block(raw, sid, "2026-03-01T10:18:00Z", birth_1014), 2)

        # nou が無い場合：birth_time が最初の自分発言の BIRTH_NEAR 秒以内なら採用する
        self.assertEqual(sa.copied_block(raw, sid, None, birth_1014), 2)

        # 他 PC から後からコピーしたファイル（birth > last）では birth_time を使わない
        birth_future = datetime(2026, 3, 2, 0, 0, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(sa.copied_block(raw, sid, None, birth_future), 1)

    def test_drop_queued_twins_window_and_one_to_one(self):
        sa = self.sa
        items = [
            # 先行する通常発言（queued より前）は後ろの queued を消さない
            {"label": "s1", "kind": "user", "ts": "2026-03-10T01:00:00Z", "text": "はい"},
            {"label": "s1", "kind": "user", "ts": "2026-03-10T01:01:00Z", "text": "はい", "queued": True},
            {"label": "s1", "kind": "user", "ts": "2026-03-10T01:02:00Z", "text": "はい", "queued": True},
            # 10 分以内の通常発言 1 件で消せるのは queued 1 件だけ（1 対 1 消費）
            {"label": "s1", "kind": "user", "ts": "2026-03-10T01:03:00Z", "text": "はい"},
            # 10 分以上離れた通常発言では queued を消さない
            {"label": "s1", "kind": "user", "ts": "2026-03-10T02:00:00Z", "text": "次へ", "queued": True},
            {"label": "s1", "kind": "user", "ts": "2026-03-10T02:15:00Z", "text": "次へ"},
        ]
        res = sa.drop_queued_twins(items)
        # 残るのは：01:00 通常、01:02 queued（1件だけ消費）、01:03 通常、02:00 queued（窓外）、02:15 通常
        self.assertEqual(len(res), 5)
        self.assertEqual([x["ts"] for x in res], [
            "2026-03-10T01:00:00Z",
            "2026-03-10T01:02:00Z",
            "2026-03-10T01:03:00Z",
            "2026-03-10T02:00:00Z",
            "2026-03-10T02:15:00Z",
        ])

    def test_other_rows_multi_pc_union_and_manual_ai_summary(self):
        sa = self.sa
        with tempfile.TemporaryDirectory() as td:
            hub = Path(td)
            out = hub / "records" / "sessions"
            out.mkdir(parents=True)
            sa.HUB = hub
            sa.OUT = out

            # 1. 別 PC の Claude Code 会話（auto 囲みあり）
            f_remote = "2026-03-10_aaaa1111.md"
            (out / f_remote).write_text(
                f"# 会話の要約：別PCの会話\n\n{sa.AUTO_START}\n"
                "- 会話の ID：`aaaa1111-0000-0000-0000-000000000001`\n"
                f"{sa.AUTO_END}\n\n- 要約した範囲：〜 2026-03-10 12:00 +09:00\n\n## 何をした会話か\n",
                encoding="utf-8",
            )
            # 2. 他 AI が手で書いた要約（auto 囲みなし）
            f_manual = "2026-03-11_bbbb2222.md"
            (out / f_manual).write_text(
                "# 会話の要約：Codex での実装\n\n- 要約した範囲：〜 2026-03-11 15:00 +09:00\n\n## 何をした会話か\n",
                encoding="utf-8",
            )
            # 3. この PC に記録があるが対象外になった会話
            f_out = "2026-03-12_cccc3333.md"
            (out / f_out).write_text(
                f"# 会話の要約：対象外会話\n\n{sa.AUTO_START}\n"
                "- 会話の ID：`cccc3333-0000-0000-0000-000000000003`\n"
                f"{sa.AUTO_END}\n\n- 要約した範囲：〜 2026-03-12 09:00 +09:00\n\n## 何をした会話か\n",
                encoding="utf-8",
            )
            # 4. merge=union で重複行が並んだ既存の README.md
            (out / "README.md").write_text(
                "| 開始 | 題 | 会話の ID | 要約 | 要約した範囲 |\n|---|---|---|---|---|\n"
                f"| 2026-03-10 10:00 | 別PCの会話 | `aaaa1111` | [{f_remote}]({f_remote}) | 2026-03-10 12:00 +09:00 |\n"
                f"| 2026-03-10 10:00 | 別PCの会話 | `aaaa1111` | [{f_remote}]({f_remote}) | 2026-03-10 12:00 +09:00（**要約が要る**） |\n"
                f"| 2026-03-12 08:00 | 対象外会話 | `cccc3333` | [{f_out}]({f_out}) | 2026-03-12 09:00 +09:00（**要約が要る**） |\n",
                encoding="utf-8",
            )

            skipped = []
            rows = sa.other_rows(
                sessions=[],
                excludes=[],
                seen8={"cccc3333"},
                seen_ids={"cccc3333-0000-0000-0000-000000000003"},
                used=set(),
                skipped=skipped,
            )
            by_file = {line.split("[")[1].split("]")[0]: line for _, line in rows}
            # 別 PC の重複行は「（**要約が要る**）」印つきの行が優先保持される
            self.assertIn("（**要約が要る**）", by_file[f_remote])
            # 他 AI の手動要約（auto 囲みなし）は「（他 AI・手動の要約）」注記になる
            self.assertIn("（他 AI・手動の要約）", by_file[f_manual])
            self.assertNotIn("（この PC に会話の記録なし）", by_file[f_manual])
            # この PC に記録がある対象外会話は「（**要約が要る**）」印を落とす
            self.assertNotIn("（**要約が要る**）", by_file[f_out])

    def test_end_to_end_archive_and_cache_eviction(self):
        sa = self.sa
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            hub = base / "my-hub"
            projects = base / "projects"
            (hub / "hub").mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(hub)], check=True)
            (hub / "hub" / "session-sources.txt").write_text("# sources\n", encoding="utf-8")

            enc_dir = projects / sa.encode(str(hub))
            enc_dir.mkdir(parents=True)
            sid1 = "11111111-2222-3333-4444-555555555555"
            sid2 = "22222222-2222-3333-4444-555555555555"

            def write_session(path: Path, sid: str, msg: str):
                lines = [
                    json.dumps({
                        "type": "user", "uuid": f"{sid}-u1", "sessionId": sid,
                        "cwd": str(hub), "timestamp": "2026-03-10T01:00:00Z",
                        "message": {"role": "user", "content": msg},
                    }),
                    json.dumps({
                        "type": "assistant", "uuid": f"{sid}-a1", "sessionId": sid,
                        "cwd": str(hub), "timestamp": "2026-03-10T01:00:05Z",
                        "message": {"role": "assistant", "content": [{"type": "text", "text": "了解しました。"}]},
                    }),
                ]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            write_session(enc_dir / f"{sid1}.jsonl", sid1, "最初の依頼です")
            write_session(enc_dir / f"{sid2}.jsonl", sid2, "除外される依頼です")

            sa.HUB = hub
            sa.OUT = hub / "records" / "sessions"
            sa.RAW = sa.OUT / "raw"
            sa.DIGEST = sa.RAW / "digest"
            sa.CACHE = sa.RAW / ".index.json"
            sa.LOCK = hub / ".git" / "hub-scripts.lock"
            sa._LOCK.path = sa.LOCK
            sa.SOURCES = hub / "hub" / "session-sources.txt"
            sa.PROJECTS = projects

            orig_argv = sys.argv
            try:
                sys.argv = ["session_archive.py"]
                with redirect_stdout(io.StringIO()):
                    sa.main()
            finally:
                sys.argv = orig_argv

            cache1 = json.loads(sa.CACHE.read_text(encoding="utf-8"))
            self.assertIn(sid1, cache1)
            self.assertIn(sid2, cache1)
            self.assertTrue((sa.DIGEST / f"{sid1}.md").exists())
            self.assertTrue((sa.OUT / "README.md").exists())

            # 走査エラー（scan_ok=False）のときはキャッシュを掃除せず既存の birth 等を守る
            orig_cand = sa.candidate_files
            try:
                sa.candidate_files = lambda dirs, extra=(): ([], False)
                sys.argv = ["session_archive.py"]
                with redirect_stdout(io.StringIO()):
                    sa.main()
            finally:
                sa.candidate_files = orig_cand
                sys.argv = orig_argv
            cache_after_err = json.loads(sa.CACHE.read_text(encoding="utf-8"))
            self.assertIn(sid1, cache_after_err)
            self.assertIn(sid2, cache_after_err)

            # sid2 を除外し、さらに raw と元ファイルを消したとき（走査正常）はキャッシュから掃除される
            (hub / "hub" / "session-sources.txt").write_text(f"! {sid2[:8]}\n", encoding="utf-8")
            (enc_dir / f"{sid2}.jsonl").unlink()
            (sa.RAW / f"{sid2}.jsonl").unlink()
            try:
                sys.argv = ["session_archive.py"]
                with redirect_stdout(io.StringIO()):
                    sa.main()
            finally:
                sys.argv = orig_argv

            cache2 = json.loads(sa.CACHE.read_text(encoding="utf-8"))
            self.assertIn(sid1, cache2)
            self.assertNotIn(sid2, cache2)

    def test_archive_long_path_over_260_chars(self):
        """Windows の 260 字超の会話ファイルでも session_archive.py が読み取り・退避できること。"""
        import shutil

        sa = self.sa
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            hub = base / "hub"
            # Linux の /tmp/tmpXXXXXXXX でも全パス長が 260 字を超え、かつ enc_dir 単体名は 255 字未満に収める
            projects = base / ("r" * 40) / "projects"
            (hub / "hub").mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(hub)], check=True)
            # 長いプロジェクト作業ディレクトリを session-sources.txt に登録
            long_proj = base / ("p" * 80) / ("q" * 80)
            (hub / "hub" / "session-sources.txt").write_text(f"{long_proj}\n", encoding="utf-8")

            enc_dir = projects / sa.encode(str(long_proj))
            sid = "33333333-4444-5555-6666-777777777777"
            jf = enc_dir / f"{sid}.jsonl"
            self.assertGreater(len(str(jf)), 260)
            try:
                sa.fs_path(long_proj).mkdir(parents=True, exist_ok=True)
                sa.fs_path(enc_dir).mkdir(parents=True, exist_ok=True)
                with open(sa.fs_path(jf), "w", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "type": "user", "uuid": "u-lp-1", "sessionId": sid,
                        "cwd": str(long_proj), "timestamp": "2026-03-10T02:00:00Z",
                        "message": {"role": "user", "content": "長いパスの会話テスト"},
                    }) + "\n")

                sa.HUB = hub
                sa.OUT = hub / "records" / "sessions"
                sa.RAW = sa.OUT / "raw"
                sa.DIGEST = sa.RAW / "digest"
                sa.CACHE = sa.RAW / ".index.json"
                sa.LOCK = hub / ".git" / "hub-scripts.lock"
                sa._LOCK.path = sa.LOCK
                sa.SOURCES = hub / "hub" / "session-sources.txt"
                sa.PROJECTS = projects

                orig_argv = sys.argv
                try:
                    sys.argv = ["session_archive.py"]
                    with redirect_stdout(io.StringIO()):
                        sa.main()
                finally:
                    sys.argv = orig_argv

                self.assertTrue((sa.RAW / f"{sid}.jsonl").exists())
                self.assertTrue((sa.DIGEST / f"{sid}.md").exists())
                self.assertIn("長いパスの会話テスト", (sa.DIGEST / f"{sid}.md").read_text(encoding="utf-8"))
            finally:
                import os
                for rm_p in (base / ("r" * 40), base / ("p" * 80)):
                    rm_t = Path("\\\\?\\" + os.path.abspath(str(rm_p))) if os.name == "nt" else rm_p
                    shutil.rmtree(rm_t, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
