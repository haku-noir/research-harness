"""研究ハブの記録どうしのリンクを集め、逆向きのリンクと一覧を作る。

書くのは、各記録の「関連」の欄（その記録から先へのリンク）だけ（その記録を書いた会話の Claude が書く）。このスクリプトがそこから作る：

- 各記録の末尾の「この記録を指しているもの（自動）」の囲み（<!-- links:start --> 〜 <!-- links:end -->）。
  囲みとみなすのは、その見出しの行のすぐ後に、印の行で始まり印の行で終わり、中がこのスクリプトの書く形の行だけのもの。
  本文やコードの中で印に触れても、囲みとはみなさない。
  見出しと印の組が崩れている（印の片方が欠けた、見出しを書き換えた、囲みの中に書き足した、囲みが二つある）なら、
  書き込まずに知らせる。どの場合も、スクリプトの書いた行は、その記録のリンクとして数えない
- records/links.md：記録ごとに「指しているもの」「指されているもの」。切れたリンクも出す
- chats/README.md：文字起こしの一覧と、それぞれを使った相談・会話・決定など

リンクの見つけ方（パスの書き方の揺れに強くするため、既知の記録の名前で探す）：

- 文字起こし：ファイル名（例：レビュー（第2章の草稿）20260115.md）
- 相談の記録：フォルダ名（例：2026-01-15_第2章の草稿）
- 実験の記録：実験の id（例：exp-pilot）
- 会話の要約：ファイル名か、会話の ID の先頭 8 文字（例：1a2b3c4d）
- 決定・文献の一覧：hub/decisions.md、literature/index.md（パスで書く。名前だけの「decisions.md」「index.md」は、ひな形などと取り違えるので数えない）。literature/index.md の表の行から張ったリンクにはその行の文献キーが付き、ほかの記録に書いた文献キー（例：author2024 や literature/index.md#author2024）も文献一覧へのリンクとして拾う
- 発表：slides/<日付>_<題>（パスで書く。相談の記録と同じ日付・題のフォルダ名でも取り違えないようにするため）
- 研究の全体像、論文ごとの論旨、導入前の経緯などの記録、指示書・報告：パス
- 名前の前後は区切られている必要がある（「ゼミ」で「ゼミ_続き」や「第2回ゼミ」を拾わないため）

切れたリンク：

- Markdown のリンク（[…](先) と [ ](<先>)）の先を、その記録のフォルダから（無ければハブから）たどり、無ければ出す
- 印（#d-20260115-143000 の形）が、先の記録に <a id="…"></a> として無ければ出す。literature/index.md への英数字の印（#author2024 など）は、一覧の「キー」列に無ければ出す。見出しへの印は確かめない
- git の外のもの（records/sessions/raw/、export/）、URL、「*」「{{」を含むものは確かめない
- スクリプトが作る一覧（records/links.md、chats/README.md、records/sessions/README.md）へのリンクは、まだ無くても出さない
- 会話の要約の冒頭の囲み（harness-session-archive が書く。コミットの件名や分岐元の題）と、題の行（「# 会話の要約：」。
  40 字で切った題は、パスの途中で終わることがある）の中は、先のファイルや印が無くても出さない（だれも直せない所のため）。
  そこにあるリンクも、先があればリンクとして数える
- リンクの先は、最初の「#」で印と分けてから、それぞれの %xx を戻す（名前の「#」は %23 と書く）。
  このスクリプトが書くリンクでは、名前の「%」と「#」を %25、%23 にする
- ひな形の書きかけ（1 行の {{…}}）の中は、記録の名前もリンクも探さない
- コードの外の HTML の注釈（<!-- 〜 -->）の中も、記録の名前もリンクも探さない（ひな形の注釈に書いた例のため）。
  囲みの印の行（links:start など）は、注釈を除く前に探すので、これまでどおり働く
- リンクにせずに書いた記録のパス（records/sessions/… など。前に「../」「./」が付いてもよい）は、ハブからたどり、無ければ出す
- git に入れない場所かは、git check-ignore で当たった形で決める。空の形（CRLF の .gitignore の空行）と「!」で始まる形に
  当たっただけのパスは、git に入れない場所とみなさない

書けなかったファイル（読み取り専用、パスが長すぎるなど）は飛ばしてほかを続け、手で動かしたときと records/links.md に出す。
中身が変わらないファイルは書き直さない。

使い方:
  python -X utf8 record_links.py                  （作り直す）
  python -X utf8 record_links.py --hook           （フックから。失敗しても 0 で終わる）
  python -X utf8 record_links.py --check          （書き込まず、切れたリンク、相談につながっていない文字起こし、作業一覧と現在地の食い違い、文献キーの重複・未記入、読めないファイル、崩れた囲みを出す）
  python -X utf8 record_links.py --check --strict （上記に加え、異常が 1 件でもあれば終了コード 1 で終わる）
"""
import sys

# 古い Python では、この先の書き方を読めずに分かりにくい失敗をするので、先に知らせて終わる（フックでは何も言わずに終わる）
if sys.version_info < (3, 10):
    if "--hook" in sys.argv:
        sys.exit(0)
    sys.exit("record_links: Python 3.10 以降が要る（いまは %d.%d）" % sys.version_info[:2])

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

HUB = Path(__file__).resolve().parents[4]
_SCRIPTS_DIR = str(HUB / "harness" / "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
_keep_bc, sys.dont_write_bytecode = sys.dont_write_bytecode, True
try:
    from hub_common import (
        CONFLICT_RX,
        STALE_SEC,
        SUMMARY_FILE_RX,
        TEMP_RX,
        TEMP_STALE_SEC,
        HubLock,
        clean_temps,
        conflict_ok,
        fs_path,
        keep_mode,
        main_hub_by_git_file as _main_hub_by_git_file,
        main_hub_of_worktree as _main_hub_of_worktree,
        make_temp,
        replace,
        same_text,
        strip_long_prefix,
        write_target,
        write_text as write_file,
    )
finally:
    sys.dont_write_bytecode = _keep_bc

# 会話の記録のスクリプトと共有するロック。git の中（.git/）に置く（git に入らず、目にも触れない）
LOCK = (HUB / ".git" / "hub-scripts.lock") if (HUB / ".git").is_dir() else (HUB / "records" / ".hub-scripts.lock")
_LOCK = HubLock(LOCK, STALE_SEC)
# 会話の要約の「決まったこと」などの印（同じ秒が重なったときの -2 なども）
ANCHOR_ID_RX = re.compile(r"^[a-z]{1,3}-\d{8}-\d{6}(?:-\d+)?$")
# ほかの記録の本文から自動で拾う BibTeX 風の文献キー（英字始まり＋4 桁の年を含む。v1・p1・RQ1 などの誤検出を避ける）
LIT_AUTO_KEY_RX = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*\d{4}[A-Za-z0-9_-]*$")
LIT_ANCHOR_RX = re.compile(r"^[A-Za-z0-9_-]+$")
# リンクの先。<…> で囲まないときは、一段までの対になった括弧を含めてよい（../2026-01-18_D(1)/README.md）。
# <…> の中には「<」を含めない（閉じていない「](<」が長い行に並んでも、それぞれから行の終わりまで読み直さないため）
LINK_RX = re.compile(r"\]\((<[^<>\n]+>|(?:[^()\s]|\([^()\s]*\))+)\)")
TAIL_RX = re.compile(r"(?:/README\.md)?(?:#([A-Za-z0-9_-]+))?")  # 印は英数字だけ（後ろに続く日本語を印に含めない）
# リンクにせずに書いた記録のパス。前に「../」「./」がいくつ付いてもよい（hub/decisions.md の「会話：../records/sessions/…」）。
# あるかどうかは、付いた「../」によらず、ハブから確かめる
BARE_RX = re.compile(r"(?<![\w/.-])(?:\.\.?/)*records/(?:sessions|meetings|experiments|history)/[^\s`)>|、。<>\[\]*…{}]+")
BARE_LEAD_RX = re.compile(r"^(?:\.\.?/)+")
# HTML の注釈（<!-- 〜 -->）。中に書いた例（ひな形の「例：exp-pilot」など）を、記録の名前やリンクとして読まないため
COMMENT_OPEN, COMMENT_CLOSE = "<!--", "-->"
FENCE_RX = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.S | re.M)
INLINE_CODE_RX = re.compile(r"`[^`\n]*`")
unreadable = []  # UTF-8 で読めなかった、または開けなかったファイル
START = "<!-- links:start（harness-record-links が作る。人も Claude も直接書き換えない） -->"
START_RX = re.compile(r"<!-- links:start[^>]*-->")
END = "<!-- links:end -->"
HEAD = "## この記録を指しているもの（自動）"
GENERATED = {"records/links.md", "chats/README.md", "records/sessions/README.md"}
NO_MEETING_RX = re.compile(r"^- 相談の記録：\s*なし", re.M)
KIND_ORDER = ["相談", "実験", "会話", "決定", "論旨", "発表", "文献", "文字起こし", "経緯", "指示書・報告", "記録"]
# ひな形の書きかけ（1 行の {{…}}）。中に「{」「}」を含めない（閉じていない「{{」が長い行に並んでも、行の終わりまで読み直さないため）
PLACEHOLDER_RX = re.compile(r"\{\{[^{}\n]*\}\}")
# 会話の要約の冒頭の囲み（harness-session-archive が書く）の印
AUTO_START_RX = re.compile(r"^<!-- auto:start[^>\n]*-->[ \t]*$")
AUTO_END_RX = re.compile(r"^<!-- auto:end -->[ \t]*$")
unwritable = []  # 書けなかったファイル（相対パス, 理由）


def rel_to(p: Path, base: Path) -> str:
    """p.relative_to(base).as_posix() と同じ（base の外なら ValueError）。p の字が base の字で始まるときは、字の上で切る
    （記録が多いと relative_to が遅いため）。"""
    s, b = str(p), str(base)
    if s.startswith(b) and s[len(b):len(b) + 1] in ("\\", "/") and ".." not in s[len(b):].replace("\\", "/").split("/"):
        return s[len(b) + 1:].replace("\\", "/") if os.name == "nt" else s[len(b) + 1:]
    return p.relative_to(base).as_posix()


def rel(p: Path) -> str:
    return rel_to(p, HUB)


def mask_code(text: str) -> str:
    """コードの中（``` の囲みと `…`）を、同じ長さの空白に置き換える（位置を保ったまま、コードの中を探さないため）。"""
    t = FENCE_RX.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    return INLINE_CODE_RX.sub(lambda m: " " * len(m.group(0)), t)


def mask_comments(text: str) -> str:
    """コードの外の HTML の注釈（<!-- 〜 -->。複数の行にまたがってもよい）を、改行を残して空白に置き換える
    （行と位置を保ったまま、注釈の中を探さないため）。閉じていない「<!--」は注釈とみなさない（本文を読み落とさないため）。
    コードの中の「<!--」「-->」は数えない。str.find で探す（閉じていない「<!--」が多く並んでも、読み直さないため）。"""
    if COMMENT_OPEN not in text:
        return text
    m = mask_code(text)
    out, pos = [], 0
    while True:
        i = m.find(COMMENT_OPEN, pos)
        if i == -1:
            break
        j = m.find(COMMENT_CLOSE, i + len(COMMENT_OPEN))
        if j == -1:
            break  # 閉じていない（後ろの「<!--」も閉じていない）
        j += len(COMMENT_CLOSE)
        out += [text[pos:i], re.sub(r"[^\n]", " ", text[i:j])]
        pos = j
    out.append(text[pos:])
    return "".join(out)


# このスクリプトが囲みの中に書く行の形（「- 相談：…」など）
GENERATED_LINE_RX = re.compile(r"^- (?:%s)：|^- （まだ無い）[ \t]*$" % "|".join(map(re.escape, KIND_ORDER)))


_analyzed = {}  # 本文 -> analyze の結果（一回の実行の中で、同じ本文を何度も調べないため）


def analyze(text: str):
    r = _analyzed.get(text)
    if r is None:
        r = _analyzed[text] = _analyze(text)
    return r


def _analyze(text: str):
    """自動の囲みを、行ごとに見て探す。戻り値：(囲みの行の組 [(始まりの行, 終わりの行)], 崩れているか, 読み飛ばす行, 行)。
    印と見出しとみなすのは、コード（``` の囲みと `…`）の外で、その行がそれだけのものだけ。文の中で触れた印は印ではない。
    始まりの印の行ごとに、その後の最初の終わりの印の行まで（無ければ、次の始まりの印の行か終わりまで）を見る。
    - 終わりがあり、中が空行とスクリプトの書く形の行だけで、前の行（空行を除く）が見出し → 囲み
    - 終わりがあり、中がスクリプトの書く形の行だけで、見出しが前に無い（見出しを書き換えた）→ 崩れている
    - 終わりがあり、スクリプトの書く形の行と、ほかの行が混ざる（囲みの中に書き足した）→ 崩れている
    - 終わりがあり、中にスクリプトの書く形の行が無い（本文に書いた例）、または空で見出しも無い → 本文
    - 終わりが無く、前の行（空行を除く）が見出し → 崩れている（中のスクリプトの書く形の行は読み飛ばす）
    - 終わりが無く、見出しが前に無く、始まりの後の最初の行（空行を除く）がスクリプトの書く形 → 崩れている。そうでなければ本文
    見出しの次の行（空行を除く）が始まりの印でなく、スクリプトの書く形の行か終わりの印なら、始まりの印が消えた → 崩れている。
    始まりと終わりの間にある git のぶつかりの印の行（<<<<<<< など）は、組としてそろっていれば、スクリプトの書く形の行とみなす
    （マージでぶつかった囲みを作り直せるように）。そろっていなければ人の書いた行とみなす。囲みの外の印の行は、ふつうの本文。
    読み飛ばす行は、囲みと崩れた囲みの、見出し・印・スクリプトの書いた行（人の書いた行は読む）。"""
    lines = text.split("\n")
    masked = mask_code(text).split("\n")
    kinds = []
    for o, m in zip(lines, masked):
        s = m.strip()
        if START_RX.fullmatch(s):
            kinds.append("start")
        elif s == END:
            kinds.append("end")
        elif s == HEAD:
            kinds.append("head")
        elif CONFLICT_RX.match(m):
            kinds.append("conflict")  # 囲みの中でだけ、スクリプトの行とみなす（下）
        elif GENERATED_LINE_RX.match(m):
            kinds.append("gen")
        elif not o.strip():
            kinds.append("blank")
        else:
            kinds.append("other")  # コードの中の行も、人の書いた行
    n = len(kinds)
    blocks, broken, skip = [], False, set()

    def prev_nonblank(i):
        i -= 1
        while i >= 0 and kinds[i] == "blank":
            i -= 1
        return i

    def next_nonblank(i):
        i += 1
        while i < n and kinds[i] == "blank":
            i += 1
        return i

    for s in range(n):
        if kinds[s] != "start":
            continue
        e = s + 1
        while e < n and kinds[e] not in ("start", "end"):
            e += 1
        inner = range(s + 1, e)
        gens = [i for i in inner if kinds[i] == "gen"]
        others = [i for i in inner if kinds[i] in ("other", "head")]
        conf = [i for i in inner if kinds[i] == "conflict"]
        if conf and not (e < n and kinds[e] == "end" and conflict_ok([lines[i] for i in conf])):
            others += conf  # 組になっていない印の行は、人の書いた行とみなす
            conf = []
        p = prev_nonblank(s)
        headed = p >= 0 and kinds[p] == "head"
        if e < n and kinds[e] == "end":
            if not others and headed:
                blocks.append((s, e))
            elif not gens:
                continue  # 本文に書いた例、または見出しの無い空の組
            else:
                broken = True  # 見出しを書き換えた、または囲みの中に書き足した
            skip.update([s, e, *gens, *conf])
            if headed:
                skip.add(p)
        elif headed:
            # 見出しの後ろの始まりの印に、終わりの印が無い → いつも崩れている（その後ろに人が書いた行があっても、
            # 二つ目の囲みを足したり、前に書いた逆向きのリンクを、その記録のリンクとして読んだりしないため）
            broken = True
            skip.update([s, p, *gens])
        else:
            j = next_nonblank(s)
            while j < e and kinds[j] == "conflict":
                j = next_nonblank(j)
            if j < e and kinds[j] == "gen":
                broken = True  # 終わりの印が消えた
                skip.add(s)
                if headed:
                    skip.add(p)
                while j < e and kinds[j] in ("blank", "gen"):
                    if kinds[j] == "gen":
                        skip.add(j)
                    j += 1
    for h in range(n):
        if kinds[h] != "head":
            continue
        j = next_nonblank(h)
        if j < n and kinds[j] in ("gen", "end"):
            broken = True  # 始まりの印が消えた
            skip.add(h)
            while j < n and kinds[j] in ("blank", "gen"):
                if kinds[j] == "gen":
                    skip.add(j)
                j += 1
            if j < n and kinds[j] == "end":
                skip.add(j)
    return blocks, broken, skip, lines


def find_block(text: str):
    """自動の囲みを探す。戻り値：(囲みの始まり, 囲みの終わり) の位置（元の text の中）、None（まだ無い）、"broken"（崩れている）。
    崩れている、または囲みが二つ以上あるときは "broken"（どれを置き換えてよいか分からないので、書き込まずに知らせる）。"""
    blocks, broken, _, lines = analyze(text)
    if broken or len(blocks) > 1:
        return "broken"
    if not blocks:
        return None
    s, e = blocks[0]
    start = sum(len(x) + 1 for x in lines[:s])
    end = sum(len(x) + 1 for x in lines[:e]) + len(lines[e])
    return start, end


def strip_generated(text: str) -> str:
    """このスクリプトが書いた逆向きのリンク（囲みと崩れた囲みの、見出し・印・スクリプトの書いた行）を読み飛ばす。
    囲みの外の、同じ形の行（「関連」の欄の「- 相談：…」）は本文として読む。"""
    _, _, skip, lines = analyze(text)
    if not skip:
        return text
    return "\n".join("" if i in skip else x for i, x in enumerate(lines))


def _walk_root(base: Path) -> Path:
    """Windows で親フォルダ自体は短くても配下のファイルが 260 字を超える場合に備え、走査起点に拡張パス接頭辞を付ける。"""
    if os.name != "nt":
        return base
    s = str(base)
    if s.startswith(("\\\\?\\", "\\\\.\\")):
        return base
    abs_s = os.path.abspath(s)
    if abs_s.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + abs_s[2:])
    return Path("\\\\?\\" + abs_s)


def _glob_plain(base: Path, pattern: str, recursive: bool = False):
    bp = _walk_root(base)
    if not bp.exists():
        return []
    it = bp.rglob(pattern) if recursive else bp.glob(pattern)
    return sorted(Path(strip_long_prefix(str(p))) for p in it)


def collect_nodes():
    nodes = {}  # 相対パス -> {kind, keys(探す文字列), label, inject(逆向きを書き込むか)}

    def add(p: Path, kind, keys, label, inject):
        nodes[rel(p)] = {"kind": kind, "keys": keys, "label": label, "inject": inject, "path": p}

    for p in _glob_plain(HUB / "chats", "*.md"):
        if p.name != "README.md":
            add(p, "文字起こし", [p.name], p.stem, False)
    for p in _glob_plain(HUB / "records" / "meetings", "*/README.md"):
        add(p, "相談", [p.parent.name], p.parent.name, True)
    for p in _glob_plain(HUB / "records" / "experiments", "*/README.md"):
        add(p, "実験", [p.parent.name], p.parent.name, True)
    for p in _glob_plain(HUB / "records" / "sessions", "*.md"):
        m = SUMMARY_FILE_RX.match(p.name)
        if m:
            add(p, "会話", [p.name, m.group(2)], p.stem, True)
    for p in _glob_plain(HUB / "records" / "history", "*.md"):
        add(p, "経緯", [p.name], p.stem, True)
    dec = HUB / "hub" / "decisions.md"
    if fs_path(dec).exists():
        add(dec, "決定", ["hub/decisions.md"], "hub/decisions.md", True)
    for sub in ("briefs", "reports"):
        for p in _glob_plain(HUB / "hub" / sub, "*.md"):
            add(p, "指示書・報告", [f"hub/{sub}/{p.name}"], f"{sub}/{p.stem}", False)
    research = HUB / "hub" / "research.md"
    if fs_path(research).exists():
        add(research, "論旨", ["hub/research.md"], "hub/research.md", False)
    papers = HUB / "papers"
    for p in _glob_plain(papers, "*.md", recursive=True):
        # 章ごとのフォルダ（papers/<id>/chapters/…）も拾う。確認用の資料の出力（export/。git の外）は除く
        if "export" in p.relative_to(papers).parts[1:-1]:
            continue
        r = rel(p)
        add(p, "論旨", [r], r, False)
    for p in _glob_plain(HUB / "slides", "*/README.md"):
        # 相談の記録（records/meetings/<日付>_<題>/）と同じフォルダ名になることがあるため、slides/<フォルダ名> で探す
        add(p, "発表", [f"slides/{p.parent.name}"], p.parent.name, True)
    lit_index = HUB / "literature" / "index.md"
    if fs_path(lit_index).exists():
        add(lit_index, "文献", ["literature/index.md"], "literature/index.md", True)
    return nodes


def read(p: Path):
    """UTF-8 で読む。読めない字があれば置き換えて読む。開けなければ None。
    どちらのときも読めなかったファイルとして知らせ、そのファイルには書き込まない（中身を消さないため）。"""
    fp = fs_path(p)
    try:
        return fp.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        unreadable.append(rel(p))
        try:
            return fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    except OSError:
        unreadable.append(rel(p))
        return None


_texts = {}  # パス -> read の結果（リンクを集める間、同じファイルを何度も読まないため）


def read_once(p: Path):
    """read と同じ。一回の実行の中で、同じファイルは一度だけ読む（書き込む前には read で読み直す）。"""
    k = str(p)
    if k not in _texts:
        _texts[k] = read(p)
    return _texts[k]


_resolved = {}  # たたんだパスの字 -> たどった先（一回の実行の中で覚えておく）
_exists = {}  # たどった先の字 -> あるか


def resolve_key(s: str) -> str:
    """覚えておくときの鍵。Windows では、たどる前に「..」を字の上でたたむ（os.path.realpath と同じ）ので、たたんだ形にする
    （別の記録から同じ先を指すリンクをまとめる）。ほかの OS では、シンボリックリンクの後ろの「..」の意味が変わるので、そのまま。"""
    return os.path.normpath(s) if os.name == "nt" else s


def resolved(p) -> Path:
    """Path(p).resolve() と同じ先（シンボリックリンクやジャンクションをたどる）。同じパスは一度だけたどる。
    たどれなければ OSError か ValueError（呼ぶ側で、そのリンクを飛ばす）。"""
    k = resolve_key(strip_long_prefix(str(p)))
    r = _resolved.get(k)
    if r is None:
        r = Path(strip_long_prefix(os.path.realpath(str(fs_path(k)))))
        _resolved[k] = r
        _resolved.setdefault(resolve_key(str(r)), r)  # たどった先をもう一度たどっても同じ
    return r


def exists(p: Path) -> bool:
    k = str(p)
    e = _exists.get(k)
    if e is None:
        e = _exists[k] = os.path.exists(str(fs_path(p)))
    return e


def ascii_word(c: str) -> bool:
    return c.isascii() and (c.isalnum() or c == "_")


def find_keys(text, keys):
    """記録の名前が書かれた所を拾う。戻り値：{記録: 印の集まり}。
    - 名前は長いものから当て、長い名前に当たった所は、その中の短い名前では数えない（「ゼミ」と「ゼミ_続き」）
    - 前後の区切りは英数字で判定する。日本語の文の中に書いた名前（「会話1a2b3c4dで」「ゼミの相談で」）も拾う
    - str.find で探すので、記録が増えても遅くなりにくい"""
    found = {}
    taken = bytearray(len(text))
    for key, dst, hexid in keys:  # 長い順
        i = text.find(key)
        while i != -1:
            j = i + len(key)
            prev = text[i - 1] if i > 0 else ""
            # 文の頭（prev が空）は区切り。「"" in "-."」は真になるので、空かを先に見る
            before_ok = not (prev.isascii() and prev.isalnum()) if hexid else not (ascii_word(prev) or (prev != "" and prev in "-."))
            if before_ok and not any(taken[i:j]):
                m = TAIL_RX.match(text, j)
                end = m.end()
                nxt = text[end] if end < len(text) else ""
                after_ok = not (nxt.isascii() and nxt.isalnum()) if hexid else not (ascii_word(nxt) or nxt == "-")
                if after_ok:
                    taken[i:end] = b"\x01" * (end - i)
                    found.setdefault(dst, set())
                    if m.group(1):
                        found[dst].add(m.group(1))
            i = text.find(key, i + 1)
    return found


def anchors_of(p: Path):
    return set(re.findall(r'<a id="([\w-]+)"></a>', read_once(p) or ""))


def skip_target(t: str) -> bool:
    """確かめないリンク先：URL、同じファイルの中の印、git の外のもの、ひな形の書きかけ。"""
    return (re.match(r"^[a-zA-Z][\w+.-]*:", t) is not None or t.startswith("#") or "*" in t or "{{" in t
            or "records/sessions/raw/" in t or "/export/" in t or t.startswith("export/"))


def ignored_by_git(paths):
    """git に入れない場所（.gitignore。研究で足したものも含む）にあるパスの集まり。別の PC や取り直したハブでは無いので、切れたと数えない。"""
    rels = []
    hub_r = resolved(HUB)
    for p in paths:
        try:
            rels.append(rel_to(resolved(p), hub_r))
        except (OSError, ValueError):
            pass
    rels = list(dict.fromkeys(rels))  # 同じ先を指すリンクが多くても、一度だけ聞く
    if not rels:
        return set()
    # フォルダだけに当たる形（data/ など）は、無いパスには「/」を付けないと当たらない。両方で聞き、どちらかで当たれば外とする
    query = [y for x in rels for y in (x, x + "/")]
    try:
        # NUL で区切った bytes で渡す（文字列で渡すと、Windows では改行が CRLF に変わり、パスの末尾に \r が付くため）。
        # -v で、当たった形も受け取る（出力は「ファイル、行、形、パス」の四つずつを NUL で区切ったもの）
        r = subprocess.run(["git", "-C", str(HUB), "check-ignore", "--no-index", "--stdin", "-z", "-v"],
                           input=b"\0".join(x.encode("utf-8", "replace") for x in query) + b"\0", capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return set()
    parts = r.stdout.split(b"\0")
    out = set()
    for i in range(0, len(parts) - 3, 4):
        pattern = parts[i + 2].decode("utf-8", "replace").strip()  # 空白と「\r」を除く
        # 空の形は数えない（.gitignore が CRLF で取り出されると、空行の「\r」が、「/」で終わるすべてのパスに当たる形になるため）。
        # 「!」で始まる形は、外さない形（-v では、それに当たったパスも出る）
        if pattern and not pattern.startswith("!"):
            out.add(parts[i + 3].decode("utf-8", "replace").rstrip("/"))
    return out


def auto_region(lines):
    """会話の要約の冒頭の囲み（harness-session-archive が書く）の行の範囲 (始まりの行, 終わりの行)。無ければ None。
    最初の「## 」の見出しより前の、コード（``` の囲み）の外の始まりの印の行から、その後の最初の終わりの印の行まで。"""
    fence = False
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence:
            continue
        if line.startswith("## "):
            return None
        if AUTO_START_RX.match(line):
            for j in range(i + 1, len(lines)):
                if AUTO_END_RX.match(lines[j]):
                    return i, j
                if lines[j].startswith("## "):
                    return None
            return None
    return None


def mask_placeholders(text: str) -> str:
    """ひな形の書きかけ（1 行の {{…}}）を、同じ長さの空白に置き換える（ひな形の説明に書いた名前やリンクを拾わないため）。"""
    return PLACEHOLDER_RX.sub(lambda m: " " * len(m.group(0)), text)


def try_write(p: Path, text: str, bom_ok=True) -> bool:
    """書く。書けなければ知らせるために残して False（一つのファイルのせいで全体を止めない）。"""
    try:
        write_file(p, text, bom_ok)
        return True
    except OSError as e:
        # 理由にはパスを入れない（records/links.md は git に入るので、この PC のパスを書かないため）
        unwritable.append((rel(p), e.strerror or (str(e.args[0]) if e.args else type(e).__name__)))
        return False


def bare_path_exists(path: str) -> bool:
    """リンクにせずに書いた記録のパスが実在するか。後ろに続く説明（「（続きの回）」「の結果」）は名前に含めない。
    パスは、名前の中の「#」・空白・括弧で切れて渡されることがある（BARE_RX と、印を分ける「#」）。最後の部分が、
    実在する名前の頭で、その名前の次の字がそれらの字なら、実在するとみなす（「2026-01-15_相談 #2」の「2026-01-15_相談」）。"""
    if path in GENERATED:
        return True  # スクリプトが作る一覧（まだ作られていなくても、切れたとしない）
    cur = HUB
    parts = [x for x in path.split("/") if x]
    for k, part in enumerate(parts):
        if fs_path(cur / part).exists():
            cur = cur / part
            continue
        if (k == len(parts) - 1 and fs_path(cur).is_dir() and not re.search(r"\.[A-Za-z0-9]{1,6}$", part)
                and ("\u3040" <= part[0] <= "\u309f" or part[0] in "（「『【［〈《〔・：；？！〜～ー—")):
            return True  # 実在するフォルダの後ろに、ひらがなや全角記号の説明が続いている（例：records/meetings/（未作成）、records/meetings/の記録）
        try:
            names = [c.name for c in fs_path(cur).iterdir()]
        except OSError:
            return False
        if k == len(parts) - 1 and any(n.startswith(part) and len(n) > len(part)
                                       and (n[len(part)] in "#()" or n[len(part)].isspace()) for n in names):
            return True  # 名前の中の「#」・空白・括弧で切れた
        rest = [part[len(h):] for h in names if part.startswith(h)]
        return any(r and not (ascii_word(r[0]) or r[0] in "-.") for r in rest)
    return True


def _parse_table_rows(lines):
    """行の並びから最初に見つかった Markdown の表を (見出しの並び, データ行の並び) で返す。無ければ ([], [])。"""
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


def _col_index(headers, name, default):
    for idx, h in enumerate(headers):
        if h == name or h.startswith(name + "（"):
            return idx
    return default


EMPTY_WORKSTREAM_IDS = {"", "なし", "（なし）", "(なし)", "-", "—", "―", "–", "none", "n/a"}


def _clean_cell(cell: str) -> str:
    return cell.strip().strip("*`").strip()


def _is_placeholder_wid(wid: str) -> bool:
    return not wid or "{{" in wid or wid.lower() in EMPTY_WORKSTREAM_IDS


def check_workstreams_sync(hub: Path | None = None):
    """hub/workstreams.md と hub/state.md（「進行中の作業」）の行と状態の食い違いを一覧で返す（読み取りのみ）。
    導入の段 2 の項目（種類「導入」・imp-…）は state.md に写さない約束なので比べる対象から除く。"""
    base = hub or HUB
    ws_p, st_p = base / "hub" / "workstreams.md", base / "hub" / "state.md"
    if not fs_path(ws_p).exists() or not fs_path(st_p).exists():
        return []
    try:
        ws_text = fs_path(ws_p).read_text(encoding="utf-8-sig")
        st_text = fs_path(st_p).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return []

    ws_h, ws_rows = _parse_table_rows(ws_text.splitlines())
    if not ws_h:
        return []
    ws_id_i = _col_index(ws_h, "id", 0)
    ws_kind_i = _col_index(ws_h, "種類", 1)
    ws_st_i = _col_index(ws_h, "状態", len(ws_h) - 1)
    ws = {}
    for r in ws_rows:
        if len(r) <= max(ws_id_i, ws_st_i):
            continue
        wid = _clean_cell(r[ws_id_i])
        if _is_placeholder_wid(wid):
            continue
        kind = _clean_cell(r[ws_kind_i]) if len(r) > ws_kind_i else ""
        if kind == "導入" or wid.startswith("imp-"):
            continue
        ws[wid] = _clean_cell(r[ws_st_i])

    # hub/state.md の「## 進行中の作業」節だけを取り出して表を読む
    st_lines = st_text.splitlines()
    sec_lines, in_sec = [], False
    for line in st_lines:
        if line.startswith("## "):
            if in_sec:
                break
            if line.strip() == "## 進行中の作業":
                in_sec = True
                continue
        elif in_sec:
            sec_lines.append(line)
    st_h, st_rows = _parse_table_rows(sec_lines)
    if not st_h:
        return []
    st_id_i = _col_index(st_h, "id", 0)
    st_st_i = _col_index(st_h, "状態", len(st_h) - 1)
    st = {}
    for r in st_rows:
        if len(r) <= max(st_id_i, st_st_i):
            continue
        wid = _clean_cell(r[st_id_i])
        if _is_placeholder_wid(wid):
            continue
        st[wid] = _clean_cell(r[st_st_i])

    diffs = []
    for wid in sorted(set(ws) | set(st)):
        if wid not in st:
            diffs.append(f"`{wid}`：`hub/workstreams.md` にあるが `hub/state.md` に無い（状態：{ws[wid]}）")
        elif wid not in ws:
            diffs.append(f"`{wid}`：`hub/state.md` にあるが `hub/workstreams.md` に無い（状態：{st[wid]}）")
        elif ws[wid] != st[wid]:
            diffs.append(f"`{wid}`：状態が食い違っている（`workstreams.md`：{ws[wid]} ／ `state.md`：{st[wid]}）")
    return diffs


def _parse_literature_table(text: str):
    """literature/index.md の本文から「キー」列を読む。
    戻り値：(key_map {小文字キー: 正表記}, row_lines [(正表記キー, 行文字列)], issues [重複・未記入の文])。
    「キー」列が無い旧形式の表では ({}, [], []) を返す。"""
    clean_text = mask_comments(strip_generated(text))
    lines = clean_text.splitlines()
    fence = False
    headers, raw_rows = [], []
    i, n = 0, len(lines)
    while i < n:
        s = lines[i].strip()
        if s.startswith(("```", "~~~")):
            fence = not fence
            i += 1
            continue
        if not fence and s.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|?\s*$", lines[i + 1].strip()):
            headers = [c.strip() for c in s.strip("|").split("|")]
            j = i + 2
            while j < n:
                rs = lines[j].strip()
                if not rs.startswith("|"):
                    break
                raw_rows.append(([c.strip() for c in rs.strip("|").split("|")], lines[j]))
                j += 1
            break
        i += 1
    if not headers:
        return {}, [], []
    key_i = next((idx for idx, h in enumerate(headers) if h == "キー" or h.startswith("キー（")), None)
    if key_i is None:
        return {}, [], []
    bib_i = _col_index(headers, "書誌", 1 if key_i == 0 else 0)

    key_map = {}
    row_lines = []
    issues = []
    for row_no, (r, raw_line) in enumerate(raw_rows, start=1):
        cells = [_clean_cell(c) for c in r]
        if all(_is_placeholder_wid(c) for c in cells):
            continue
        key = cells[key_i] if key_i < len(cells) else ""
        if _is_placeholder_wid(key):
            label = cells[bib_i] if bib_i < len(cells) and not _is_placeholder_wid(cells[bib_i]) else ""
            if not label:
                label = next((c for c in cells if not _is_placeholder_wid(c)), "（内容不明）")
            if len(label) > 40:
                label = label[:40] + "…"
            issues.append(f"{row_no} 行目：文献キーが未記入（{label}）")
            continue
        norm = key.lower()
        if norm in key_map:
            issues.append(f"`{key}`：文献キーが重複している（`{key_map[norm]}` と同じ）")
        else:
            key_map[norm] = key
        row_lines.append((key_map[norm], raw_line))
    return key_map, row_lines, issues


def check_literature_keys(hub: Path | None = None):
    """literature/index.md の「キー」列に重複や未記入が無いかを確かめる（読み取りのみ）。
    「キー」列が無い旧形式の表では何も出さない（後方互換のため）。"""
    base = hub or HUB
    lit_p = base / "literature" / "index.md"
    if not fs_path(lit_p).exists():
        return []
    try:
        text = fs_path(lit_p).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return []
    _, _, issues = _parse_literature_table(text)
    return issues


def find_lit_keys(text: str, lit_keys: list[str]) -> set[str]:
    """本文（コードブロック外）に含まれる既知の文献キー（長い順）を境界付きで拾う。"""
    if not lit_keys:
        return set()
    fence_free = FENCE_RX.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    found = set()
    taken = bytearray(len(fence_free))
    for key in lit_keys:
        i = fence_free.find(key)
        while i != -1:
            j = i + len(key)
            prev = fence_free[i - 1] if i > 0 else ""
            nxt = fence_free[j] if j < len(fence_free) else ""
            before_ok = not (ascii_word(prev) or (prev != "" and prev in "-."))
            after_ok = not (ascii_word(nxt) or nxt == "-")
            if before_ok and after_ok and not any(taken[i:j]):
                taken[i:j] = b"\x01" * (j - i)
                found.add(key)
            i = fence_free.find(key, i + 1)
    return found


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


_relpaths = {}  # (元のフォルダ, 先) -> 相対パス（一回の実行の中で覚えておく）


def relpath(dst: Path, src_dir: Path) -> str:
    """os.path.relpath(dst, src_dir) を「/」で区切ったもの。どちらもハブの中なら、ハブからの相対の字の上で求める
    （記録が多いと os.path.relpath が遅いため）。名前は、os.path.relpath と同じく os.path.normcase で比べる。"""
    try:
        a = [x for x in rel_to(src_dir, HUB).split("/") if x not in ("", ".")]
        b = [x for x in rel_to(dst, HUB).split("/") if x not in ("", ".")]
    except ValueError:
        a = b = [".."]
    if ".." in a or ".." in b:
        return os.path.relpath(dst, src_dir).replace("\\", "/")
    i = 0
    while i < len(a) and i < len(b) and os.path.normcase(a[i]) == os.path.normcase(b[i]):
        i += 1
    return "/".join([".."] * (len(a) - i) + b[i:]) or "."


def link_to(src_dir: Path, dst: Path, anchor=None) -> str:
    """src_dir から dst へのリンクの先。名前の「%」と「#」は %25、%23 にする（「#」は印の区切り、「%」は %xx と読まれるため）。"""
    k = (str(src_dir), str(dst))
    r = _relpaths.get(k)
    if r is None:
        r = relpath(dst, src_dir).replace("%", "%25").replace("#", "%23")
        _relpaths[k] = r
    if anchor:
        r += f"#{anchor}"
    return f"<{r}>" if (" " in r or "(" in r or ")" in r) else r


def main():
    try:
        _main()
    finally:
        if _LOCK.held:
            release_lock()


def _main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # 書けない字（対になっていないサロゲート）は置き換える
    hook, check, strict = "--hook" in sys.argv, "--check" in sys.argv, "--strict" in sys.argv
    if not fs_path(HUB / "hub").exists():
        return
    main_hub = main_hub_of_worktree()
    if main_hub is not None:
        # ハブのワークツリーの中では何もしない（元のハブで作り直す）
        if not hook:
            print(f"ハブのワークツリーの中なので、何もしない。元のハブのスクリプトを動かす：\n"
                  f"  python -X utf8 \"{main_hub / '.claude/skills/harness-record-links/scripts/record_links.py'}\" "
                  + " ".join(x for x in sys.argv[1:] if x != "--hook"))
        return
    # フックからは長く待たない（持ち時間が短いため）。どちらのスクリプトも毎回すべてを作り直すので、次の実行で追いつく
    if not check and not acquire_lock(20 if hook else 120):
        if not hook:
            print(f"ほかの実行が終わらないので、何もしない（{LOCK} が残っていれば、動いている実行が無いことを確かめて消す）")
        return
    nodes = collect_nodes()
    if not check:
        # 止められた実行が残した一時ファイルを消す（書き込むかもしれない記録のフォルダ、records/、chats/）
        clean_temps(dict.fromkeys([str(v["path"].parent) for v in nodes.values() if v["inject"]]
                                  + [str(HUB / "records"), str(HUB / "chats")]))
    keys = sorted(((k, n, bool(re.fullmatch(r"[0-9a-f]{8}", k))) for n, v in nodes.items() for k in v["keys"]),
                  key=lambda x: -len(x[0]))
    by_path = {resolved(v["path"]): n for n, v in nodes.items()}
    out_edges = {n: {} for n in nodes}   # src -> {dst: set(anchors)}
    broken = []
    anchor_cache = {}
    lit_key_map, lit_row_lines, lit_key_issues = {}, [], []
    if "literature/index.md" in nodes:
        lit_raw = read_once(nodes["literature/index.md"]["path"])
        if lit_raw is not None:
            lit_key_map, lit_row_lines, lit_key_issues = _parse_literature_table(lit_raw)
    lit_auto_keys = sorted((k for k in lit_key_map.values() if LIT_AUTO_KEY_RX.match(k)), key=lambda x: -len(x))

    def check_anchor(src, dst, a):
        if dst == "literature/index.md" and lit_key_map:
            if LIT_ANCHOR_RX.match(a):
                if dst not in anchor_cache:
                    anchor_cache[dst] = anchors_of(nodes[dst]["path"])
                if a.lower() not in lit_key_map and a not in anchor_cache[dst]:
                    broken.append((src, f"{dst}#{a}", "文献キーが無い"))
            return
        if not ANCHOR_ID_RX.match(a):
            return  # 見出しへの印などは確かめない
        if dst not in anchor_cache:
            anchor_cache[dst] = anchors_of(nodes[dst]["path"])
        if a not in anchor_cache[dst]:
            broken.append((src, f"{dst}#{a}", "印が無い"))

    hub_res = resolved(HUB)

    def generated_target(*cs):
        """たどった先のどれかが、スクリプトが作る一覧（GENERATED）か。"""
        for c in cs:
            try:
                if rel_to(c, hub_res) in GENERATED:
                    return True
            except ValueError:
                pass
        return False

    missing = []  # 先が無いリンク（あとで、git に入れない場所のものを除く）
    broken_blocks = []  # 末尾の囲みが崩れている記録（書き込まない）
    sources = [n for n, v in nodes.items() if v["kind"] != "文字起こし"]
    for src in sources:
        if not check:  # --check ではロックを取らない
            keep_lock()
        sp = nodes[src]["path"]
        raw_text = read_once(sp)
        if raw_text is None:
            continue  # 開けなかった（読めなかったファイルとして知らせる）
        if nodes[src]["inject"] and find_block(raw_text) == "broken":
            broken_blocks.append(src)
        # ひな形の書きかけ（{{…}}）の中は、名前もリンクも探さない
        text = mask_placeholders(strip_generated(raw_text))
        sp_dir = str(sp.parent)

        def names(t_all, report, row_tag=None):
            """記録の名前が書かれた所を拾う。report が偽なら、印が無くても出さない（リンクとしては数える）。"""
            for dst, anchors in find_keys(t_all, keys).items():
                if dst == src:
                    continue
                norm_anchors = {lit_key_map.get(a.lower(), a) if dst == "literature/index.md" else a for a in anchors}
                out_edges[src].setdefault(dst, set()).update(norm_anchors)
                if row_tag:
                    out_edges[src][dst].add(row_tag)
                if report:
                    for a in sorted(anchors):
                        check_anchor(src, dst, a)

        def scan(t_all, report, row_tag=None):
            """Markdown のリンクの先を、その記録のフォルダから（無ければハブから）たどって確かめる。
            コードの中に書いた例（``` の囲みと `…`）は確かめない。report が偽なら、先のファイルや印が無くても出さない
            （先があれば、リンクとしては数える）。"""
            code_free = INLINE_CODE_RX.sub(" ", FENCE_RX.sub(" ", t_all))
            for m in LINK_RX.finditer(code_free):
                t = m.group(1).strip("<>").strip()
                if skip_target(t):
                    continue
                # 最初の「#」で印と分けてから %xx を戻す（名前の「#」は %23 と書かれる）
                path_part, _, anchor = t.partition("#")
                path_part, anchor = unquote(path_part), unquote(anchor)
                if not path_part:
                    continue
                # その記録のフォルダからたどる。無いときだけ、ハブからもたどる
                try:
                    c1 = resolved(os.path.join(sp_dir, path_part))
                    hit = c1 if exists(c1) else None
                    if hit is None:
                        c2 = resolved(os.path.join(str(HUB), path_part))
                        hit = c2 if exists(c2) else None
                except (OSError, ValueError):
                    continue
                if hit is None:
                    if generated_target(c1, c2):
                        continue  # スクリプトが作る一覧（まだ作られていなくても、切れたとしない）
                    if report:
                        missing.append((src, t, [c1, c2]))
                    continue
                try:
                    dst = by_path.get(hit) or by_path.get(resolved(hit / "README.md"))
                except (OSError, ValueError):
                    continue
                if dst and dst != src:
                    out_edges[src].setdefault(dst, set())
                    if row_tag:
                        out_edges[src][dst].add(row_tag)
                    if anchor:
                        norm_a = lit_key_map.get(anchor.lower(), anchor) if dst == "literature/index.md" else anchor
                        out_edges[src][dst].add(norm_a)
                        if report:
                            check_anchor(src, dst, anchor)
            if not report:
                return
            # リンクにせずに書いた記録のパスで、実在しないもの（``` の囲みの中の例は除く）
            fence_free = FENCE_RX.sub(" ", t_all)
            for m in BARE_RX.finditer(fence_free):
                if m.start() > 0 and fence_free[m.start() - 1] in "(<":
                    continue  # リンクの先は、上で確かめた
                path = BARE_LEAD_RX.sub("", m.group(0).split("#")[0])  # 前の「../」「./」は外して、ハブから確かめる
                k = path.find(".md")
                path = (path[:k + 3] if k != -1 else path).rstrip("/")
                if skip_target(path):
                    continue
                if not bare_path_exists(path):
                    missing.append((src, path, [HUB / path]))

        # 会話の要約の冒頭の囲み（コミットの件名、分岐元の題）と題の行（40 字で切った題は、パスの途中で終わることがある）は、
        # だれも直せないので、先のファイルや印が無くても出さない
        lines_t = text.split("\n")
        quiet = set()
        if nodes[src]["kind"] == "会話":
            # 囲みの印（それ自体が注釈の形）は、注釈を空白にする前の行で探す
            region = auto_region(lines_t)
            if region:
                quiet.update(range(region[0], region[1] + 1))
            first = next((i for i, x in enumerate(lines_t) if x.strip()), None)
            if first is not None and lines_t[first].startswith("# 会話の要約："):
                quiet.add(first)
        # HTML の注釈の中は、名前もリンクも探さない（行の数は変わらないので、上の行の番号はそのまま使える）
        text = mask_comments(text)
        lines_t = text.split("\n")
        if quiet:
            loud_t = "\n".join("" if i in quiet else x for i, x in enumerate(lines_t))
            quiet_t = "\n".join(x if i in quiet else "" for i, x in enumerate(lines_t))
            names(loud_t, True)
            names(quiet_t, False)
            scan(loud_t, True)
            scan(quiet_t, False)
        else:
            names(text, True)
            scan(text, True)
        if src == "literature/index.md" and lit_row_lines:
            # 表の各行にあるリンク・記録名に、その行の文献キーを紐づける（獲得元の相談・報告・発表の逆リンクに文献キーを出すため）
            for row_key, row_line in lit_row_lines:
                rt = mask_placeholders(row_line)
                names(rt, False, row_tag=row_key)
                scan(rt, False, row_tag=row_key)
        elif src != "literature/index.md" and lit_auto_keys and "literature/index.md" in nodes:
            # ほかの記録の本文にある BibTeX 風の文献キー（author2024 など）も literature/index.md へのリンクとして拾う
            matched_keys = find_lit_keys(text, lit_auto_keys)
            if matched_keys:
                out_edges[src].setdefault("literature/index.md", set()).update(matched_keys)
    ign = ignored_by_git([c for _, _, cs in missing for c in cs])
    hub_r = resolved(HUB)
    for src, t, cs in missing:
        rels = set()
        for c in cs:
            try:
                rels.add(rel_to(resolved(c), hub_r))
            except (OSError, ValueError):
                pass
        if not (rels & ign):
            broken.append((src, t, "ファイルが無い"))
    broken = sorted(set(broken))

    in_edges = {n: {} for n in nodes}
    for src, dsts in out_edges.items():
        for dst, anchors in dsts.items():
            in_edges[dst][src] = anchors

    # どの相談の記録にもつながっていない文字起こし（冒頭の「相談の記録：なし」は除く）
    unlinked = []
    for n, v in nodes.items():
        if v["kind"] != "文字起こし":
            continue
        if any(nodes[s]["kind"] == "相談" for s in in_edges[n]):
            continue
        if NO_MEETING_RX.search(read_once(v["path"]) or ""):
            continue
        unlinked.append(n)

    ws_diffs = check_workstreams_sync()

    if check:
        print(f"切れたリンク：{len(broken)}")
        for b in broken:
            print("  ", *b)
        print(f"相談の記録につながっていない文字起こし：{len(unlinked)}")
        for n in unlinked:
            print("  ", n)
        print(f"作業一覧と現在地の食い違い：{len(ws_diffs)}")
        for d in ws_diffs:
            print("  ", d)
        if lit_key_issues:
            print(f"文献キーの重複・未記入：{len(lit_key_issues)}")
            for d in lit_key_issues:
                print("  ", d)
        if unreadable:
            print(f"読めなかったファイル（UTF-8 でない、または開けない）：{len(set(unreadable))}")
            for n in sorted(set(unreadable)):
                print("  ", n)
        if broken_blocks:
            print(f"末尾の囲みが崩れている記録（書き込まない）：{len(broken_blocks)}")
            for n in broken_blocks:
                print("  ", n)
        if strict and not hook and (broken or unlinked or ws_diffs or lit_key_issues or unreadable or broken_blocks):
            sys.exit(1)
        return

    def grouped(items, base_dir, with_anchor):
        by = {}
        for n, anchors in items:
            by.setdefault(nodes[n]["kind"], []).append((n, anchors))
        lines = []
        for kind in KIND_ORDER:
            if kind not in by:
                continue
            parts = []
            for n, anchors in sorted(by[kind]):
                s = f"[{nodes[n]['label']}]({link_to(base_dir, nodes[n]['path'])})"
                if with_anchor and anchors:
                    s += "（" + "、".join(f"#{a}" for a in sorted(anchors)) + "）"
                parts.append(s)
            lines.append(f"- {kind}：" + "、".join(parts))
        return lines

    # 各記録の末尾に、指しているもの
    for n, v in nodes.items():
        keep_lock()
        if not v["inject"] or rel(v["path"]) in GENERATED or rel(v["path"]) in unreadable or n in broken_blocks:
            continue  # 読めなかったファイルには書き込まない（字を置き換えたまま書き戻さないため）
        p = v["path"]
        text = read(p)
        if text is None or rel(p) in unreadable or not fs_path(p).exists():
            continue  # 開けない、または途中で名前が変わった・消えたファイルには書き込まない（中身を消したり、写しを作ったりしないため）
        items = [(s, a) for s, a in in_edges[n].items()]
        body = grouped(items, p.parent, True) or ["- （まだ無い）"]
        block = "\n".join([START, *body, END])
        b = find_block(text)
        if b == "broken":
            if n not in broken_blocks:
                broken_blocks.append(n)  # 読んだ後に崩れた
            continue
        if b:
            new = text[:b[0]] + block + text[b[1]:]
        else:
            new = text.rstrip("\n") + f"\n\n{HEAD}\n\n{block}\n"
        if new != text:
            try_write(p, new)  # 書けなければ知らせて、ほかの記録を続ける

    # chats/README.md（records/links.md より先に書く。書けなかったことを records/links.md に出せるように）
    chats_md = HUB / "chats" / "README.md"
    C = ["# 文字起こしと指導教員の記録の一覧", "",
         "`harness-record-links` が作る一覧。人も Claude も直接書き換えない。各文字起こしを使った相談・会話・決定などを並べる（文字起こしの本文には手を加えない）。", "",
         "| 文字起こし | 使っている記録 |", "|---|---|"]
    for n, v in nodes.items():
        if v["kind"] != "文字起こし":
            continue
        users = grouped(list(in_edges[n].items()), chats_md.parent, False)
        cell = "<br>".join(u[2:] for u in users) if users else "（まだ無い）"
        C.append(f"| [{v['label']}]({link_to(chats_md.parent, v['path'])}) | {cell} |")
    if fs_path(chats_md.parent).exists():
        try_write(chats_md, "\n".join(C) + "\n", bom_ok=False)  # すべてをスクリプトが作る一覧

    # records/links.md
    links_md = HUB / "records" / "links.md"
    L = ["# 記録どうしのリンク", "",
         "`harness-record-links` が、各記録の「関連」の欄などから作る一覧。人も Claude も直接書き換えない。横断して調べるときは、まずここを読む。", "",
         "- 指しているもの：その記録が書いているリンク",
         "- 指されているもの：その記録を指している記録（各記録の末尾にも同じものがある）", ""]
    if broken:
        L += ["## 切れたリンク", ""] + [f"- {s} → `{d}`（{why}）" for s, d, why in broken] + [""]
    if unreadable:
        L += ["## 読めなかったファイル", "",
              "UTF-8 でないファイルは字を置き換えて読んだので、リンクを取りこぼしているかもしれない（UTF-8 で保存し直す）。"
              "開けなかったファイルは読んでいない。どちらにも、逆向きのリンクは書き込んでいない。", ""]
        L += [f"- `{n}`" for n in sorted(set(unreadable))] + [""]
    if broken_blocks:
        L += ["## 末尾の囲みが崩れている記録", "",
              "末尾の「この記録を指しているもの（自動）」の見出しと囲みの印（始まりと終わり）の組が崩れているので、書き込んでいない"
              "（印の片方が欠けた、見出しを書き換えた、囲みの中に書き足した、囲みが二つある）。"
              "見出しから囲みの終わりまでを消せば（書き足した行は本文に移す）、次に作り直したときに新しく足される。", ""]
        L += [f"- `{n}`" for n in broken_blocks] + [""]
    if unwritable:
        L += ["## 書けなかったファイル", "",
              "読み取り専用、パスが長すぎるなどで、書き込めなかったファイル。ほかのファイルは書いた。直せば、次に作り直したときに書かれる。", ""]
        L += [f"- `{n}`（{why}）" for n, why in unwritable] + [""]
    if unlinked:
        L += ["## 相談の記録につながっていない文字起こし", "",
              "どの相談の記録にも書かれていない文字起こし。`harness-meeting-record` でつなぐ。相談ではないものは、文字起こしの冒頭の「相談の記録」の行を「なし」にする。", ""]
        L += [f"- [{nodes[n]['label']}]({link_to(links_md.parent, nodes[n]['path'])})" for n in unlinked] + [""]
    if ws_diffs:
        L += ["## 作業一覧と現在地の食い違い", "",
              "`hub/workstreams.md` と `hub/state.md` の「進行中の作業」の表がそろっていない。統括がそろえる（導入の段 2 の `imp-…` は除く）。", ""]
        L += [f"- {d}" for d in ws_diffs] + [""]
    if lit_key_issues:
        L += ["## 文献キーの重複・未記入", "",
              "`literature/index.md` の「キー」列に重複または未記入がある。一意な短い文献キー（例：`author2024`、`author2024a`）にそろえる。", ""]
        L += [f"- {d}" for d in lit_key_issues] + [""]
    for kind in KIND_ORDER:
        ns = [n for n, v in nodes.items() if v["kind"] == kind and (out_edges[n] or in_edges[n])]
        if not ns:
            continue
        L += [f"## {kind}", ""]
        for n in ns:
            L.append(f"### [{nodes[n]['label']}]({link_to(links_md.parent, nodes[n]['path'])})")
            L.append("")
            outs = grouped(list(out_edges[n].items()), links_md.parent, True)
            ins = grouped(list(in_edges[n].items()), links_md.parent, True)
            if outs:
                L += ["指しているもの：", ""] + outs + [""]
            if ins:
                L += ["指されているもの：", ""] + ins + [""]
    try_write(links_md, "\n".join(L).rstrip() + "\n", bom_ok=False)  # すべてをスクリプトが作る一覧
    if not hook:
        n_edges = sum(len(d) for d in out_edges.values())
        ws_msg = f"、作業一覧と現在地の食い違い {len(ws_diffs)} 件" if ws_diffs else ""
        lit_msg = f"、文献キーの重複・未記入 {len(lit_key_issues)} 件" if lit_key_issues else ""
        print(f"記録 {len(nodes)} 件、リンク {n_edges} 本。切れたリンク {len(broken)} 件、"
              f"相談の記録につながっていない文字起こし {len(unlinked)} 件、"
              f"読めなかったファイル {len(set(unreadable))} 件、囲みが崩れている記録 {len(broken_blocks)} 件、"
              f"書けなかったファイル {len(unwritable)} 件{ws_msg}{lit_msg}（records/links.md）")
        if unwritable:
            print("次のファイルは書けなかった（ほかのファイルは続けた。直せば、次に動かしたときに書かれる）：")
            for n, why in unwritable:
                print(f"  {n}（{why}）")
    if strict and not hook and (broken or unlinked or ws_diffs or lit_key_issues or unreadable or broken_blocks or unwritable):
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        if "--hook" in sys.argv:
            print(f"record_links: {e}", file=sys.stderr)
            sys.exit(0)
        raise
