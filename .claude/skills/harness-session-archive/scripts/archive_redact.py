"""session_archive.py 向けの秘匿値マスキングと Markdown 整形ユーティリティ。"""
from __future__ import annotations

import bisect
import re

SECRET_MARK = "<秘密の値>"
# 鍵の前後は英数字で区切る（\b は日本語も字に数えるので、「キーはghp_…」の鍵を見落とす）。中身も英数字と記号だけにする
# （日本語や、ふつうの英語の文を飲み込まないように）
_NB = r"(?<![A-Za-z0-9])"
# PEM の秘密鍵（redact_pem）
PEM_BEGIN_RX = re.compile(r"-----BEGIN (?:[A-Z0-9]+ ){0,4}PRIVATE KEY-----")
PEM_END_RX = re.compile(r"-----END (?:[A-Z0-9]+ ){0,4}PRIVATE KEY-----")
# 鍵の字の行の並び。行の間の空白は、改行の前と後ろで分けて読む（空白の続きを二通りに分けて読み直さないため。
# 長い空白の後ろに鍵の字が無いとき、遅くならないように）
PEM_BODY_RX = re.compile(r"(?:[ \t]*(?:(?:\r\n?|\n)[ \t]*)?[A-Za-z0-9+/=]{16,})*")
PEM_MAX = 16384  # 始まりの行から、終わりの行までの長さの上限

SECRET = [
    # 英数字だけで、前半は 64 字まで（日本語は \w に入るので、長い日本語の並びを読みに行かないように）。
    # 最後の区切り（.com など）に英字が要る（「com.example.pkg@69.0.0」のような、名前と版の組を伏せないように）。
    # 後ろに「:」とパスの字が続くもの（「git@github.com:lab/x.git」）は、git の URL なので伏せない。
    # 後ろに区切りの字が続くとき、短く切って当てないように、後ろが英数字・「.英数字」でないことも確かめる
    (re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
                r"\.(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9-]+(?![A-Za-z0-9-]|\.[A-Za-z0-9-]|:[A-Za-z0-9_./~-])"), "<メールアドレス>"),
    # JSON Web Token（eyJ で始まる、base64url の 3 つの部分）
    (re.compile(_NB + r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), SECRET_MARK),
    # 「sk-」と Slack は、数字を含むものだけ（「xoxo-hugs-and-kisses」のような、ふつうの言葉の並びを伏せないように）
    (re.compile(_NB + r"(?:sk-ant-[A-Za-z0-9_-]{10,}"  # Anthropic
                r"|sk-(?=[A-Za-z0-9_-]{0,255}[0-9])[A-Za-z0-9_-]{20,}"  # OpenAI など
                r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"  # GitHub
                r"|(?:xox[abcdeprs]|xapp)-(?=[A-Za-z0-9-]{0,255}[0-9])[A-Za-z0-9-]{10,}"  # Slack
                r"|(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])"  # AWS のアクセスキー ID
                r"|AIza[A-Za-z0-9_-]{35,}"  # Google の API キー
                r"|hf_[A-Za-z0-9]{30,}"  # Hugging Face
                r"|glpat-[A-Za-z0-9_-]{20,}"  # GitLab
                r"|[sr]k_live_[A-Za-z0-9]{16,})"), SECRET_MARK),  # Stripe
    # 「Bearer <トークン>」。数字を含む 20 字以上だけ（ふつうの英語の「bearer of …」を伏せないように）
    (re.compile(_NB + r"([Bb]earer[ \t]+)(?=[A-Za-z0-9._~+/=-]{0,512}[0-9])[A-Za-z0-9._~+/=-]{20,}"), r"\1" + SECRET_MARK),
]


def redact_pem(t: str) -> str:
    """PEM の秘密鍵を、始まりの行から終わりの行まで（PEM_MAX まで）伏せる。終わりの行が無ければ（途中で切れた）、
    始まりの行と、後ろに続く鍵の字の行を伏せる。終わりの行の位置は先に一度だけ探す（始まりの行が多くても遅くならないように）。"""
    if "PRIVATE KEY-----" not in t:
        return t
    ends = [(m.start(), m.end()) for m in PEM_END_RX.finditer(t)]
    end_starts = [s for s, _ in ends]
    out, pos = [], 0
    for m in PEM_BEGIN_RX.finditer(t):
        if m.start() < pos:
            continue  # 伏せた範囲の中
        i = bisect.bisect_left(end_starts, m.end())
        if i < len(ends) and ends[i][0] - m.end() <= PEM_MAX:
            end = ends[i][1]
        else:
            end = PEM_BODY_RX.match(t, m.end()).end()
        out += [t[pos:m.start()], SECRET_MARK]
        pos = end
    out.append(t[pos:])
    return "".join(out)


def redact(t: str) -> str:
    t = redact_pem(t)
    for rx, rep in SECRET:
        t = rx.sub(rep, t)
    return t


def one_line(s, n: int = 120) -> str:
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def demote(md: str) -> str:
    out, fence = [], False
    for line in md.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and re.match(r"#{1,6} ", line):
            line = "**" + line.lstrip("#").strip() + "**"
        out.append(line)
    return "\n".join(out)


def quote(md: str) -> str:
    return "\n".join("> " + l if l.strip() else ">" for l in md.splitlines())


def no_marker(t: str) -> str:
    """件名や題に書かれた「<!--」を、囲みの印と取り違えない形にする（表示は同じ）。"""
    return t.replace("<!--", "&lt;!--")


def table_cell(t: str) -> str:
    """一覧の表の欄に入れる形。「|」は「／」に、「<!--」は印と取り違えない形に、末尾の「\\」は「＼」にする
    （表の区切りを壊したり、印を作ったりしないため）。"""
    t = no_marker(t.replace("|", "／"))
    return re.sub(r"\\+$", lambda m: "＼" * len(m.group(0)), t)
