"""session_archive.py 向けの JSONL パース・分岐持ち主判定・読める形（digest）生成。"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path

from archive_redact import demote, one_line, quote, redact
from archive_time import BIRTH_NEAR, BIRTH_SLACK, _birth_instant, _instant
from hub_common import (
    COMMAND_TAGS,
    SKIP_PREFIXES,
    fs_path,
    local_time as local,
    not_typed,
    strip_reminders,
    tag_text,
)

# 指示書から始めた作業の会話の、起動の文（「<hub>/hub/briefs/<id>.md を読んで…」）の作業の id
BRIEF_RX = re.compile(r"hub[/\\]briefs[/\\]([^/\\\s`'\"<>|]+?)\.md")


def message_text(content):
    if isinstance(content, list):
        return " ".join(x["text"] for x in content
                        if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str))
    return content if isinstance(content, str) else ""


def user_text(content):
    """研究者の発言の（本文, 種類）。先に <system-reminder> の囲みを除いてから、機械が足した行かを判定する。
    種類は user（研究者の発言）か command（引数の無いスラッシュコマンド）。"""
    t = strip_reminders(message_text(content)).strip()
    if not t:
        return "", None
    if t.startswith(COMMAND_TAGS):
        name, args = tag_text(t, "command-name"), tag_text(t, "command-args")
        text = " ".join(x.strip() for x in (name, args) if x and x.strip())
        return text, ("user" if args and args.strip() else "command")
    if t.startswith(SKIP_PREFIXES):
        return "", None
    return t, "user"


def tool_summary(b):
    name, inp = b.get("name", "?"), b.get("input", {}) or {}
    if name == "AskUserQuestion":
        return None  # 質問は別に載せる
    # 伏せてから切る（切ってから伏せると、途中で切れたメールアドレスや鍵が残るため）
    for key in ("description", "file_path", "path", "pattern", "query", "url", "title", "skill"):
        if inp.get(key):
            return f"{name}（{one_line(redact(str(inp[key])))}）"
    if inp.get("command"):
        return f"{name}（{one_line(redact(str(inp['command'])), 80)}）"
    return name


def ask_text(inp):
    out = []
    for q in inp.get("questions", []) or []:
        opts = " / ".join(o.get("label", "") for o in q.get("options", []) or [])
        out.append(f"- 問い：{one_line(redact(str(q.get('question', ''))), 300)}（選択肢：{opts}）")
    return "\n".join(out)


def tool_result_text(c):
    if isinstance(c, list):
        return " ".join(x["text"] for x in c
                        if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str))
    return str(c or "")


def drop_queued_twins(items):
    """作業中に送った発言（queued）が 10 分以内の後続通常発言と重複していれば、1 対 1 で除く。"""
    typed = {}
    for i in items:
        if i["kind"] in ("user", "command") and not i.get("queued"):
            t = local(i["ts"])
            if t is not None:
                typed.setdefault((i["label"], re.sub(r"\s+", " ", i["text"]).strip()), []).append(t)
    if not typed:
        return items
    for v in typed.values():
        v.sort()
    queued = [(local(i["ts"]), k) for k, i in enumerate(items) if i.get("queued")]
    used, drop = set(), set()
    for t0, k in sorted((x for x in queued if x[0] is not None), key=lambda x: (x[0], x[1])):
        i = items[k]
        key = (i["label"], re.sub(r"\s+", " ", i["text"]).strip())
        for n, x in enumerate(typed.get(key, [])):
            d = (x - t0).total_seconds()
            if d >= 600:
                break
            if d >= 0 and (key, n) not in used:
                used.add((key, n))
                drop.add(k)
                break
    return [i for k, i in enumerate(items) if k not in drop]


def fallback_title(text: str) -> str:
    """題（customTitle も aiTitle も）が無いときの題。"""
    m = BRIEF_RX.search(text)
    if m:
        return one_line(redact(f"作業 {m.group(1)}" + ("（続き）" if "続きから" in text else "")), 80)
    return one_line(redact(text), 40)


def copied_block(raw, sid, nou, birth=None):
    """ファイルの頭の、ほかの会話から写した行の数（raw の位置で。これより後ろが、この会話の書いた行）。"""
    k = 0
    while k < len(raw) and raw[k][1] != sid:
        k += 1
    fb = [j for j in range(k, len(raw)) if raw[j][3] == "fb"]
    n = max(k, fb[-1] if fb else 0)
    if k == 0 and raw and raw[0][3] == "cb":
        lim = _instant(nou) if nou else None
        b = _birth_instant(birth)
        if lim is None and b is not None:
            xs = [x for x in map(_instant, (r[2] for r in raw)) if x is not None]
            last = max(xs, default=None)
            near = min((x for x in xs if x >= b), default=None)
            if (last is not None and b + timedelta(seconds=BIRTH_SLACK) <= last
                    and near is not None and near <= b + timedelta(seconds=BIRTH_SLACK + BIRTH_NEAR)):
                lim = b
        lim = lim or _instant(raw[0][2])
        if lim is not None and b is not None and b < lim:
            lim = b
        t = 1
        while lim is not None and t < len(raw) and (_instant(raw[t][2]) or lim) < lim:
            t += 1
        if raw[t - 1][3] == "fb":
            t -= 1
        n = max(n, t)
    return n


def parse(path: Path, birth=None):
    """会話を、発言の並び（uuid、種類、時刻、本文）に直す。birth は、会話のファイルの作られた時刻（copied_block）。"""
    sid, cwd, title_c, title_a = path.stem, None, None, None
    items, ask_ids = [], {}
    raw, nou = [], None
    cur = None
    with open(fs_path(path), encoding="utf-8", errors="replace") as fh:
        for n_line, line in enumerate(fh):
            try:
                d = json.loads(line)
            except (json.JSONDecodeError, RecursionError):
                continue
            if not isinstance(d, dict):
                continue
            typ = d.get("type")
            if typ == "custom-title" and isinstance(d.get("customTitle"), str) and d["customTitle"]:
                title_c = d["customTitle"]
            elif typ == "ai-title" and isinstance(d.get("aiTitle"), str) and d["aiTitle"]:
                title_a = d["aiTitle"]
            if isinstance(d.get("cwd"), str) and d["cwd"] and not cwd:
                cwd = d["cwd"]
            if not isinstance(d.get("timestamp"), str):
                d["timestamp"] = None
            if not isinstance(d.get("uuid"), str):
                d["uuid"] = None
            if not isinstance(d.get("sessionId"), str):
                d["sessionId"] = None
            ri = None
            if not d.get("isSidechain"):
                if d["uuid"]:
                    a = d.get("attachment")
                    mark = ("fb" if typ == "attachment" and isinstance(a, dict) and a.get("type") == "fork_briefing" else
                            "cb" if typ == "system" and d.get("subtype") == "compact_boundary" else None)
                    ri = len(raw)
                    raw.append((d["uuid"], d["sessionId"] or sid, d["timestamp"], mark))
                elif d["timestamp"] and nou is None:
                    nou = d["timestamp"]
            if typ == "attachment" and not d.get("isSidechain"):
                a = d.get("attachment")
                a = a if isinstance(a, dict) else {}
                o = a.get("origin")
                origin = o.get("kind") if isinstance(o, dict) else None
                if not isinstance(a.get("timestamp"), str):
                    a["timestamp"] = None
                if a.get("type") == "fork_briefing":
                    cur = None
                    continue
                if (a.get("type") == "queued_command" and a.get("commandMode") == "prompt"
                        and not a.get("isMeta") and origin in (None, "human")):
                    t, kind = user_text(a.get("prompt"))
                    if t:
                        items.append({"uuid": d.get("uuid"), "label": d.get("sessionId") or sid, "kind": kind,
                                      "ts": d.get("timestamp") or a.get("timestamp"), "text": t, "queued": True, "ri": [ri]})
                        cur = None
                continue
            if d.get("isSidechain") or typ not in ("user", "assistant"):
                continue
            ts, uuid, label = d.get("timestamp"), d.get("uuid"), d.get("sessionId") or sid
            msg = d.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            if typ == "user":
                if d.get("isCompactSummary"):
                    items.append({"uuid": uuid, "label": label, "kind": "note", "ts": ts, "ri": [ri],
                                  "text": "（ここで会話が要約され、続きの会話になった）"})
                    cur = None
                    continue
                if d.get("isMeta"):
                    continue
                if isinstance(content, list):
                    for x in content:
                        if isinstance(x, dict) and x.get("type") == "tool_result" and x.get("tool_use_id") in ask_ids:
                            if x.get("is_error") is True:
                                items.append({"uuid": f"{uuid}-a", "label": label, "kind": "cancelled", "ts": ts, "ri": [ri],
                                              "text": ask_ids[x["tool_use_id"]] + "\n- 質問は取り消された"})
                            else:
                                ans = tool_result_text(x.get("content"))
                                items.append({"uuid": f"{uuid}-a", "label": label, "kind": "answer", "ts": ts, "ri": [ri],
                                              "text": ask_ids[x["tool_use_id"]] + "\n- 研究者の回答：" + one_line(redact(ans), 2000)})
                            cur = None
                t, kind = user_text(content)
                if t and not t.startswith("This session is being continued"):
                    if kind == "user" and not_typed(d):
                        kind = "sent"
                    items.append({"uuid": uuid, "label": label, "kind": kind, "ts": ts, "text": t, "ri": [ri]})
                    cur = None
            else:
                if not isinstance(content, list):
                    continue
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion":
                        ask_ids[b.get("id")] = ask_text(b.get("input", {}) or {})
                    if b.get("type") not in ("text", "tool_use"):
                        continue
                    if cur is not None and cur["label"] != label:
                        cur = None
                    if cur is None:
                        cur = {"uuid": uuid, "label": label, "kind": "claude", "ts": ts, "parts": []}
                        items.append(cur)
                    cur["te"] = ts or cur.get("te")
                    text = b["text"].strip() if b["type"] == "text" and isinstance(b.get("text"), str) else ""
                    tool = tool_summary(b) if b["type"] == "tool_use" else None
                    if text or tool:
                        if not cur["parts"] or cur["parts"][-1]["n"] != n_line:
                            cur["parts"].append({"n": n_line, "i": ri, "u": uuid, "ts": ts, "text": [], "tools": []})
                        cur["parts"][-1]["text" if text else "tools"].append(text or tool)
    items = [it for it in items if it["kind"] != "claude" or it["parts"]]
    for it in items:
        if it["kind"] == "claude":
            it["ri"] = [p["i"] for p in it["parts"]]
            it["text"] = "\n\n".join(x for p in it["parts"] for x in p["text"])
            it["tools"] = [x for p in it["parts"] for x in p["tools"]]
    items = drop_queued_twins(items)
    first_user = next((i["text"] for i in items if i["kind"] in ("user", "sent")), None)
    title = redact(title_c or title_a or (fallback_title(first_user) if first_user else sid[:8]))
    times = [local(i.get("te") or i["ts"]) for i in items]
    first = next((local(i["ts"]) for i in items if local(i["ts"])), None)
    last = max((t for t in times if t), default=None)
    blk = copied_block(raw, sid, nou, birth)
    return {"id": sid, "cwd": cwd, "title": title, "items": items, "first": first, "last": last,
            "raw": [r[0] for r in raw], "blk": blk,
            "fl": [k for k in range(blk, len(raw)) if raw[k][1] != sid]}


def ownership(sessions):
    """各行の持ち主と、各会話の読める形に載せる部分を、ファイルの形（copied_block）だけから決める。"""
    blk = {s["id"]: s.get("blk") or 0 for s in sessions}
    fl = {s["id"]: set(s.get("fl") or ()) for s in sessions}
    start = {s["id"]: min((x for x in s["ts"] if x), default="") for s in sessions}
    own0 = {s["id"]: min((t for t, ri in zip(s["ts"], s.get("ri") or ()) if t and any(i is not None and i >= blk[s["id"]] for i in ri)),
                         default=chr(0xFFFF)) for s in sessions}
    pos = {}
    for s in sessions:
        sid = s["id"]
        for k, u in enumerate(s.get("raw") or ()):
            d = pos.get(u)
            if d is None:
                pos[u] = {sid: k}
            elif sid not in d:
                d[sid] = k
    memo = {}

    def writer(u):
        hs = pos[u]
        if len(hs) == 1:
            (h, k), = hs.items()
            return h if k >= blk[h] else None
        if u not in memo:
            outs = [h for h, k in hs.items() if k >= blk[h]]
            memo[u] = min(outs, key=lambda h: (hs[h] in fl[h], start[h], h)) if outs else None
        return memo[u]

    chain = {}
    for s in sessions:
        sid, raw, c = s["id"], s.get("raw") or (), []
        for k in range(blk[sid] - 1, -1, -1):
            o = writer(raw[k])
            if o is not None and o != sid and o not in c:
                c.append(o)
        chain[sid] = c

    def ancestors(h):
        out, x = set(), h
        while chain[x] and chain[x][0] not in out and chain[x][0] != h:
            x = chain[x][0]
            out.add(x)
        return out
    anc, near = {}, {}

    def holder(u):
        o = writer(u)
        if o is not None:
            return o
        if u not in near:
            hs = pos[u]
            for h in hs:
                if h not in anc:
                    anc[h] = ancestors(h)
            cands = [h for h in hs if not (anc[h] & hs.keys())] or list(hs)
            near[u] = min(cands, key=lambda h: (blk[h], own0[h], h))
        return near[u]

    runs = {}
    for s in sessions:
        sid, raw, out = s["id"], s.get("raw") or (), []
        for k, ri in enumerate(s.get("ri") or ()):
            who = [sid if i is None else holder(raw[i]) for i in ri] or [sid]
            a = 0
            for j in range(1, len(who) + 1):
                if j == len(who) or who[j] != who[a]:
                    if who[a] == sid:
                        out.append((k, a, j))
                    a = j
        runs[sid] = out
    return runs, chain


def run_info(s, k, a, b):
    """会話 s の項目 k の部分 a〜b の (uuid, 時刻, 終わりの時刻, 種類)。項目の全体なら項目の値。"""
    ri, te = s["ri"][k], (s.get("te") or s["ts"])[k]
    if a == 0 and b == len(ri):
        return s["uuids"][k], s["ts"][k], te, s["kinds"][k]
    rt = s["rt"][str(k)]
    uuid = s["raw"][ri[a]] if a and ri[a] is not None else s["uuids"][k]
    ts = s["ts"][k] if a == 0 else rt[a]
    return uuid, ts, next((x for x in reversed(rt[a:b]) if x), ts), s["kinds"][k]


def part_item(it, a, b):
    """項目の部分 a〜b（Claude の返答の、まとめた行の一部）を、読める形に載せる項目にする。全体ならそのまま。"""
    if it["kind"] != "claude" or (a == 0 and b == len(it["parts"])):
        return it
    ps = it["parts"][a:b]
    return dict(it, uuid=it["uuid"] if a == 0 else ps[0]["u"] or it["uuid"],
                ts=it["ts"] if a == 0 else ps[0]["ts"], text="\n\n".join(x for p in ps for x in p["text"]),
                tools=[x for p in ps for x in p["tools"]])


def cut_cycles(parent_of, start_of):
    """分岐元の輪を切る（輪の中で最も早く始まった会話の分岐元を外す）。外した会話の ID の並びを返す。"""
    cut = []
    for sid in sorted(parent_of):
        seen, x = [], sid
        while x is not None and x not in seen:
            seen.append(x)
            x = parent_of.get(x)
        if x is not None:
            cyc = seen[seen.index(x):]
            root = min(cyc, key=lambda c: (start_of.get(c, ""), c))
            parent_of[root] = None
            cut.append(root)
    return cut


def render_digest(s, items, parent_title, zone: str = ""):
    L = [f"# 会話（要約するための読める形）：{redact(s['title'])}", "",
         f"- 会話の ID：`{s['id']}`",
         f"- 作業ディレクトリ：`{s['cwd'] or '不明'}`",
         f"- 生の記録：`records/sessions/raw/{s['id']}.jsonl`（`<!-- uuid: … -->` の値で行を探せる）"]
    if zone:
        L.append(f"- 時刻の時差（UTC から）：{zone}（この読める形を作ったときの、この PC の時間帯）")
    if parent_title:
        L.append(f"- 分岐元：{redact(parent_title)}。分岐元と同じ部分は省いた")
    L += ["", "道具の結果は載せていない（選択肢での質問と回答は載せる）。git の外のファイル。", ""]
    day = None
    for it in items:
        dt = local(it["ts"])
        if dt and f"{dt:%Y-%m-%d}" != day:
            day = f"{dt:%Y-%m-%d}"
            L += [f"## {day}", ""]
        hm = f"{dt:%H:%M:%S}" if dt else "--:--:--"
        who = {"user": "研究者", "command": "研究者のコマンド", "sent": "ほかの会話・アプリからの入力",
               "answer": "選択肢での質問と回答", "cancelled": "選択肢での質問（取り消された）", "note": "注記",
               "claude": "Claude"}[it["kind"]]
        L += [f"### {hm} {who}", f"<!-- uuid: {it['uuid']} -->", ""]
        if it["kind"] in ("user", "command", "sent"):
            L += [quote(redact(it["text"])), ""]
        elif it["kind"] in ("answer", "cancelled", "note"):
            L += [redact(it["text"]), ""]
        else:
            if it["text"]:
                L += [demote(redact(it["text"])), ""]
            if it["tools"]:
                L += ["- 道具：" + " ／ ".join(redact(x) for x in it["tools"]), ""]
    return "\n".join(L).rstrip() + "\n"
