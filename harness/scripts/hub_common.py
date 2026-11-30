"""研究ハブのスクリプト（session_archive.py、record_links.py、claude_history.py）が共通で使う処理。

- ロックの取得・更新・解放（HubLock）
- 一時ファイルを使った安全な書き込みと古い一時ファイルの片づけ
- ハブのワークツリー判定
- git のマージ衝突マーカーの組チェック
- Claude Code の会話 JSONL を読むための基本ユーティリティ
"""
from __future__ import annotations

import atexit
import os
import re
import secrets
import stat
import subprocess
import time
from datetime import datetime
from pathlib import Path

# これより古いロックは、止められた実行が残したものとして外す。会話の終わりのフック（.claude/settings.json の timeout は 180 秒）や
# 手動実行が長く動くあいだは、20 秒ごとにロックの時刻を新しくする（HubLock.keep）ので、これより古いものは確かに止まっている
STALE_SEC = 90
# 一時ファイルの名前（make_temp）
TEMP_RX = re.compile(r"^\.t(?:[0-9a-f]{2}|[0-9a-f]{8})\.tmp$")
TEMP_STALE_SEC = 600  # これより古い一時ファイルは、止められた実行が残したもの
# git のマージがぶつかったときに入る印の行
CONFLICT_RX = re.compile(r"^(?:<<<<<<< |>>>>>>> |\|\|\|\|\|\|\| ).*$|^=======[ \t]*$")
# 会話の要約のファイル名（records/sessions/<開始日>_<8 桁の小文字 16 進数>.md）
SUMMARY_FILE_RX = re.compile(r"^(\d{4}-\d{2}-\d{2})_([0-9a-f]{8})\.md$")

SKIP_PREFIXES = (
    "<system-reminder", "<local-command", "<side-sessions", "<task-notification",
    "[Request interrupted", "<ci-monitor-event", "<user-prompt-submit-hook",
)
# Claude Code がスラッシュコマンドの発言に書く印。いまの版は <command-name> から始め、<command-message>、<command-args> と続く
COMMAND_TAGS = ("<command-name>", "<command-message>", "<command-args>")


def conflict_ok(marks) -> bool:
    """囲みの中にある、git のぶつかりの印の行が、組（<<<<<<< 〜 [||||||| 〜] ======= 〜 >>>>>>>）としてそろっているか。
    そろっていなければ、ぶつかった所が囲みの外まで続いている（人の書いた行を含むかもしれない）。"""
    st = 0  # 0：組の外、1：<<<<<<< の後、2：||||||| の後、3：======= の後
    for m in marks:
        if m.startswith("<<<<<<< ") and st == 0:
            st = 1
        elif m.startswith("||||||| ") and st == 1:
            st = 2
        elif m.rstrip() == "=======" and st in (1, 2):
            st = 3
        elif m.startswith(">>>>>>> ") and st == 3:
            st = 0
        else:
            return False
    return st == 0


def main_hub_of_worktree(hub: Path):
    """ハブのワークツリーの中で動いているなら、元のハブのフォルダを返す（そうでなければ None）。
    サブモジュールや --separate-git-dir のハブは、ワークツリーとはみなさない。"""
    try:
        r = subprocess.run(["git", "-C", str(hub), "rev-parse", "--absolute-git-dir", "--git-common-dir"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return main_hub_by_git_file(hub)
    lines = r.stdout.split("\n")
    if r.returncode != 0 or len(lines) < 2 or not lines[1].strip():
        return main_hub_by_git_file(hub)
    git_dir = Path(lines[0].strip()).resolve()
    common = Path(lines[1].strip())
    common = (common if common.is_absolute() else hub / common).resolve()
    return common.parent if git_dir != common else None


def main_hub_by_git_file(hub: Path):
    """git が動かないとき：ワークツリーでは .git がファイル（gitdir: <元>/.git/worktrees/<名前>）。分からなければ、何も書かない側に倒す。"""
    g = hub / ".git"
    if not g.is_file():
        return None
    try:
        line = g.read_text(encoding="utf-8").strip()
    except OSError:
        return hub
    if not line.startswith("gitdir:"):
        return hub
    gd = Path(line.split(":", 1)[1].strip())
    gd = (gd if gd.is_absolute() else hub / gd).resolve()
    return gd.parents[2] if gd.parent.name == "worktrees" and len(gd.parents) > 2 else hub


def fs_path(p: Path | str) -> Path:
    """Windows で 260 字を超えるパスをそのまま扱えるように、長いパスには拡張パス接頭辞（\\\\?\\）を付ける。
    ほかの OS や短いパスはそのまま Path で返す。"""
    path = Path(p)
    if os.name != "nt":
        return path
    s = str(path)
    if s.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    abs_s = os.path.abspath(s)
    if len(abs_s) < 240:
        return path
    if abs_s.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + abs_s[2:])
    return Path("\\\\?\\" + abs_s)


def strip_long_prefix(s: str) -> str:
    """Windows の拡張パス接頭辞（\\\\?\\、\\\\?\\UNC\\）を外す（表示やパス比較のため）。"""
    if os.name != "nt":
        return s
    if s.startswith("\\\\?\\UNC\\"):
        return "\\\\" + s[8:]
    if s.startswith("\\\\?\\"):
        return s[4:]
    return s


def same_text(path: Path, text: str, bom_ok: bool = True) -> bool:
    """いまのファイルの中身が text と同じか（改行の種類は問わない）。BOM の有無は、bom_ok のときだけ問わない
    （すべてをスクリプトが作る一覧では、BOM が付いたら書き直す。人の書いた記録は、BOM だけでは書き直さない）。"""
    try:
        return fs_path(path).read_text(encoding="utf-8-sig" if bom_ok else "utf-8") == text
    except (OSError, UnicodeDecodeError):
        return False


def encodable(text: str) -> str:
    """UTF-8 で書けない字（対になっていないサロゲート。JSON の「\\ud83d」だけの字など）を「?」に置き換える
    （一つの字のせいで、書けずに全体が止まらないように）。"""
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-8", "replace").decode("utf-8")


def make_temp(d: Path):
    """d の中に一時ファイルを作って開く。戻り値：(fd, パス)。
    名前は短く（.t と英数字 2 字と .tmp）、書く先の名前によらない。書く先のパスが長さの上限（Windows）に収まっていれば、
    一時ファイルのパスも収まるように。.gitignore の「.*.tmp」に当たる。"""
    d = fs_path(d)
    for i in range(80):
        tmp = d / f".t{secrets.token_hex(1 if i < 64 else 4)}.tmp"
        try:
            fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o666)
        except FileExistsError:
            continue  # 同じ名前の一時ファイルがある（同時に動いた実行か、止められた実行の残り）
        return fd, str(tmp)
    raise FileExistsError("一時ファイルを作れない（同じ名前の一時ファイルが多すぎる）")


def write_target(path: Path) -> Path:
    """一時ファイルから入れ替える先。シンボリックリンクなら、リンクを残して先のファイルを書く（リンクをふつうのファイルに
    置き換えないため）。書き込めないファイル（読み取り専用など）は、どの OS でも PermissionError（入れ替えれば書けてしまう
    OS でも、書かないと決めたものを書き換えないため。Windows では、入れ替えのやり直しで待たないため）。"""
    path = fs_path(path)
    if os.path.islink(path):
        path = fs_path(os.path.realpath(path))
    if path.exists() and not os.access(path, os.W_OK):
        raise PermissionError("読み取り専用")
    return path


def keep_mode(tmp, path: Path):
    """入れ替える前に、いまのファイルの許可の設定（実行の可否など）を一時ファイルに写す。できなければそのまま。"""
    try:
        os.chmod(tmp, stat.S_IMODE(os.stat(fs_path(path)).st_mode))
    except OSError:
        pass


def replace(tmp, path):
    """入れ替える。Windows では、ほかのプログラムが一瞬開いていると失敗するので、数回やり直す。"""
    target = fs_path(path)
    for i in range(10):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if i == 9:
                raise
            time.sleep(0.2)


def clean_temps(dirs):
    """止められた実行が残した一時ファイル（make_temp の名前で、TEMP_STALE_SEC より古いもの）を消す。ほかのファイルは触らない。
    ロックを取った後に呼ぶ（そのときに一時ファイルを書いている実行は無い）。時刻は、書き換えと作成（Windows）・属性の変更
    （ほかの OS）の新しい方で見る（写した一時ファイルは、元のファイルの時刻を受け継ぐため）。消せなくても続ける。"""
    now = time.time()
    for d in dirs:
        try:
            entries = list(os.scandir(fs_path(d)))
        except OSError:
            continue
        for e in entries:
            if not TEMP_RX.match(e.name):
                continue
            try:
                st = e.stat(follow_symlinks=False)
                if stat.S_ISREG(st.st_mode) and now - max(st.st_mtime, st.st_ctime) > TEMP_STALE_SEC:
                    os.unlink(fs_path(e.path))
            except OSError:
                pass


def write_text(path: Path, text: str, bom_ok: bool = True):
    """改行は LF にそろえ、一時ファイルに書いてから入れ替える。
    途中で止まっても壊れたファイルを残さず、中身が変わらなければ書かない（core.autocrlf=true で、
    中身の同じファイルが変更として出ないように）。bom_ok が偽なら、BOM が付いていれば外して書き直す。"""
    text = encodable(text)
    path = write_target(path)
    if same_text(path, text, bom_ok):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = make_temp(path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        keep_mode(tmp, path)
        replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class HubLock:
    """同時に動いた別の会話のフックや、ハブの別スクリプトと順番に動くためのロック。"""

    def __init__(self, lock_path: Path, stale_sec: int = STALE_SEC):
        self.path = lock_path
        self.stale_sec = stale_sec
        self.held = False
        self._last_touch = 0.0
        self._registered = False

    def owner(self):
        """ロックに書かれた、取った実行のプロセスの番号（字のまま）。読めなければ None。"""
        try:
            return fs_path(self.path).read_text(encoding="ascii", errors="replace").strip()
        except OSError:
            return None

    def acquire(self, wait: float = 120) -> bool:
        lp = fs_path(self.path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + wait
        while True:
            try:
                fd = os.open(lp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode("ascii"))
                os.close(fd)
                self.held = True
                if not self._registered:
                    atexit.register(self.release)
                    self._registered = True
                return True
            except FileExistsError:
                try:
                    if time.time() - lp.stat().st_mtime > self.stale_sec:
                        own = self.owner()
                        # 外す直前に、もう一度古さと中身を確かめる（同時に待っていた別の実行が、古いロックを外して
                        # 新しく取ったロックを、こちらが外さないように）
                        if time.time() - lp.stat().st_mtime > self.stale_sec and self.owner() == own:
                            lp.unlink(missing_ok=True)
                            continue
                except OSError:
                    pass
                if time.time() > deadline:
                    return False
                time.sleep(0.2)

    def release(self):
        """ロックを外す。中身がこの実行のプロセスの番号のときだけ（古いとして外された後に、別の実行が取ったロックを消さないため）。"""
        try:
            if self.owner() == str(os.getpid()):
                fs_path(self.path).unlink(missing_ok=True)
        except OSError:
            pass
        self.held = False

    def keep(self):
        """長く動くとき、ロックが古いものと見なされないように、ときどき時刻を新しくする。ロックを取っていなければ何もしない。"""
        if not self.held:
            return
        now = time.time()
        if now - self._last_touch > 20:
            try:
                os.utime(fs_path(self.path))
            except OSError:
                pass
            self._last_touch = now


def strip_reminders(t: str) -> str:
    """<system-reminder> 〜 </system-reminder> の囲みを除く（re.sub の「.*?」と同じ結果）。
    str.find で探す（閉じていない始まりの印が多く並んでも、印ごとに終わりまで読み直さないため）。"""
    o, c = "<system-reminder>", "</system-reminder>"
    if o not in t:
        return t
    out, pos = [], 0
    while True:
        i = t.find(o, pos)
        if i == -1:
            break
        j = t.find(c, i + len(o))
        if j == -1:
            break  # 閉じていない（後ろの始まりの印も閉じていない）
        out.append(t[pos:i])
        pos = j + len(c)
    out.append(t[pos:])
    return "".join(out)


def tag_text(t: str, name: str):
    """<name> 〜 </name> の間の字（re.search の「<name>(.*?)</name>」と同じ）。無ければ None。
    閉じた印のある最初の始まりの印は、いつも最初の始まりの印なので、str.find で一度だけ探す。"""
    o, c = f"<{name}>", f"</{name}>"
    i = t.find(o)
    if i == -1:
        return None
    j = t.find(c, i + len(o))
    return None if j == -1 else t[i + len(o):j]


def encode_project(path: str) -> str:
    """Claude Code が作業ディレクトリから履歴のフォルダ名を作る規則（英数字以外を - に）。"""
    return re.sub(r"[^A-Za-z0-9]", "-", strip_long_prefix(str(fs_path(path).resolve())))


def norm_path(p: str) -> str:
    """作業ディレクトリを比べる形。大文字と小文字は、Windows でだけ同じとみなす（os.path.normcase）。"""
    return os.path.normcase(strip_long_prefix(str(fs_path(p).resolve()))).rstrip("\\/")


def fold_name(s: str) -> str:
    """履歴のフォルダの名前を比べる形。Windows ではフォルダの名前の大文字・小文字がそろわないことがあるので、Windows でだけ小文字に。"""
    return s.lower() if os.name == "nt" else s


def local_time(ts: str) -> datetime | None:
    """記録の時刻（ISO 8601）を、この PC の時間帯の時刻にする。読めなければ None。
    1970 年より前の時刻は、Windows では astimezone が OSError になるので、読めない時刻として扱う。"""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except (ValueError, AttributeError, TypeError, OSError, OverflowError):
        return None


def not_typed(d: dict) -> bool:
    """user の行が、研究者が打ったものではなく、ほかの会話かアプリが送ったものか。確かめられた形だけを数える：
    - turnOrigin が host_synthetic（ほかの会話が start_session で始めた会話の、最初の発言）
    - turnOrigin が sdk で、Agent SDK から始めた会話（entrypoint が sdk-cli）か、その実行の最初の発言（promptIndex が 0）
    ほかの値（auto_continuation など、確かめられなかったもの）と、印の無い行は、研究者の発言のままにする。"""
    to = d.get("turnOrigin")
    if to == "host_synthetic":
        return True
    if to == "sdk":
        tp = d.get("turnPosition")
        return d.get("entrypoint") == "sdk-cli" or (isinstance(tp, dict) and tp.get("promptIndex") == 0)
    return False
