"""session_archive.py 向けの時刻・時差パーサとファイル作成時刻ユーティリティ。"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

from hub_common import local_time as local

BIRTH_SLACK = 2  # 秒。続きの自分の最初の行は、ファイルが作られた時刻より少し前の時刻を持つことがある
BIRTH_NEAR = 60  # 秒。uuid の無い時刻つきの行の無い続きは、作られた時刻からこの秒数の内に行があるときだけ、作られた時刻で決める

NOT_SUMMARIZED_RX = re.compile(r"^- 要約した範囲：\s*要約しない", re.M)

# 「要約した範囲」の日時。秒があってもよい。後ろに時差があってもよい：空白の後ろに「+09:00」「+0900」「+09」「-05:00」
# 「Z」（符号は全角の「＋」「−」「－」も）、または括弧の中（「（+09:00）」）。「+」と「Z」は、空白が無くてもよい（前と同じ）。
# 空白も括弧も無い「-」（「10:00-11:30」）は時差にしない（範囲の印にもしない。範囲の印は、前後に空白のある「-」）。
# 時差として読むのは、実際にある時差だけ：−12 から +14 までのちょうどの時と、使われている 30 分・45 分のずれ
# （「10:00 -11:30」の「-11:30」は時差にしない）
_OFF_POS = r"(?:0\d|1[0-4])(?::?00)?|(?:0[3-6]|09|10):?30|(?:05|08|12|13):?45"
_OFF_NEG = r"(?:0\d|1[0-2])(?::?00)?|(?:0[23]|09):?30"
_OFF_END = r"(?![0-9:A-Za-z])"
_TIME = r"(\d{1,2}):(\d{2})(?::(\d{2}))?(?![0-9])"
_OFF_BODY = (rf"(?:([+＋](?=(?:{_OFF_POS}){_OFF_END})|[\-−－](?=(?:{_OFF_NEG}){_OFF_END}))(\d{{2}})(?::?(\d{{2}}))?|(Z))"
             + _OFF_END)
_OFF = rf"(?:(?:[ \t　]+|(?=[+＋Z])){_OFF_BODY}|[ \t　]*[(（][ \t　]*{_OFF_BODY}[ \t　]*[)）])?"
UNTIL_RX = re.compile(rf"(\d{{4}}-\d{{2}}-\d{{2}}) {_TIME}{_OFF}")
# 日時の後ろの「〜 11:30」（時刻だけで終わる範囲）。「〜」「～」か、前後に空白のある「-」で区切ったもの
UNTIL_TAIL_RX = re.compile(rf"(?:[ \t　]*[〜～][ \t　]*|[ \t　]+-[ \t　]+){_TIME}{_OFF}")


def readable(stamps):
    """時刻の並びのうち、最初に読めるものを、この PC の時間帯の時刻で。どれも読めなければ None。"""
    return next((t for t in map(local, stamps) if t is not None), None)


def _instant(ts):
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return t if t.tzinfo else t.astimezone()
    except (ValueError, AttributeError, TypeError, OSError, OverflowError):
        return None


def birth_time(st):
    """ファイルの作られた時刻（エポック秒）。Windows と macOS のほかでは分からないので None。"""
    b = getattr(st, "st_birthtime", None)
    if b is None and os.name == "nt":
        b = st.st_ctime  # Python 3.12 より前の Windows では、st_ctime が作られた時刻
    return float(b) if isinstance(b, (int, float)) and not isinstance(b, bool) and b > 0 else None


def _birth_instant(birth):
    """作られた時刻の BIRTH_SLACK 秒前（時間帯つき）。分からなければ None。"""
    if birth is None:
        return None
    try:
        return datetime.fromtimestamp(birth - BIRTH_SLACK, timezone.utc)
    except (ValueError, OSError, OverflowError, TypeError):
        return None


def zone_text(stamps) -> str:
    """時刻の並びを、この PC の時間帯で書いたときの UTC からの差（「+09:00」。夏時間などで二つ以上なら「 / 」でつなぐ）。"""
    seen = []
    for ts in stamps:
        t = local(ts) if ts else None
        z = t.strftime("%z") if t else ""
        z = f"{z[:3]}:{z[3:5]}" if z else ""
        if z and z not in seen:
            seen.append(z)
    return " / ".join(seen)


def _offset(g):
    """時差の組（空白の後ろの形と、括弧の中の形の、符号・時・分・Z）を分にする。無ければ None。"""
    for sg, oh, om, z in (g[0:4], g[4:8]):
        if z:
            return 0
        if sg:
            v = int(oh) * 60 + int(om or 0)
            return -v if sg in "-−－" else v
    return None


def _until_match(text):
    """「要約した範囲」の行の最後の日時の (日付, 時, 分, 秒か None, 時差の分か None)。日時の後ろに「〜 11:30」が続けば、
    終わりはその時刻（時差が無ければ、前の日時の時差）で、前の日時から後ろの最初のもの（時差も入れて比べる。
    「2026-01-10 23:00 〜 01:30」は次の日。両端の時差が違えば、前の日のこともある）。読めなければ None。"""
    m = re.search(r"^- 要約した範囲：(.*)$", text, re.M)
    if not m:
        return None
    line = m.group(1)
    found = list(UNTIL_RX.finditer(line))
    if not found:
        return None
    f = found[-1]
    d, g = f.group(1), f.groups()[1:]
    off = _offset(g[3:])
    t = UNTIL_TAIL_RX.match(line, f.end())
    if t:
        s0 = g
        g = t.groups()
        o = _offset(g[3:])
        so = off if off is not None else o  # 始まりの時差（無ければ、終わりの時差）
        off = off if o is None else o
        try:
            day = datetime.strptime(d, "%Y-%m-%d")
        except (ValueError, OverflowError):
            day = None  # 読めない日付は、前と同じに読む（until_instant が読めない時刻とする）
        if day is not None:
            try:
                a = day.replace(hour=int(s0[0]), minute=int(s0[1]), second=int(s0[2] or 0) if g[2] else 0)
                b = day.replace(hour=int(g[0]), minute=int(g[1]), second=int(g[2] or 0))
                a = a.replace(tzinfo=timezone(timedelta(minutes=so))) if so is not None else a.astimezone()
                b = b.replace(tzinfo=timezone(timedelta(minutes=off))) if off is not None else b.astimezone()
            except (ValueError, OSError, OverflowError):
                a = b = None
            if a is None:
                if (int(g[0]), int(g[1]), int(g[2] or 0)) < (int(s0[0]), int(s0[1]), int(s0[2] or 0)):
                    try:
                        d = (day + timedelta(days=1)).strftime("%Y-%m-%d")
                    except (ValueError, OverflowError):
                        pass
            else:
                try:
                    while b < a:
                        b += timedelta(days=1)
                    while b - timedelta(days=1) >= a:
                        b -= timedelta(days=1)
                    d = b.strftime("%Y-%m-%d")
                except (ValueError, OverflowError):
                    pass
    return d, int(g[0]), int(g[1]), (int(g[2]) if g[2] else None), off


def summarized_until(text):
    """「要約した範囲」の行の、最後の日時（「A 〜 B」なら B）。時差が書いてあれば、後ろに「+09:00」の形で付ける。"""
    m = _until_match(text)
    if not m:
        return None
    d, h, mi, sec, off = m
    s = f"{d} {h:02d}:{mi:02d}" + (f":{sec:02d}" if sec is not None else "")
    if off is not None:
        s += f" {'-' if off < 0 else '+'}{abs(off) // 60:02d}:{abs(off) % 60:02d}"
    return s


def until_instant(text):
    """「要約した範囲」の最後の日時を、時刻（時間帯つき）にする。時差が書いてあればそれで、無ければこの PC の時間帯で読む
    （前と同じ）。読めなければ None。"""
    m = _until_match(text)
    if not m:
        return None
    d, h, mi, sec, off = m
    try:
        t = datetime.strptime(f"{d} {h:02d}:{mi:02d}:{sec or 0:02d}", "%Y-%m-%d %H:%M:%S")
        if off is not None:
            return t.replace(tzinfo=timezone(timedelta(minutes=off)))
        return t.astimezone()  # 時差の無い時刻は、この PC の時間帯の時刻として読む
    except (ValueError, OSError, OverflowError):
        return None


def with_offset(t) -> str:
    """時刻を「YYYY-MM-DD HH:MM +09:00」の形にする（要約した範囲に、そのまま写せるように）。"""
    z = t.strftime("%z")
    return f"{t:%Y-%m-%d %H:%M}" + (f" {z[:3]}:{z[3:5]}" if z else "")
