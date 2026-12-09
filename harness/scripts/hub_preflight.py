"""統括セッションの起動時チェック（harness/roles/orchestrator.md の「始めるとき」）を
1 回でまとめて行う、読み取り専用のプリフライトスクリプト。

ファイルを一切変更せず、ロックも取らない。点検する項目：
1. push の守り（core.hooksPath、remote.template.pushurl、harness/hooks/pre-push）
2. 導入の段 2（hub/workstreams.md の種類「導入」・imp-…）の残り
3. 進行中の作業（hub/workstreams.md）と hub/state.md の同期ずれ
4. 未コミットの変更（自動更新候補・未選択の新規要約ひな形・統括所有ファイル）
5. ほかの統括が動いている兆候（統括所有ファイルの未コミット変更、引き継ぎ後のコミット）
6. 要約待ち・要更新の会話（records/sessions/ の読み取り専用確認）
7. records/links.md に残っている異常節（切れたリンク、未接続文字起こし、崩れた囲みなど）

使い方:
  python -X utf8 harness/scripts/hub_preflight.py
  python -X utf8 harness/scripts/hub_preflight.py --hub <ハブのパス>
  python -X utf8 harness/scripts/hub_preflight.py --json
"""
from __future__ import annotations

import sys

if sys.version_info < (3, 10):
    sys.exit("hub_preflight: Python 3.10 以降が要る（いまは %d.%d）" % sys.version_info[:2])

import argparse
import importlib.util
import json
import re
import subprocess
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
_keep_bc, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    from hub_common import (
        SUMMARY_FILE_RX,
        fs_path,
        main_hub_of_worktree,
        strip_long_prefix,
    )
finally:
    sys.dont_write_bytecode = _keep_bc

DEFAULT_HUB = Path(__file__).resolve().parents[2]

# 統括が所有するファイル・フォルダ（CLAUDE.md の「ファイルの持ち主」）。
# ただし hub/profile.md は、ほかの AI が初回許可で「使う AI」の表へ 1 行足す例外があるため、
# 引き継ぎチェックでは単独変更を区別する。
ORCHESTRATOR_EXACT = {
    "README.md",
    "hub/state.md",
    "hub/workstreams.md",
    "hub/decisions.md",
    "hub/glossary.md",
    "hub/rules.md",
    "hub/research.md",
    "hub/session-sources.txt",
}
ORCHESTRATOR_PREFIXES = (
    "hub/briefs/",
    "hub/roles/",
    "hub/templates/",
    "records/meetings/",
    "records/history/",
)
AUTO_GENERATED_EXACT = {
    "records/links.md",
    "chats/README.md",
    "records/sessions/README.md",
}
HANDOFF_PREFIXES = ("統括を引き継ぐ", "研究ハブを導入する")
CHORE_RX = re.compile(r"^chore\((sessions|links)\)!?:")
WAITING_SUMMARY_RX = re.compile(r"^- 要約した範囲：\s*（要約待ち）", re.M)
LINKS_ALERT_HEADINGS = (
    "## 切れたリンク",
    "## 読めなかったファイル",
    "## 末尾の囲みが崩れている記録",
    "## 書けなかったファイル",
    "## 相談の記録につながっていない文字起こし",
    "## 作業一覧と現在地の食い違い",
    "## 文献キーの重複・未記入",
)
EMPTY_WID = {"", "なし", "（なし）", "(なし)", "-", "—", "―", "–", "none", "n/a"}
INSTALL_STEP_LABELS = {
    "imp-papers": "論文の構成メモ・草稿を写す",
    "imp-chats": "相談の文字起こし・コメントを写す",
    "imp-meetings": "相談の記録をまとめる",
    "imp-experiments": "実験の記録をまとめる",
    "imp-literature": "文献の一覧を作る",
    "imp-sessions": "過去の AI との会話から経緯を拾う",
    "imp-history": "導入前の経緯をまとめる",
    "imp-current": "現在地・決定・用語集・README を仕上げる",
}


def _run_git(hub: Path, *args: str, timeout: int = 15) -> tuple[int, str, str]:
    try:
        r = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-c", "i18n.logOutputEncoding=UTF-8", "-C", str(hub), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return r.returncode, r.stdout or "", r.stderr or ""
    except (OSError, subprocess.SubprocessError) as e:
        return -1, "", str(e)


def _is_orchestrator_owned(rel_path: str, include_profile: bool = True) -> bool:
    p = rel_path.replace("\\", "/")
    if p in ORCHESTRATOR_EXACT:
        return True
    if include_profile and p == "hub/profile.md":
        return True
    return p.startswith(ORCHESTRATOR_PREFIXES)


def _is_auto_target(rel_path: str) -> bool:
    p = rel_path.replace("\\", "/")
    if p in AUTO_GENERATED_EXACT:
        return True
    if p.startswith("records/sessions/") and SUMMARY_FILE_RX.match(Path(p).name):
        return True
    if p in ("hub/decisions.md", "literature/index.md"):
        return True
    if p.startswith(("records/meetings/", "records/experiments/", "slides/")) and p.endswith("/README.md"):
        return True
    if p.startswith("records/history/") and p.endswith(".md"):
        return True
    return False


def _parse_table_rows(lines: list[str]) -> tuple[list[str], list[list[str]]]:
    fence = False
    i, n = 0, len(lines)
    while i < n:
        s = lines[i].strip()
        if s.startswith(("```", "~~~")):
            fence = not fence
            i += 1
            continue
        if not fence and s.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|?\s*$", lines[i + 1].strip()):
            headers = [c.strip() for c in s.strip("|").split("|")]
            rows = []
            j = i + 2
            while j < n:
                rs = lines[j].strip()
                if not rs.startswith("|"):
                    break
                rows.append([c.strip() for c in rs.strip("|").split("|")])
                j += 1
            return headers, rows
        i += 1
    return [], []


def _col_index(headers: list[str], name: str, default: int) -> int:
    for idx, h in enumerate(headers):
        if h == name or h.startswith(name + "（"):
            return idx
    return default


def _clean_cell(cell: str) -> str:
    return cell.strip().strip("*`").strip()


def _load_workstreams_sync(hub: Path):
    """record_links.py の check_workstreams_sync を借りて同じ判定を使う。"""
    p = hub / ".claude" / "skills" / "harness-record-links" / "scripts" / "record_links.py"
    if not fs_path(p).exists():
        p = DEFAULT_HUB / ".claude" / "skills" / "harness-record-links" / "scripts" / "record_links.py"
    if not fs_path(p).exists():
        return None
    try:
        spec = importlib.util.spec_from_file_location("_record_links_for_preflight", p)
        mod = importlib.util.module_from_spec(spec)
        keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = keep
        return getattr(mod, "check_workstreams_sync", None)
    except (Exception, SystemExit):
        return None


def check_push_guards(hub: Path) -> dict:
    rc_h, out_h, _ = _run_git(hub, "config", "--get", "core.hooksPath")
    hooks_path = out_h.strip() if rc_h == 0 else ""

    rc_t, out_t, _ = _run_git(hub, "config", "--get", "remote.template.pushurl")
    template_pushurl = out_t.strip() if rc_t == 0 else ""

    hook_file = hub / "harness" / "hooks" / "pre-push"
    hook_exists = fs_path(hook_file).is_file()

    missing = []
    if hooks_path != "harness/hooks":
        missing.append(f"core.hooksPath（現在：{hooks_path or '未設定'}、期待：harness/hooks）")
    if template_pushurl != "no-push-to-template":
        missing.append(f"remote.template.pushurl（現在：{template_pushurl or '未設定'}、期待：no-push-to-template）")
    if not hook_exists:
        missing.append("harness/hooks/pre-push（ファイルが無い）")

    return {
        "ok": not missing,
        "hooks_path": hooks_path,
        "template_pushurl": template_pushurl,
        "hook_exists": hook_exists,
        "missing": missing,
    }


def check_workstreams(hub: Path) -> dict:
    ws_p = hub / "hub" / "workstreams.md"
    install_items = []
    active_items = []
    if fs_path(ws_p).exists():
        try:
            text = fs_path(ws_p).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            text = ""
        headers, rows = _parse_table_rows(text.splitlines())
        if headers:
            id_i = _col_index(headers, "id", 0)
            kind_i = _col_index(headers, "種類", 1)
            purpose_i = _col_index(headers, "目的", 2)
            sess_i = _col_index(headers, "セッション", max(len(headers) - 2, 0))
            st_i = _col_index(headers, "状態", len(headers) - 1)
            for r in rows:
                if len(r) <= max(id_i, st_i):
                    continue
                wid = _clean_cell(r[id_i])
                if not wid or "{{" in wid or wid.lower() in EMPTY_WID:
                    continue
                kind = _clean_cell(r[kind_i]) if len(r) > kind_i else ""
                purpose = _clean_cell(r[purpose_i]) if len(r) > purpose_i else ""
                sess = _clean_cell(r[sess_i]) if len(r) > sess_i else ""
                state = _clean_cell(r[st_i])
                item = {"id": wid, "kind": kind, "purpose": purpose, "session": sess, "state": state}
                if kind == "導入" or wid.startswith("imp-"):
                    item["label"] = INSTALL_STEP_LABELS.get(wid, purpose or wid)
                    install_items.append(item)
                else:
                    active_items.append(item)

    sync_fn = _load_workstreams_sync(hub)
    sync_diffs = sync_fn(hub) if sync_fn else []
    return {
        "install_remaining": install_items,
        "active": active_items,
        "sync_diffs": sync_diffs,
    }


def check_git_status_and_other_orchestrator(hub: Path) -> dict:
    rc, out, err = _run_git(hub, "status", "--porcelain=v1", "-uall")
    git_ok = rc == 0
    uncommitted_auto = []
    uncommitted_unselected_templates = []
    uncommitted_orchestrator = []
    uncommitted_other = []

    if git_ok:
        for line in out.splitlines():
            if len(line) < 4:
                continue
            xy = line[:2]
            raw_path = line[3:].strip()
            if " -> " in raw_path:
                raw_path = raw_path.split(" -> ", 1)[1].strip()
            rel_path = raw_path.strip('"').replace("\\", "/")

            is_new = xy in ("??", "A ", "AM", " A")
            if is_new and rel_path.startswith("records/sessions/") and SUMMARY_FILE_RX.match(Path(rel_path).name):
                p = hub / rel_path
                try:
                    body = fs_path(p).read_text(encoding="utf-8-sig")
                except (OSError, UnicodeDecodeError):
                    body = ""
                if WAITING_SUMMARY_RX.search(body):
                    uncommitted_unselected_templates.append(rel_path)
                    continue

            if _is_orchestrator_owned(rel_path, include_profile=True):
                uncommitted_orchestrator.append(f"{xy.strip() or '?'} {rel_path}")
            if _is_auto_target(rel_path) and not is_new:
                uncommitted_auto.append(rel_path)
            elif not _is_orchestrator_owned(rel_path, include_profile=True):
                uncommitted_other.append(f"{xy.strip() or '?'} {rel_path}")

    # 引き継ぎコミットと、その後の統括所有ファイル変更コミットを確認
    rc_l, log_out, _ = _run_git(hub, "log", "-50", "--name-only", "--format=%x1e%h%x1f%ad%x1f%s", "--date=short")
    handoff_commit = None
    orch_commits_after_handoff = []
    if rc_l == 0:
        for rec in log_out.split("\x1e"):
            rec = rec.strip("\r\n")
            if not rec:
                continue
            lines = rec.splitlines()
            parts = lines[0].split("\x1f", 2)
            if len(parts) < 3:
                continue
            sha, date_s, subj = parts[0].strip(), parts[1].strip(), parts[2].strip()
            files = [x.strip().replace("\\", "/") for x in lines[1:] if x.strip()]
            if subj.startswith(HANDOFF_PREFIXES):
                handoff_commit = f"{sha} {date_s} {subj}"
                break
            if CHORE_RX.match(subj):
                continue
            touched_orch = [f for f in files if _is_orchestrator_owned(f, include_profile=False)]
            if touched_orch:
                orch_commits_after_handoff.append({
                    "commit": f"{sha} {date_s} {subj}",
                    "files": touched_orch,
                })

    other_orch_signals = []
    if uncommitted_orchestrator:
        other_orch_signals.append("統括が持つファイルに未コミットの変更がある")
    if git_ok and rc_l == 0:
        if handoff_commit is None:
            other_orch_signals.append("直近 50 コミットに「統括を引き継ぐ」または「研究ハブを導入する」のコミットが見つからない")
        elif orch_commits_after_handoff:
            other_orch_signals.append(
                f"最後の引き継ぎ（{handoff_commit}）より後に、統括が持つファイルへのコミットが {len(orch_commits_after_handoff)} 件ある"
            )

    return {
        "git_ok": git_ok,
        "git_error": err.strip() if not git_ok else "",
        "uncommitted_auto_candidates": uncommitted_auto,
        "uncommitted_unselected_templates": uncommitted_unselected_templates,
        "uncommitted_orchestrator": uncommitted_orchestrator,
        "uncommitted_other": uncommitted_other,
        "last_handoff": handoff_commit,
        "orchestrator_commits_after_handoff": orch_commits_after_handoff,
        "other_orchestrator_signals": other_orch_signals,
    }


def check_sessions_summary_state(hub: Path) -> dict:
    sessions_dir = hub / "records" / "sessions"
    waiting_files = []
    if fs_path(sessions_dir).is_dir():
        for p in sorted(Path(strip_long_prefix(str(x))) for x in fs_path(sessions_dir).glob("*.md")):
            if not SUMMARY_FILE_RX.match(p.name):
                continue
            try:
                t = fs_path(p).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError):
                continue
            if WAITING_SUMMARY_RX.search(t):
                waiting_files.append(f"records/sessions/{p.name}")

    flagged_in_readme = []
    readme = sessions_dir / "README.md"
    if fs_path(readme).is_file():
        try:
            for line in fs_path(readme).read_text(encoding="utf-8-sig").splitlines():
                if "（**要約が要る**）" in line:
                    m = re.search(r"\[([^\]]+\.md)\]", line)
                    flagged_in_readme.append(f"records/sessions/{m.group(1)}" if m else line.strip())
        except (OSError, UnicodeDecodeError):
            pass

    return {
        "waiting_templates": waiting_files,
        "flagged_in_readme": flagged_in_readme,
    }


def check_links_alerts(hub: Path) -> dict:
    links_md = hub / "records" / "links.md"
    alerts = {}
    if not fs_path(links_md).is_file():
        return {"exists": False, "alerts": alerts}
    try:
        lines = fs_path(links_md).read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        return {"exists": True, "alerts": {"読めない": ["records/links.md"]}}

    cur = None
    for line in lines:
        if line.startswith("## "):
            h = line.strip()
            cur = h[3:].strip() if h in LINKS_ALERT_HEADINGS else None
            continue
        if cur and line.startswith("- "):
            alerts.setdefault(cur, []).append(line[2:].strip())
    return {"exists": True, "alerts": alerts}


def inspect_hub(hub: Path) -> dict:
    if not fs_path(hub / "hub").is_dir():
        return {"status": "not_initialized", "hub": str(hub)}
    main_hub = main_hub_of_worktree(hub)
    if main_hub is not None:
        return {"status": "worktree", "hub": str(hub), "main_hub": str(main_hub)}

    return {
        "status": "ok",
        "hub": str(hub),
        "push_guards": check_push_guards(hub),
        "workstreams": check_workstreams(hub),
        "git": check_git_status_and_other_orchestrator(hub),
        "sessions": check_sessions_summary_state(hub),
        "links": check_links_alerts(hub),
    }


def render_report(data: dict) -> str:
    st = data.get("status")
    if st == "not_initialized":
        return "導入前のひな形（hub/ が無い）。CLAUDE.md の「最初に確かめること」に従う。"
    if st == "worktree":
        mh = data["main_hub"]
        return (
            "ハブのワークツリーの中。元のハブでプリフライトを動かす：\n"
            f'  python -X utf8 "{Path(mh) / "harness/scripts/hub_preflight.py"}"'
        )

    L = ["# 統括プリフライト（読み取り専用）", ""]

    pg = data["push_guards"]
    if pg["ok"]:
        L.append("- [OK] push の守り：3 点すべて有効")
    else:
        L.append("- [要対応] push の守り：不足あり（INSTALL.md の 1-3 を確認）")
        for m in pg["missing"]:
            L.append(f"  - {m}")

    ws = data["workstreams"]
    if ws["install_remaining"]:
        L.append(
            f"- [要確認] 導入の段 2（既存資料の取り込み）：残り {len(ws['install_remaining'])} 件"
            "（研究者に全体のステップと内容を簡単な日本語で示してから続けるか聞く）"
        )
        for item in ws["install_remaining"]:
            label = item.get("label") or item["id"]
            desc = f"：{item['purpose']}" if item.get("purpose") and item["purpose"] != label else ""
            L.append(f"  - {label}{desc}（内部 ID：`{item['id']}`／状態：{item['state']}）")
    else:
        L.append("- [OK] 導入の段 2：残りなし")

    if ws["active"]:
        L.append(f"- [情報] 進行中の作業：{len(ws['active'])} 件（答え待ち・完了済みが無いか確認）")
        for item in ws["active"]:
            sess = f"／セッション：{item['session']}" if item["session"] else ""
            L.append(f"  - `{item['id']}`（{item['kind']}／状態：{item['state']}{sess}）")
    else:
        L.append("- [情報] 進行中の作業：0 件")

    if ws["sync_diffs"]:
        L.append(f"- [要対応] 作業一覧と現在地の食い違い：{len(ws['sync_diffs'])} 件")
        for d in ws["sync_diffs"]:
            L.append(f"  - {d}")

    g = data["git"]
    if not g["git_ok"]:
        L.append(f"- [注意] git の状態を取得できなかった（{g['git_error']}）")
    else:
        if g["other_orchestrator_signals"]:
            L.append("- [要確認] ほかの統括が動いている兆候あり（どちらで続けるか研究者に聞く）")
            for sig in g["other_orchestrator_signals"]:
                L.append(f"  - {sig}")
            for c in g["orchestrator_commits_after_handoff"][:5]:
                L.append(f"    - {c['commit']}（{', '.join(c['files'])}）")
        else:
            L.append(f"- [OK] ほかの統括の兆候：なし（最後の引き継ぎ：{g['last_handoff']}）")

        if g["uncommitted_unselected_templates"]:
            L.append(
                f"- [注意] 未コミットの新規要約ひな形（要約待ち）：{len(g['uncommitted_unselected_templates'])} 件"
                "（研究者が選ぶまで chore(sessions): に含めない）"
            )
            for p in g["uncommitted_unselected_templates"][:10]:
                L.append(f"  - {p}")
        if g["uncommitted_auto_candidates"]:
            L.append(
                f"- [要確認] 自動更新の未コミット候補：{len(g['uncommitted_auto_candidates'])} 件"
                "（git diff で自動囲み外の書きかけが無いことを確かめてから chore コミット）"
            )
            for p in g["uncommitted_auto_candidates"][:10]:
                L.append(f"  - {p}")
        if g["uncommitted_other"]:
            L.append(f"- [情報] その他の未コミット変更：{len(g['uncommitted_other'])} 件")
            for p in g["uncommitted_other"][:10]:
                L.append(f"  - {p}")

    s = data["sessions"]
    n_wait = len(s["waiting_templates"])
    n_flag = len(s["flagged_in_readme"])
    if n_wait or n_flag:
        L.append(f"- [情報] 要約待ち・要更新の会話：ひな形 {n_wait} 件／一覧の要更新印 {n_flag} 件")
    else:
        L.append("- [OK] 既存の要約待ち・要更新印：0 件")
    L.append("  - 最新の会話の取り込みと判定は `python -X utf8 .claude/skills/harness-session-archive/scripts/session_archive.py --pending` で行う")

    lk = data["links"]
    if lk["alerts"]:
        L.append("- [要確認] records/links.md の異常節：")
        for heading, items in lk["alerts"].items():
            L.append(f"  - {heading}：{len(items)} 件")
    elif lk["exists"]:
        L.append("- [OK] records/links.md：異常節なし")
    else:
        L.append("- [情報] records/links.md：未作成")

    return "\n".join(L)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hub", type=Path, default=DEFAULT_HUB, help="点検する研究ハブのパス（既定はこのスクリプトが属するハブ）")
    ap.add_argument("--json", action="store_true", help="結果を JSON で出す")
    a = ap.parse_args()

    data = inspect_hub(a.hub.resolve())
    if a.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(render_report(data))


if __name__ == "__main__":
    main()
