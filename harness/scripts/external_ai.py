"""統括セッションから別の AI CLI（Codex CLI / Gemini CLI / Claude Code CLI）を起動・再開する補助スクリプト。

主な役目：
1. hub/profile.md の「使う AI」の表を読み、対象の AI と役（作業 / レビュー）が許可されているかを確かめる。
2. 表の「起動の既定（cli / manual）」を返す（--check-profile）。
3. 許可済みの AI について、指定フォルダで非対話 CLI を起動（初回 / --resume <session_id>）し、
   返ってきたセッション ID と最終応答を統一フォーマット（テキストまたは --json）で返す。

使い方：
  # 許可と起動の既定（cli / manual）だけ確認する（実行しない）
  python -X utf8 harness/scripts/external_ai.py --ai codex --role review --check-profile

  # 初回起動（レビュー用の空フォルダで実行）
  python -X utf8 harness/scripts/external_ai.py --ai codex --role review --cwd /path/to/empty-dir \
      --prompt "<hub>/hub/briefs/rev-arg.md を読んで、その指示に従って始めてください。"

  # 同じセッションを再開（再レビューや、実装の未決事項への回答伝達）
  python -X utf8 harness/scripts/external_ai.py --ai codex --role review --cwd /path/to/empty-dir \
      --resume <session_id> --prompt "修正しました。最新の差分を再確認して報告に追記してください。"
"""
from __future__ import annotations

import sys

if sys.version_info < (3, 10):
    sys.exit("external_ai: Python 3.10 以降が要る（いまは %d.%d）" % sys.version_info[:2])

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
_keep_bc, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    from hub_common import fs_path
finally:
    sys.dont_write_bytecode = _keep_bc

DEFAULT_HUB = Path(__file__).resolve().parents[2]
SUPPORTED_AIS = ("codex", "gemini", "claude")

AI_ALIASES = {
    "codex": ("codex", "openai codex"),
    "gemini": ("gemini", "gemini cli", "gemini-cli"),
    "claude": ("claude", "claude code", "claude-code"),
}
ROLE_KEYWORDS = {
    "review": ("レビュー", "review", "すべて", "全て", "全"),
    "work": ("作業", "実装", "解析", "論旨", "文献", "発表", "試行", "work", "すべて", "全て", "全"),
}
EMPTY_CELLS = {"", "-", "—", "―", "–", "なし", "（なし）", "(なし)", "未設定", "none", "n/a"}


def _clean_cell(cell: str) -> str:
    return cell.strip().strip("*`").strip()


def _parse_section_table(text: str, heading: str) -> tuple[list[str], list[list[str]]]:
    """指定した「## <heading>」節の中にある最初の Markdown 表を (見出し, 行の並び) で返す。"""
    lines = text.splitlines()
    sec_lines = []
    in_sec = False
    for line in lines:
        if line.startswith("## "):
            if in_sec:
                break
            if line.strip() == f"## {heading}":
                in_sec = True
                continue
        elif in_sec:
            sec_lines.append(line)

    fence = False
    i, n = 0, len(sec_lines)
    while i < n:
        s = sec_lines[i].strip()
        if s.startswith(("```", "~~~")):
            fence = not fence
            i += 1
            continue
        if not fence and s.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|?\s*$", sec_lines[i + 1].strip()):
            headers = [c.strip() for c in s.strip("|").split("|")]
            rows = []
            j = i + 2
            while j < n:
                rs = sec_lines[j].strip()
                if not rs.startswith("|"):
                    break
                rows.append([c.strip() for c in rs.strip("|").split("|")])
                j += 1
            return headers, rows
        i += 1
    return [], []


def _col_index(headers: list[str], prefix: str) -> int | None:
    for idx, h in enumerate(headers):
        if h == prefix or h.startswith(prefix + "（"):
            return idx
    return None


def _normalize_launch_mode(val: str) -> str:
    v = _clean_cell(val).lower()
    if not v or "{{" in v or v in EMPTY_CELLS:
        return ""
    if "cli" in v or "自動" in v:
        return "cli"
    if "manual" in v or "手動" in v:
        return "manual"
    return ""


def _ai_matches(cell: str, ai: str) -> bool:
    low = _clean_cell(cell).lower()
    if not low or "{{" in low or low in EMPTY_CELLS:
        return False
    return any(alias in low for alias in AI_ALIASES[ai])


def _role_allowed(role_cell: str, role: str) -> bool:
    low = _clean_cell(role_cell).lower()
    if not low or "{{" in low or low in EMPTY_CELLS:
        return False
    return any(kw in low for kw in ROLE_KEYWORDS[role])


def parse_allowed_ais(hub: Path) -> list[dict]:
    """hub/profile.md の「使う AI」の表を読む（旧 5 列形式でも後方互換で読める）。"""
    prof = hub / "hub" / "profile.md"
    if not fs_path(prof).is_file():
        return []
    try:
        text = fs_path(prof).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return []

    headers, rows = _parse_section_table(text, "使う AI")
    if not headers:
        return []
    ai_i = _col_index(headers, "AI")
    if ai_i is None:
        ai_i = 0
    role_i = _col_index(headers, "役")
    if role_i is None:
        role_i = 1
    launch_i = _col_index(headers, "起動の既定")
    map_i = _col_index(headers, "読み替えの場所")
    deny_i = _col_index(headers, "渡さないもの")
    perm_i = _col_index(headers, "許可")

    out = []
    for r in rows:
        if len(r) <= ai_i:
            continue
        name = _clean_cell(r[ai_i])
        if not name or "{{" in name or name.lower() in EMPTY_CELLS:
            continue
        out.append({
            "name": name,
            "roles": _clean_cell(r[role_i]) if role_i < len(r) else "",
            "launch_default": _normalize_launch_mode(r[launch_i]) if launch_i is not None and launch_i < len(r) else "",
            "mapping_path": _clean_cell(r[map_i]) if map_i is not None and map_i < len(r) else "",
            "forbidden": _clean_cell(r[deny_i]) if deny_i is not None and deny_i < len(r) else "",
            "permission": _clean_cell(r[perm_i]) if perm_i is not None and perm_i < len(r) else "",
        })
    return out


def check_ai_permission(hub: Path, ai: str, role: str) -> dict:
    """指定 AI が hub/profile.md の「使う AI」で許可されているかと起動の既定を返す。"""
    entries = parse_allowed_ais(hub)
    matched = [e for e in entries if _ai_matches(e["name"], ai)]
    if not matched:
        return {
            "allowed": False,
            "reason": (
                f"`{ai}` は `hub/profile.md` の「使う AI」の表に載っていません。"
                "先に研究者の許可を取り、表に 1 行足してから起動してください（CLAUDE.md の「ハブを公開しない」）。"
            ),
            "launch_default": "",
            "entry": None,
        }
    for e in matched:
        if _role_allowed(e["roles"], role):
            return {
                "allowed": True,
                "reason": "",
                "launch_default": e["launch_default"],
                "entry": e,
            }
    role_ja = "レビュー" if role == "review" else "作業"
    return {
        "allowed": False,
        "reason": (
            f"`{matched[0]['name']}` は `hub/profile.md` の「使う AI」にありますが、"
            f"「役」（現在：{matched[0]['roles'] or '空'}）に「{role_ja}」が含まれていません。"
            "先に研究者に確認してから起動してください。"
        ),
        "launch_default": matched[0]["launch_default"],
        "entry": matched[0],
    }


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))
    except OSError:
        return False


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        c = Path(os.path.realpath(str(child)))
        p = Path(os.path.realpath(str(parent)))
        c.relative_to(p)
        return True
    except (OSError, ValueError):
        return False


def build_command(
    ai: str,
    cwd: Path,
    hub: Path,
    resume_id: str | None = None,
    extra_args: list[str] | None = None,
    cli_bin: str | None = None,
    skip_git_check: bool | None = None,
) -> list[str]:
    """各 AI CLI の非対話起動／再開コマンド列を組み立てる。
    指示文（prompt）は Windows の .cmd シムでの改行切り詰めや引用符崩れを防ぐため、
    どの CLI でも標準入力（stdin）経由で渡す。"""
    extras = list(extra_args or [])
    exe = cli_bin or ai
    need_hub_dir = not _same_dir(cwd, hub)

    if ai == "codex":
        # レビュー用の空フォルダなど git 管理外のフォルダでは --skip-git-repo-check を付ける
        no_git = skip_git_check if skip_git_check is not None else not fs_path(cwd / ".git").exists()
        if resume_id:
            cmd = [exe, "exec", "resume", resume_id, "--json"]
            if no_git:
                cmd.append("--skip-git-repo-check")
            if need_hub_dir:
                cmd += ["--add-dir", str(hub)]
            cmd += [*extras, "-"]
            return cmd
        cmd = [exe, "exec", "-C", str(cwd), "--json"]
        if no_git:
            cmd.append("--skip-git-repo-check")
        if need_hub_dir:
            cmd += ["--add-dir", str(hub)]
        cmd += [*extras, "-"]
        return cmd

    if ai == "gemini":
        cmd = [exe]
        if resume_id:
            cmd += ["--resume", resume_id]
        cmd += ["--output-format", "stream-json"]
        if need_hub_dir:
            cmd += ["--include-directories", str(hub)]
        cmd += extras
        return cmd

    if ai == "claude":
        cmd = [exe]
        if resume_id:
            cmd += ["--resume", resume_id]
        cmd += ["-p", "--output-format", "json"]
        if need_hub_dir:
            cmd += ["--add-dir", str(hub)]
        cmd += extras
        return cmd

    raise ValueError(f"未対応の AI：{ai}")


def _iter_json_objects(stdout: str):
    """JSONL（1 行 1 JSON）または単一 JSON オブジェクトを順に返す。"""
    s = stdout.strip()
    if not s:
        return
    if s.startswith("{"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                yield obj
                return
        except json.JSONDecodeError:
            pass
    for line in stdout.splitlines():
        ls = line.strip()
        if not ls.startswith("{"):
            continue
        try:
            obj = json.loads(ls)
            if isinstance(obj, dict):
                yield obj
        except json.JSONDecodeError:
            continue


def parse_codex_output(stdout: str) -> tuple[str | None, str]:
    """Codex CLI (`codex exec --json`) の JSONL から (thread_id, 最終応答) を抽出する。"""
    session_id = None
    messages = []
    for obj in _iter_json_objects(stdout):
        t = obj.get("type")
        if not session_id:
            sid = obj.get("thread_id") or obj.get("session_id")
            if isinstance(sid, str) and sid.strip():
                session_id = sid.strip()
        if t == "item.completed":
            item = obj.get("item")
            if isinstance(item, dict) and item.get("type") in ("agent_message", "message"):
                txt = item.get("text")
                if isinstance(txt, str) and txt.strip():
                    messages.append(txt.strip())
        elif isinstance(obj.get("result"), str) and obj["result"].strip():
            messages.append(obj["result"].strip())
    last_msg = messages[-1] if messages else stdout.strip()
    return session_id, last_msg


def parse_gemini_output(stdout: str) -> tuple[str | None, str]:
    """Gemini CLI (`--output-format stream-json` / `json`) から (session_id, 最終応答) を抽出する。"""
    session_id = None
    chunks = []
    fallback_response = ""
    for obj in _iter_json_objects(stdout):
        t = obj.get("type")
        if not session_id:
            sid = obj.get("session_id")
            if isinstance(sid, str) and sid.strip():
                session_id = sid.strip()
        if t == "message" and obj.get("role") == "assistant":
            c = obj.get("content")
            if isinstance(c, str):
                chunks.append(c)
        elif isinstance(obj.get("response"), str) and obj["response"].strip():
            fallback_response = obj["response"].strip()
    if chunks:
        last_msg = "".join(chunks).strip()
    elif fallback_response:
        last_msg = fallback_response
    else:
        last_msg = stdout.strip()
    return session_id, last_msg


def parse_claude_output(stdout: str) -> tuple[str | None, str]:
    """Claude Code CLI (`-p --output-format json` / `stream-json`) から (session_id, 最終応答) を抽出する。"""
    session_id = None
    results = []
    for obj in _iter_json_objects(stdout):
        if not session_id:
            sid = obj.get("session_id")
            if isinstance(sid, str) and sid.strip():
                session_id = sid.strip()
        if isinstance(obj.get("result"), str) and obj["result"].strip():
            results.append(obj["result"].strip())
        elif obj.get("type") == "assistant":
            msg = obj.get("message")
            if isinstance(msg, dict):
                content = msg.get("content")
                if isinstance(content, list):
                    texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
                    joined = "".join(texts).strip()
                    if joined:
                        results.append(joined)
    last_msg = results[-1] if results else stdout.strip()
    return session_id, last_msg


def parse_output(ai: str, stdout: str) -> tuple[str | None, str]:
    if ai == "codex":
        return parse_codex_output(stdout)
    if ai == "gemini":
        return parse_gemini_output(stdout)
    if ai == "claude":
        return parse_claude_output(stdout)
    return None, stdout.strip()


def run_external_ai(
    ai: str,
    role: str,
    hub: Path,
    cwd: Path,
    prompt: str,
    resume_id: str | None = None,
    extra_args: list[str] | None = None,
    cli_bin: str | None = None,
    dry_run: bool = False,
    timeout: int | None = None,
) -> dict:
    """許可確認のうえ外部 AI CLI を実行（または --dry-run）し、統一結果を返す。"""
    perm = check_ai_permission(hub, ai, role)
    warnings = []
    if not perm["allowed"]:
        return {
            "ok": False,
            "blocked": True,
            "error": perm["reason"],
            "ai": ai,
            "role": role,
            "launch_default": perm["launch_default"],
            "returncode": 2,
        }

    if not fs_path(cwd).is_dir():
        return {
            "ok": False,
            "blocked": False,
            "error": f"作業フォルダが見つかりません：{cwd}",
            "ai": ai,
            "role": role,
            "launch_default": perm["launch_default"],
            "returncode": 2,
        }

    if role == "review" and _is_inside(cwd, hub):
        warnings.append(
            "レビューの作業フォルダがハブの中にあります（harness/roles/review.md ではハブの外の空フォルダを推奨）。"
        )

    cmd = build_command(
        ai=ai,
        cwd=cwd,
        hub=hub,
        resume_id=resume_id,
        extra_args=extra_args,
        cli_bin=cli_bin,
    )

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "ai": ai,
            "role": role,
            "mode": "resume" if resume_id else "start",
            "launch_default": perm["launch_default"],
            "cwd": str(cwd),
            "hub": str(hub),
            "command": cmd,
            "warnings": warnings,
            "returncode": 0,
        }

    # Windows の .cmd / .bat シム（npm 経由の codex / gemini 等）を shell=False で安全に起動するため実行パスを解決
    resolved_exe = shutil.which(cmd[0])
    if resolved_exe is None:
        return {
            "ok": False,
            "blocked": False,
            "error": f"`{cmd[0]}` コマンドが見つかりません。PATH またはインストール状態を確認してください。",
            "ai": ai,
            "role": role,
            "launch_default": perm["launch_default"],
            "command": cmd,
            "warnings": warnings,
            "returncode": 127,
        }
    run_cmd = [resolved_exe, *cmd[1:]]

    try:
        proc = subprocess.run(
            run_cmd,
            cwd=str(cwd),
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "blocked": False,
            "error": f"`{ai}` の実行がタイムアウトしました（{timeout} 秒）。",
            "ai": ai,
            "role": role,
            "launch_default": perm["launch_default"],
            "command": cmd,
            "warnings": warnings,
            "returncode": 124,
        }
    except OSError as e:
        return {
            "ok": False,
            "blocked": False,
            "error": f"`{ai}` の起動に失敗しました：{e}",
            "ai": ai,
            "role": role,
            "launch_default": perm["launch_default"],
            "command": cmd,
            "warnings": warnings,
            "returncode": 1,
        }

    session_id, last_message = parse_output(ai, proc.stdout or "")
    if not session_id and resume_id:
        session_id = resume_id
    stderr_lines = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()]
    stderr_tail = "\n".join(stderr_lines[-20:])

    return {
        "ok": proc.returncode == 0,
        "dry_run": False,
        "ai": ai,
        "role": role,
        "mode": "resume" if resume_id else "start",
        "launch_default": perm["launch_default"],
        "cwd": str(cwd),
        "hub": str(hub),
        "session_id": session_id,
        "last_message": last_message,
        "command": cmd,
        "warnings": warnings,
        "stderr_tail": stderr_tail,
        "returncode": proc.returncode,
    }


def _render_text(res: dict) -> str:
    lines = []
    if res.get("warnings"):
        for w in res["warnings"]:
            lines.append(f"[注意] {w}")
    if res.get("check_profile"):
        st = "許可済み" if res["allowed"] else "未許可"
        lines.append(f"AI：{res['ai']}（役：{res['role']}）→ {st}")
        lines.append(f"起動の既定：{res['launch_default'] or '未設定（初回に研究者へ確認）'}")
        if res.get("entry"):
            e = res["entry"]
            lines.append(f"読み替えの場所：{e['mapping_path'] or '（未作成）'}")
            lines.append(f"渡さないもの：{e['forbidden'] or 'なし'}")
        if res.get("reason"):
            lines.append(f"理由：{res['reason']}")
        return "\n".join(lines)

    if not res.get("ok"):
        lines.append(f"[失敗] {res.get('error') or '終了コード ' + str(res.get('returncode'))}")
        if res.get("stderr_tail"):
            lines.append("--- stderr ---")
            lines.append(res["stderr_tail"])
        return "\n".join(lines)

    if res.get("dry_run"):
        lines.append(f"[dry-run] AI={res['ai']} role={res['role']} mode={res['mode']}")
        lines.append(f"cwd: {res['cwd']}")
        lines.append(f"cmd: {res['command']}")
        return "\n".join(lines)

    lines.append(f"[完了] AI={res['ai']} role={res['role']} mode={res['mode']}")
    lines.append(f"session_id: {res.get('session_id') or '（取得できず）'}")
    if res.get("last_message"):
        lines.append("--- 最終応答 ---")
        lines.append(res["last_message"])
    if res.get("stderr_tail"):
        lines.append("--- stderr（末尾） ---")
        lines.append(res["stderr_tail"])
    return "\n".join(lines)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ai", required=True, choices=SUPPORTED_AIS, help="起動する外部 AI CLI（codex / gemini / claude）")
    ap.add_argument("--role", default="review", choices=("review", "work"), help="作業の種類（review または work）")
    ap.add_argument("--hub", type=Path, default=DEFAULT_HUB, help="研究ハブのパス（既定はこのスクリプトが属するハブ）")
    ap.add_argument("--cwd", type=Path, help="AI を起動する作業フォルダ（レビューならハブ外の空フォルダ）")
    ap.add_argument("--prompt", help="AI へ渡す指示文")
    ap.add_argument("--prompt-file", type=Path, help="指示文を書いた UTF-8 ファイル（複数行や引用を含むとき推奨）")
    ap.add_argument("--resume", dest="resume_id", help="再開する既存セッションの ID（再レビューや回答伝達）")
    ap.add_argument("--extra-arg", action="append", default=[], help="CLI へそのまま追加する引数（複数回指定可）")
    ap.add_argument("--cli-bin", help="CLI の実行ファイル名を上書き（テストや独自パス用）")
    ap.add_argument("--timeout", type=int, default=None, help="タイムアウト秒数（省略時は無制限）")
    ap.add_argument("--check-profile", action="store_true", help="hub/profile.md の許可状態と起動の既定だけを確認して終わる")
    ap.add_argument("--dry-run", action="store_true", help="許可確認とコマンド構築だけを行い、CLI は実行しない")
    ap.add_argument("--json", action="store_true", help="結果を JSON で出力する")
    a = ap.parse_args()

    hub = a.hub.resolve()
    if a.check_profile:
        perm = check_ai_permission(hub, a.ai, a.role)
        out = {
            "check_profile": True,
            "ai": a.ai,
            "role": a.role,
            **perm,
        }
        if a.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(_render_text(out))
        sys.exit(0 if perm["allowed"] else 2)

    prompt = a.prompt
    if a.prompt_file:
        try:
            prompt = fs_path(a.prompt_file).read_text(encoding="utf-8-sig")
        except OSError as e:
            sys.exit(f"external_ai: --prompt-file を読めない：{e}")
    if not prompt:
        sys.exit("external_ai: --prompt または --prompt-file が必要です")
    if not a.cwd:
        sys.exit("external_ai: --cwd（起動する作業フォルダ）が必要です")

    res = run_external_ai(
        ai=a.ai,
        role=a.role,
        hub=hub,
        cwd=a.cwd.resolve(),
        prompt=prompt,
        resume_id=a.resume_id,
        extra_args=a.extra_arg,
        cli_bin=a.cli_bin,
        dry_run=a.dry_run,
        timeout=a.timeout,
    )
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(_render_text(res))
    sys.exit(res.get("returncode", 1))


if __name__ == "__main__":
    main()
