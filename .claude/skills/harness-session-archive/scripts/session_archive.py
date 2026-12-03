"""Claude Code の会話を、研究ハブに残す。

- 生の記録（JSONL）を records/sessions/raw/<会話の ID>.jsonl に写す（git の外。.gitignore）。
- 要約するための読める形を records/sessions/raw/digest/<会話の ID>.md に書く（git の外）。
- 要約のファイル records/sessions/<開始日>_<ID の先頭 8 文字>.md（git で管理）を用意・更新する。
- 一覧 records/sessions/README.md を作り直す。

秘匿値マスキングは archive_redact.py、時刻・時差パースは archive_time.py、
JSONL パース・分岐持ち主判定・digest 生成は archive_parse.py に分離し、
互換性のため本モジュールからも公開シンボルを再エクスポートする。

使い方:
  python -X utf8 session_archive.py            （全部を更新。変わった会話だけを読み直す）
  python -X utf8 session_archive.py --pending  （更新して、要約が要る会話を出す）
  python -X utf8 session_archive.py --hook     （Claude Code のフックから。失敗しても 0 で終わる）
  python -X utf8 session_archive.py --list     （対象の会話を一覧するだけ。何も書かず、ロックも取らない）
"""
import sys

# 古い Python では、この先の書き方を読めずに分かりにくい失敗をするので、先に知らせて終わる（フックでは何も言わずに終わる）
if sys.version_info < (3, 10):
    if "--hook" in sys.argv:
        sys.exit(0)
    sys.exit("session_archive: Python 3.10 以降が要る（いまは %d.%d）" % sys.version_info[:2])

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

HUB = Path(__file__).resolve().parents[4]
_SCRIPTS_DIR = str(HUB / "harness" / "scripts")
_SELF_DIR = str(Path(__file__).resolve().parent)
for _d in (_SCRIPTS_DIR, _SELF_DIR):
    if _d not in sys.path:
        sys.path.insert(0, _d)
_keep_bc, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    from hub_common import (
        COMMAND_TAGS,
        CONFLICT_RX,
        SKIP_PREFIXES,
        STALE_SEC,
        SUMMARY_FILE_RX,
        TEMP_RX,
        TEMP_STALE_SEC,
        HubLock,
        clean_temps,
        conflict_ok,
        encodable,
        encode_project as encode,
        fold_name,
        fs_path,
        keep_mode,
        local_time as local,
        main_hub_by_git_file as _main_hub_by_git_file,
        main_hub_of_worktree as _main_hub_of_worktree,
        make_temp,
        norm_path as norm,
        not_typed,
        replace,
        same_text,
        strip_long_prefix,
        strip_reminders,
        tag_text,
        write_target,
        write_text,
    )
    from archive_redact import (
        PEM_BEGIN_RX,
        PEM_BODY_RX,
        PEM_END_RX,
        PEM_MAX,
        SECRET,
        SECRET_MARK,
        demote,
        no_marker,
        one_line,
        quote,
        redact,
        redact_pem,
        table_cell,
    )
    from archive_time import (
        BIRTH_NEAR,
        BIRTH_SLACK,
        NOT_SUMMARIZED_RX,
        UNTIL_RX,
        UNTIL_TAIL_RX,
        _birth_instant,
        _instant,
        _offset,
        _until_match,
        birth_time,
        readable,
        summarized_until,
        until_instant,
        with_offset,
        zone_text,
    )
    from archive_parse import (
        BRIEF_RX,
        ask_text,
        copied_block,
        cut_cycles,
        drop_queued_twins,
        fallback_title,
        message_text,
        ownership,
        parse,
        part_item,
        render_digest,
        run_info,
        tool_result_text,
        tool_summary,
        user_text,
    )
finally:
    sys.dont_write_bytecode = _keep_bc

OUT = HUB / "records" / "sessions"
RAW = OUT / "raw"
DIGEST = RAW / "digest"
CACHE = RAW / ".index.json"
# 記録どうしのリンクのスクリプトと共有するロック。git の中（.git/）に置く（git に入らず、目にも触れない）
LOCK = (HUB / ".git" / "hub-scripts.lock") if (HUB / ".git").is_dir() else (HUB / "records" / ".hub-scripts.lock")
_LOCK = HubLock(LOCK, STALE_SEC)
CACHE_VERSION = 8  # 読み方を変えたら上げる。上がると、すべての会話を一度読み直す
CACHE_SAVE_EVERY, CACHE_SAVE_SEC = 25, 10  # 読み直した会話がこの数になるか、この秒数がたつごとに、途中までを控えに書く
SOURCES = HUB / "hub" / "session-sources.txt"
PROJECTS = Path.home() / ".claude" / "projects"
TRAILER = "Hub-Session"

CHORE_RX = re.compile(r"^chore\((sessions|links)\)!?:")


def load_sources():
    dirs, excludes = [], []
    sp = fs_path(SOURCES)
    if not sp.exists():
        return [str(HUB)], []
    # BOM 付きでも読めるように utf-8-sig。「#」は、行の最初の（空白でない）字のときだけ注釈とする
    # （パスの中の「 #」（…\My Research #2\code）で切らないため）
    try:
        src = sp.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:  # 別の文字コードで保存された（説明の行が化けても、パスの行は読める）
        src = sp.read_text(encoding="utf-8", errors="replace")
    for line in src.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            x = line[1:].split()
            if x:  # 「!」だけの行で、すべての会話を除いてしまわないように。後ろの説明は読み飛ばす
                excludes.append(x[0].strip("\"'"))
        else:
            # エクスプローラーの「パスのコピー」が付ける引用符を外し、~ を展開する
            dirs.append(os.path.expanduser(line.strip("\"'")))
    if str(HUB) not in dirs:
        dirs.insert(0, str(HUB))
    return dirs, excludes


def mtime(f: Path) -> float:
    try:
        return fs_path(f).stat().st_mtime
    except OSError:
        return -1.0


def candidate_files(dirs, extra=()):
    """会話のファイルと、走査でエラーが起きなかったか (ファイル一覧, scan_ok)。
    Claude Code のフォルダにあるものを優先し、消えたもの（既定で 30 日）はハブに写した生の記録を使う。
    extra は、名前によらずに探すフォルダ（フックの標準入力の transcript_path があるフォルダ）。"""
    files = {}
    folders = []
    scan_ok = True
    if fs_path(PROJECTS).exists():
        encs = [fold_name(encode(d)) for d in dirs]  # Windows ではフォルダの名前の大文字・小文字がそろわないことがある
        try:
            folders = [Path(strip_long_prefix(str(p))) for p in fs_path(PROJECTS).iterdir()
                       if any(fold_name(p.name) == e or fold_name(p.name).startswith(e + "-") for e in encs)
                       and fs_path(p).is_dir()]
        except OSError:
            folders = []
            scan_ok = False
    seen = {norm(str(p)) for p in folders}
    for p in extra:
        np = norm(str(p))
        if np not in seen:
            folders.append(Path(strip_long_prefix(str(p))))
            seen.add(np)
    for p in folders:
        try:
            found = [Path(strip_long_prefix(str(f))) for f in fs_path(p).glob("*.jsonl")]
        except OSError:
            scan_ok = False
            continue
        for f in found:
            old = files.get(f.stem)  # 同じ会話が二つのフォルダにあれば、新しい方を使う
            if old is None or mtime(f) > mtime(old):
                files[f.stem] = f
    if fs_path(RAW).exists():
        try:
            for f in fs_path(RAW).glob("*.jsonl"):
                files.setdefault(f.stem, Path(strip_long_prefix(str(f))))
        except OSError:
            scan_ok = False
    return list(files.values()), scan_ok


def hook_transcript_dir(data: str):
    """フックの標準入力（Claude Code が渡す JSON）の transcript_path から、会話のファイルのあるフォルダを返す。"""
    try:
        d = json.loads(data.lstrip(chr(0xFEFF)))  # 先頭の BOM を外す
        t = d.get("transcript_path") if isinstance(d, dict) else None
        if isinstance(t, str) and t.strip():
            p = Path(os.path.expanduser(t.strip()))
            if fs_path(p).is_file():
                return p.parent
    except Exception:  # 形の違う入力は無視する
        pass
    return None


def hub_commit_map():
    """会話の ID → その会話のハブのコミット（「短い ID 日付 件名」）。git log は 1 回だけ起動する。
    git が動かなかったときは None（要約の冒頭の囲みを、空の一覧で書き直さないため）。"""
    try:
        r = subprocess.run(["git", "-c", "i18n.logOutputEncoding=UTF-8", "-C", str(HUB), "log", "--all",
                            "--date=short", "--format=%x1e%h %ad%x1f%s%x1f%B"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if r.returncode != 0:
        return None
    found = {}
    trailer_rx = re.compile(rf"^{TRAILER}:\s*(\S+)\s*$", re.M)
    for rec in (r.stdout or "").split("\x1e"):
        parts = rec.split("\x1f", 2)
        if len(parts) < 3:
            continue
        head, subject, body = parts[0].strip(), parts[1].strip(), parts[2]
        if CHORE_RX.match(subject):
            continue
        for sid in trailer_rx.findall(body):
            found.setdefault(sid, []).append(f"{head} {subject}")
    return found


AUTO_START = "<!-- auto:start（harness-session-archive が作る。人も Claude も直接書き換えない） -->"
AUTO_START_RX = re.compile(r"^<!-- auto:start[^>\n]*-->[ \t]*$", re.M)
AUTO_END = "<!-- auto:end -->"
AUTO_END_RX = re.compile(r"^<!-- auto:end -->[ \t]*$", re.M)
AUTO_LINE_RX = re.compile(r"^- (?:会話の ID|作業ディレクトリ|期間|分岐元|生の記録|読める形)："
                          rf"|^- この会話でのハブのコミット（{re.escape(TRAILER)}）：[ \t]*$|^  - ")
BROKEN_AUTO = "冒頭の囲みが崩れている"
AUTO_ID_RX = re.compile(r"^- 会話の ID：`([^`\n]+)`", re.M)


def find_auto(text: str):
    """要約の冒頭の囲みを探す。戻り値：(始まり, 終わり) の位置、None（囲みが無い）、"broken"（崩れている）。"""
    off, fence, start, conf, pre_conflict = 0, False, None, [], False
    lines = text.split("\n")
    for k, line in enumerate(lines):
        if start is None:
            if line.lstrip().startswith(("```", "~~~")):
                fence = not fence
            elif not fence:
                if AUTO_START_RX.match(line):
                    start = off
                elif AUTO_END_RX.match(line):
                    return "broken"
                elif line.startswith("## "):
                    return "broken" if _marker_outside_code(text) else None
                elif CONFLICT_RX.match(line):
                    pre_conflict = True
        else:
            if AUTO_END_RX.match(line):
                if conf and not conflict_ok(conf):
                    return "broken"
                if pre_conflict or _marker_before_heading(lines[k + 1:]):
                    return "broken"
                return start, off + len(line)
            if CONFLICT_RX.match(line):
                conf.append(line)
            elif line.strip() and not AUTO_LINE_RX.match(line):
                return "broken"
        off += len(line) + 1
    return "broken" if start is not None or _marker_outside_code(text) else None


def summary_ids(text: str):
    """要約の冒頭の囲みの「会話の ID」の値の並び。囲みが無ければ空。"""
    b = find_auto(text)
    if b is None:
        return []
    if b == "broken":
        m = re.search(r"^## ", text, re.M)
        region = text[: m.start()] if m else text
    else:
        region = text[b[0]:b[1]]
    return AUTO_ID_RX.findall(region)


def insert_auto(text: str, block: str) -> str:
    """囲みの無い要約に、新しい囲みを入れる。"""
    if text.startswith("# "):
        head, _, rest = text.partition("\n")
        if not rest:
            return f"{head}\n\n{block}\n"
        return f"{head}\n\n{block}\n" + ("" if rest.startswith("\n") else "\n") + rest
    if not text:
        return block + "\n"
    return block + "\n" + ("" if text.startswith("\n") else "\n") + text


def _marker_outside_code(text: str) -> bool:
    fence = False
    for line in text.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and (AUTO_START_RX.match(line) or AUTO_END_RX.match(line)):
            return True
    return False


def _marker_before_heading(lines) -> bool:
    fence = False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence:
            if line.startswith("## "):
                return False
            if AUTO_START_RX.match(line) or AUTO_END_RX.match(line) or CONFLICT_RX.match(line):
                return True
    return False


SUMMARY_BODY = """
- 要約した範囲：（要約待ち）

## 何をした会話か

## 流れ

## 決まったこと

## 未決のまま残ったこと

## 作ったもの・変えたもの

## 関連
"""


def read_or_none(path: Path):
    """UTF-8 で読む。読めない（UTF-8 でない、開けない）ときは None。"""
    try:
        return fs_path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None


def summary_body():
    """要約のひな形。研究の層（hub/templates/session-summary.md）があればそちらを使う。"""
    for c in (HUB / "hub" / "templates" / "session-summary.md", HUB / "harness" / "templates" / "session-summary.md"):
        t = read_or_none(c) if fs_path(c).exists() else None
        if t is not None:
            return "\n" + t.lstrip("\n")
    return SUMMARY_BODY


def auto_block(s, r, parent, commits):
    L = [AUTO_START,
         f"- 会話の ID：`{s['id']}`",
         f"- 作業ディレクトリ：`{s.get('cwd') or '不明'}`"]
    if r["first"] and r["last"]:
        a, b = with_offset(r["first"]), with_offset(r["last"])
        if a[16:] == b[16:]:
            a = a[:16]
        L.append(f"- 期間：{a} 〜 {b}")
    if parent:
        L.append(f"- 分岐元：[{no_marker(one_line(redact(parent['title']), 200))}]({parent['file']})")
    L += [f"- 生の記録：`records/sessions/raw/{s['id']}.jsonl`（git の外。この PC だけ）",
          f"- 読める形：`records/sessions/raw/digest/{s['id']}.md`（git の外）"]
    if commits:
        L.append(f"- この会話でのハブのコミット（{TRAILER}）：")
        L += [f"  - {no_marker(c)}" for c in commits]
    L.append(AUTO_END)
    return "\n".join(L)


def main_hub_of_worktree():
    return _main_hub_of_worktree(HUB)


def main_hub_by_git_file():
    return _main_hub_by_git_file(HUB)


def acquire_lock(wait=120):
    _LOCK.path = LOCK
    return _LOCK.acquire(wait)


def lock_owner():
    _LOCK.path = LOCK
    return _LOCK.owner()


def release_lock():
    _LOCK.path = LOCK
    _LOCK.release()


def keep_lock():
    _LOCK.path = LOCK
    _LOCK.keep()


def copy_file(src: Path, dst: Path):
    """生の記録を写す。一時ファイルに写してから入れ替える。"""
    dst = write_target(dst)
    fd, tmp = make_temp(dst.parent)
    os.close(fd)
    try:
        shutil.copy2(fs_path(src), tmp)
        keep_mode(tmp, dst)
        replace(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_cache():
    try:
        c = json.loads(fs_path(CACHE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(c, dict):
        return {}
    if c.get("_v") != CACHE_VERSION:
        return {k: {"key": [], "birth": v["birth"]} for k, v in c.items()
                if isinstance(v, dict) and isinstance(v.get("birth"), (int, float)) and not isinstance(v["birth"], bool)}
    return {k: v for k, v in c.items() if k == "_v" or (isinstance(v, dict) and isinstance(v.get("key"), list))}


ROW_RX = re.compile(r"^\| (?P<when>[^|]*) \|.*\| `(?P<id>[0-9a-f]{8})` \| \[(?P<file>[^\]]+)\]\(")
UNREADABLE_STATE = "読めない（UTF-8 で保存し直す）"
NO_OWN = "自分の発言なし"
CLASH = "先頭 8 文字が同じ別の会話の要約がある"
LINKLESS_RX = re.compile(r"^\| (?P<when>[^|]*) \|.*\| `(?P<id>[0-9a-f]{8})` \| (?P<kind>%s|%s)"
                         % (re.escape(NO_OWN), re.escape(CLASH)))


def row_key(when: str, line: str):
    m = re.search(r"\| `([0-9a-f]{8})` \|", line)
    return (when or chr(0xFFFF), m.group(1) if m else "", line)


def other_rows(sessions, excludes, seen8, seen_ids, used, skipped):
    """一覧の、いまの会話以外の行（並べる鍵, 行）。records/sessions/ にある要約のファイルの全部を載せる。"""
    cur_ids = {s["id"] for s in sessions}
    cur8 = {s["id"][:8] for s in sessions}
    prev, linkless = {}, {}
    idx = OUT / "README.md"
    for line in ((read_or_none(idx) or "").splitlines() if fs_path(idx).exists() else []):
        m = ROW_RX.match(line)
        if m and UNREADABLE_STATE not in line:
            body = line.rstrip().rstrip("|").rstrip()
            k = body.rindex("|")
            prev.setdefault(m.group("file"), []).append((m.group("when").strip(), body[:k], body[k + 1:].strip()))
            continue
        m = LINKLESS_RX.match(line)
        if m:
            linkless[(m.group("id"), m.group("kind"))] = (m.group("when").strip(), line.rstrip())
    out = []
    on_disk8 = set()
    file_ids = {}
    for p in sorted(Path(strip_long_prefix(str(x))) for x in fs_path(OUT).glob("*.md")):
        m = SUMMARY_FILE_RX.match(p.name)
        if not m:
            continue
        day, id8 = m.groups()
        on_disk8.add(id8)
        if p.name in used:
            continue
        text = read_or_none(p)
        ids = summary_ids(text) if text is not None else []
        file_ids.setdefault(id8, set()).update(ids)
        if ids:
            if any(i.startswith(x) for i in ids for x in excludes):
                continue
        elif any(id8.startswith(x[:8]) for x in excludes):
            continue
        if id8 in cur8 and (not ids or set(ids) & cur_ids):
            continue
        seen = any(i in seen_ids for i in ids) if ids else id8 in seen8
        if seen:
            note = "（この PC では対象の外の会話）"
        elif text is not None and not ids:
            note = "（他 AI・手動の要約）"
        else:
            note = "（この PC に会話の記録なし）"
        if text is None:
            skipped.append((p.name, "読めない（UTF-8 でない、開けない）"))
            out.append((day, f"| {day} | （読めない）{note} | `{id8}` | [{p.name}]({p.name}) | {UNREADABLE_STATE} |"))
            continue
        state = "要約しない" if NOT_SUMMARIZED_RX.search(text) else (summarized_until(text) or "未要約")
        cands = prev.get(p.name, [])
        if cands:
            fit = [c for c in cands if c[2] == state or c[2].startswith(state + "（")]
            if fit:
                when, head, cell = max(fit, key=lambda c: len(c[2]))
                if seen:
                    cell = state
            else:
                (when, head, _), cell = cands[-1], state
            out.append((when, f"{head}| {cell} |"))
            continue
        head = text.split("\n", 1)[0].strip()
        title = head[len("# 会話の要約："):] if head.startswith("# 会話の要約：") else ""
        title = table_cell(one_line(redact(title.strip() or p.stem), 200))
        out.append((day, f"| {day} | {title}{note} | `{id8}` | [{p.name}]({p.name}) | {state} |"))
    for (id8, kind), (when, line) in linkless.items():
        if id8 in cur8 or any(id8.startswith(x[:8]) and not (len(x) > 8 and any(i.startswith(x) for i in file_ids.get(id8, ())))
                              for x in excludes):
            continue
        if kind == NO_OWN and id8 in on_disk8:
            continue
        out.append((when, line))
    return out


def main():
    try:
        _main()
    finally:
        if _LOCK.held:
            release_lock()


def _main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--hook", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--pending", action="store_true")
    a = ap.parse_args()
    extra = []
    if a.hook:
        try:
            data = sys.stdin.read()
        except Exception:
            data = ""
        d = hook_transcript_dir(data or "")
        if d is not None:
            extra.append(d)
    if not (HUB / "hub").exists():
        return
    main_hub = main_hub_of_worktree()
    if main_hub is not None:
        if not a.hook:
            print(f"ハブのワークツリーの中なので、何もしない。元のハブのスクリプトを動かす：\n"
                  f"  python -X utf8 \"{main_hub / '.claude/skills/harness-session-archive/scripts/session_archive.py'}\" "
                  + " ".join(x for x in sys.argv[1:] if x != "--hook"))
        return
    dirs, excludes = load_sources()
    roots = [norm(d) for d in dirs]
    if not a.list:
        for d in (OUT, RAW, DIGEST):
            fs_path(d).mkdir(parents=True, exist_ok=True)
        if not acquire_lock(20 if a.hook else 120):
            if not a.hook:
                print(f"ほかの実行が終わらないので、何もしない（{LOCK} が残っていれば、動いている実行が無いことを確かめて消す）")
            return
        clean_temps((OUT, RAW, DIGEST))
    cache = load_cache()
    raw_dir_norm = norm(str(RAW))
    saving = {"n": 0, "t": time.time(), "err": None}

    def save_cache(final=False):
        if saving["err"] and not final:
            return
        cache["_v"] = CACHE_VERSION
        try:
            write_text(CACHE, json.dumps(cache, ensure_ascii=False))
            saving["err"] = None
        except OSError as e:
            saving["err"] = e.strerror or (str(e.args[0]) if e.args else type(e).__name__)
        saving["n"], saving["t"] = 0, time.time()

    def maybe_save_cache():
        if saving["n"] >= CACHE_SAVE_EVERY or (saving["n"] and time.time() - saving["t"] > CACHE_SAVE_SEC):
            save_cache()

    def in_scope(cwd):
        if not cwd:
            return False
        n = norm(cwd)
        return any(n == r or n.startswith(r + "\\") or n.startswith(r + "/") for r in roots)

    def take(f, sid):
        st = fs_path(f).stat()
        key = [st.st_size, int(st.st_mtime)]
        c = cache.get(sid)
        b = c.get("birth") if c else None
        known = isinstance(b, (int, float)) and not isinstance(b, bool)
        birth = b if known else (birth_time(st) if norm(str(f.parent)) != raw_dir_norm else None)

        def with_birth(e):
            if birth is not None:
                e["birth"] = birth
            return e

        if c and c.get("key") == key and not ("raw" in c and birth is not None and not known):
            if "raw" in c:
                if in_scope(c.get("cwd")):
                    return {"id": sid, "path": f, "parsed": None, **c}
                cache[sid] = with_birth({"key": key, "skip": True, "cwd": c.get("cwd"), "talk": True})
                return None
            if c.get("skip") and "cwd" in c and not (c.get("talk") and in_scope(c["cwd"])):
                with_birth(c)
                return None
        saving["n"] += 1
        p = parse(f, birth)
        talk = any(i["kind"] in ("user", "answer", "sent") for i in p["items"])
        if not talk or not in_scope(p["cwd"]):
            cache[sid] = with_birth({"key": key, "skip": True, "cwd": p["cwd"], "talk": talk})
            return None
        entry = {"key": key, "title": p["title"], "cwd": p["cwd"], "raw": p["raw"], "blk": p["blk"], "fl": p["fl"],
                 "uuids": [i["uuid"] for i in p["items"]], "ri": [i["ri"] for i in p["items"]],
                 "rt": {str(k): [x["ts"] for x in i["parts"]] for k, i in enumerate(p["items"]) if len(i.get("parts") or ()) > 1},
                 "kinds": [i["kind"] for i in p["items"]], "ts": [i["ts"] for i in p["items"]],
                 "te": [i.get("te") or i["ts"] for i in p["items"]], "changed": True}
        cache[sid] = with_birth(entry)
        return {"id": sid, "path": f, "parsed": p, **entry}

    sessions = []
    seen8 = set()
    seen_ids = set()
    failed = []
    cand, scan_ok = candidate_files(dirs, extra)
    for f in cand:
        keep_lock()
        if not a.list:
            maybe_save_cache()
        sid = f.stem
        seen8.add(sid[:8])
        seen_ids.add(sid)
        if any(sid.startswith(x) for x in excludes):
            continue
        try:
            s = take(f, sid)
        except Exception as e:
            cache.pop(sid, None)
            failed.append((str(f), f"読めなかった：{type(e).__name__}"))
            continue
        if s is None:
            continue
        sessions.append(s)
        if not a.list and (s["parsed"] is not None or not fs_path(RAW / f.name).exists()):
            try:
                if norm(str(f.parent)) != raw_dir_norm:
                    copy_file(f, RAW / f.name)
            except Exception as e:
                if sid in cache:
                    cache[sid].pop("key", None)
                failed.append((str(f), f"写せなかった：{type(e).__name__}"))

    if not a.hook:
        seen = [norm(v["cwd"]) for k, v in cache.items()
                if k in seen_ids and isinstance(v, dict) and isinstance(v.get("cwd"), str) and v["cwd"]]
        hub_n = norm(str(HUB))
        idle = [d for d, r0 in zip(dirs, roots) if r0 != hub_n
                and not any(c == r0 or c.startswith(r0 + "\\") or c.startswith(r0 + "/") for c in seen)]
        if idle:
            print("hub/session-sources.txt の次の行は、どの会話にも当たらなかった（まだ会話が無いか、パスが違う）：")
            for d in idle:
                print(f"  {d}")
        stems = [f.stem for f in cand]
        lone = [x for x in dict.fromkeys(excludes) if not any(s.startswith(x) for s in stems)]
        if lone:
            print("hub/session-sources.txt の次の「!」の行は、どの会話にも当たらなかった（ID が違うか、この PC に会話の記録が無い）：")
            for x in lone:
                print(f"  ! {x}")

    existing = {}
    for p in fs_path(OUT).glob("*_*.md"):
        n = p.name
        if len(n) > 12 and n[-12] == "_":
            existing.setdefault(n[-11:-3], []).append(n)

    def first_ts(s):
        return min((x for x in s["ts"] if x), default="")
    sessions.sort(key=lambda s: (first_ts(s), s["id"]))
    runs_of, chain_of = ownership(sessions)
    claimed = set()
    claimed8 = {}

    def pick_file(s, first):
        have = sorted(existing.get(s["id"][:8], []))
        clash = None
        for n in have:
            if n in claimed:
                clash = clash or n
                continue
            t = read_or_none(OUT / n)
            ids = summary_ids(t) if t is not None else []
            if ids and s["id"] not in ids:
                clash = clash or n
                continue
            return n, None
        if have:
            return None, clash
        if not first:
            return None, None
        if s["id"][:8] in claimed8:
            return None, claimed8[s["id"][:8]]
        n = f"{first:%Y-%m-%d}_{s['id'][:8]}.md"
        return (None, n) if n in claimed else (n, None)

    rows = {}
    for s in sessions:
        own = [run_info(s, *x) for x in runs_of[s["id"]]]
        ts_own = sorted(x[1] for x in own if x[1])
        te_own = sorted(x[2] for x in own if x[2])
        talk_own = sorted(x[1] for x in own if x[1] and x[3] in ("user", "answer"))
        sent_own = any(x[1] for x in own if x[3] == "sent")
        first = readable(ts_own)
        last = readable(reversed(te_own))
        s["own"] = own
        file, clash = pick_file(s, first if (talk_own or sent_own) else None)
        if file:
            claimed.add(file)
            claimed8.setdefault(s["id"][:8], file)
        rows[s["id"]] = {"id": s["id"], "title": s.get("title", ""), "first": first, "last": last,
                         "last_talk": readable(reversed(talk_own)), "talk": bool(talk_own) or sent_own,
                         "cwd": s.get("cwd"), "n_own": len(own), "file": file, "clash": clash}

    if a.list:
        for s in sessions:
            r = rows[s["id"]]
            when = f"{r['first']:%Y-%m-%d %H:%M}" if r["first"] else "（自分の発言なし）"
            print(f"{when}  {s['id'][:8]}  own={r['n_own']:5d}  {r['title'][:50]}")
        return

    parent_of = {s["id"]: next((o for o in chain_of[s["id"]] if rows[o]["file"]), None) for s in sessions}
    start_of = {s["id"]: first_ts(s) for s in sessions}
    cut = cut_cycles(parent_of, start_of)

    commits_of = hub_commit_map()
    git_ok = commits_of is not None
    commits_of = commits_of or {}
    skipped = []
    for s in sessions:
        keep_lock()
        maybe_save_cache()
        r = rows[s["id"]]
        po = parent_of.get(s["id"])
        parent = {"title": rows[po]["title"], "file": rows[po]["file"]} if po else None
        r["parent"] = parent
        if not r["file"]:
            cache[s["id"]].pop("changed", None)
            if r.get("clash"):
                skipped.append((r["clash"], f"{CLASH}。会話 {s['id']} の要約は作らない"))
            continue
        dg = DIGEST / f"{s['id']}.md"
        zone = zone_text(x[1] for x in s["own"])
        own_sig = hashlib.sha1(("\n".join(f"{k} {a_} {b_}" for k, a_, b_ in runs_of[s["id"]]) + "|" +
                                (parent["file"] if parent else "") + "|" + zone).encode("utf-8", "replace")).hexdigest()
        if s.get("changed") or not fs_path(dg).exists() or cache[s["id"]].get("own_sig") != own_sig:
            saving["n"] += 1
            try:
                p = s["parsed"] or parse(s["path"])
                items = [part_item(p["items"][k], a_, b_) for k, a_, b_ in runs_of[s["id"]]]
                write_text(dg, render_digest(p, items, parent["title"] if parent else None, zone))
                cache[s["id"]]["own_sig"] = own_sig
            except Exception as e:
                cache[s["id"]].pop("own_sig", None)
                failed.append((str(s["path"]), f"読める形を作れなかった：{type(e).__name__}"))
        out = OUT / r["file"]
        block = auto_block(s, r, parent, commits_of.get(s["id"], []))
        text = None
        if fs_path(out).exists():
            text = read_or_none(out)
            if text is None:
                skipped.append((r["file"], "読めない（UTF-8 でない、開けない）"))
                r["until"], r["pending"] = "読めない（UTF-8 で保存し直す）", False
                cache[s["id"]].pop("changed", None)
                continue
            b = find_auto(text)
            if b == "broken":
                skipped.append((r["file"], BROKEN_AUTO))
                r["broken"] = True
                new = text
            elif not git_ok:
                new = text
            elif b:
                new = text[: b[0]] + block + text[b[1]:]
            else:
                new = insert_auto(text, block)
        else:
            new = f"# 会話の要約：{no_marker(one_line(redact(r['title']), 200))}\n\n{block}\n{summary_body()}"
        if new != text:
            try:
                write_text(out, new)
            except OSError:
                skipped.append((r["file"], "書けなかった（次の実行でやり直す）"))
                r["until"], r["pending"] = "書けなかった（次の実行でやり直す）", False
                continue
        if NOT_SUMMARIZED_RX.search(new):
            r["until"], r["pending"] = "要約しない", False
            cache[s["id"]].pop("changed", None)
            continue
        until = summarized_until(new)
        r["until"] = until
        lt = r["last_talk"]
        ui = until_instant(new) if until is not None else None
        if until is None:
            r["pending"] = r["talk"]
        elif lt is None:
            r["pending"] = False
        elif ui is not None:
            sec = _until_match(new)[3] is not None
            r["pending"] = r["talk"] and lt.replace(microsecond=0, **({} if sec else {"second": 0})) > ui
        else:
            r["pending"] = r["talk"] and f"{lt:%Y-%m-%d %H:%M}" > until
        cache[s["id"]].pop("changed", None)

    rows_l = [rows[s["id"]] for s in sessions]
    kept = other_rows(sessions, excludes, seen8, seen_ids, {r["file"] for r in rows_l if r["file"]}, skipped)
    idx = ["# 会話の記録", "",
           "研究に関係する Claude Code の会話の要約。**履歴の記録**なので、書かれた決定はその時点のもの（現在の決定は `hub/decisions.md`）。",
           "", "- 対象：`hub/session-sources.txt` の作業ディレクトリで開いた会話",
           "- 要約は Claude が書く（`harness-session-archive`）。「要約が要る」の会話は、統括か、その会話自身が要約する",
           f"- 決定と会話のつながり：`hub/decisions.md` の「会話」の欄、またはコミットの `{TRAILER}:` の行",
           "- 生の記録（JSONL）と読める形：`records/sessions/raw/`（git の外。この PC だけ）", "",
           "| 開始 | 題 | 会話の ID | 要約 | 要約した範囲 |", "|---|---|---|---|---|"]
    lines = []
    for s in sessions:
        r = rows[s["id"]]
        when = f"{r['first']:%Y-%m-%d %H:%M}" if r["first"] else ""
        title = table_cell(one_line(redact(r["title"]), 200)) + ("（分岐）" if r.get("parent") else "")
        if r["file"]:
            link = f"[{r['file']}]({r['file']})"
            state = ((r.get("until") or "未要約") + ("（**要約が要る**）" if r.get("pending") else "")
                     + (f"（{BROKEN_AUTO}）" if r.get("broken") else ""))
        elif r.get("clash"):
            link, state = CLASH, "―"
        else:
            par = r.get("parent")
            link = f"{NO_OWN}。中身は [{par['file']}]({par['file']})" if par else NO_OWN
            state = "―"
        lines.append((when, f"| {when} | {title} | `{r['id'][:8]}` | {link} | {state} |"))
    idx += [line for _, line in sorted(lines + kept, key=lambda x: row_key(*x))]
    try:
        write_text(OUT / "README.md", "\n".join(idx) + "\n", bom_ok=False)
    except OSError:
        skipped.append(("README.md", "書けなかった（次の実行でやり直す）"))
    if scan_ok and fs_path(PROJECTS).exists():
        for k in list(cache):
            if k != "_v" and (k not in seen_ids or any(k.startswith(x) for x in excludes)):
                cache.pop(k, None)
    save_cache(final=True)
    pend = [r for r in rows_l if r.get("pending")]
    if a.pending:
        for r in pend:
            lt = r["last_talk"] or r["last"]
            print(f"{r['id'][:8]}  要約：records/sessions/{r['file']}  読める形：records/sessions/raw/digest/{r['id']}.md  "
                  f"要約した範囲：{r.get('until') or 'なし'}  最後の発言：{with_offset(lt) if lt else 'なし'}")
    elif not a.hook:
        print(f"会話 {len(rows_l)} 件を更新した。要約が要る会話：{len(pend)} 件（--pending で一覧）")
    if skipped and not a.hook:
        print("次の要約のファイルは触っていない：")
        for f, why in skipped:
            print(f"  records/sessions/{f}（{why}）")
        if any(why == BROKEN_AUTO for _, why in skipped):
            print(f"  {BROKEN_AUTO}ときは、冒頭の <!-- auto:start … --> 〜 <!-- auto:end --> と中の自動の行を消せば"
                  "（書き足した行は本文に移す）、次に動かしたときに題の行の下へ新しく入れ直される")
    if failed and not a.hook:
        print("次の会話の記録は飛ばした（ほかの会話は続けた）：")
        for f, why in failed:
            print(f"  {f}（{why}）")
    if cut and not a.hook:
        print("分岐元が輪になったので、次の会話の分岐元を外した（会話の記録の形が崩れている）：")
        for x in cut:
            print(f"  {x}")
    if not git_ok and not a.hook:
        print("git が動かなかったので、要約の冒頭の囲み（ハブのコミットの一覧など）は書き換えなかった")
    if saving["err"] and not a.hook:
        print(f"控え（records/sessions/raw/{CACHE.name}）を書けなかった（{saving['err']}）。"
              "ほかは続けた。次の実行では、会話の記録を読み直す")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        if "--hook" in sys.argv:
            print(f"session_archive: {e}", file=sys.stderr)
            sys.exit(0)
        raise
