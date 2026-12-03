# 二つの PC で同じハブを使うとき

二つの PC で、同じ研究ハブを git（非公開のリモート）で行き来するときの手順と約束です。1 台の PC だけで使う場合は読む必要はありません。

## 1. 別の PC でハブを複製し直したとき

git の設定と git の外のファイルは複製に写らないため、新しい PC で複製した直後に次を行います。

1. **ひな形のリモートと push の守りを入れる**（`INSTALL.md` の 1-3）：
   - `git remote` に `template` が無ければ、`git remote add template <ひな形の URL>` で足す。
   - 次を実行する。
     ```
     git remote set-url --push template no-push-to-template
     git config core.hooksPath harness/hooks
     ```
2. **push の許可を足し直す**：送り先が非公開であることを研究者が確かめたうえで、研究者自身が `git config --add hub.pushAllowed origin` を実行する（AI はコマンドを示すだけ）。
3. **`.claude/settings.local.json` を作り直す**：git に入らないため、`hub/rules.md` の「研究独自のスキル・手引き・ひな形」の記載から作り直す（`harness/guide.md` の「`base-` のスキルを研究独自のスキルに置き換える」の 6）。
4. **この PC のパスを足す**（下の 2）。
5. **コードのリポジトリの `CLAUDE.local.md` を置き直す**：git に入らないため、この PC のリポジトリごとに、この PC のハブのパスで置き直す（`harness-install` の 6）。

## 2. PC ごとに違うパスの書き方と、自分の PC の判定

`hub/profile.md` の「場所」、`hub/workstreams.md` の「場所」の欄、`hub/session-sources.txt` は git で両方の PC に渡るため、前の PC のパスは消さずに両方の PC の分を並べます。

- **PC の名前**：研究者が PC ごとに一度だけ短い名前を付ける（例：`研究室`、`自宅`）。どのファイルでも同じ名前を使う。
- **自分の PC の判定**：会話は、開かれたハブのパス（ハブのフォルダで開いた会話はそのフォルダ、作業の会話は起動の文にあるハブのパス）が、`hub/profile.md` の「場所」の「ハブ」の行のどの PC のパスと合うかで知る。二つの PC のハブのパスが同じなら、どの PC かを研究者に聞く。
- **ファイルごとの書き方**：
  - `hub/profile.md` の「場所」・`hub/workstreams.md` の「場所」：`<PC の名前>：<パス>` の形で並べる。
  - `hub/session-sources.txt`：PC ごとに `# <PC の名前>` の行の下に並べる。もう一方の PC の行は、この PC ではどの会話にも当たらない（手で動かすと知らされるが、消さない）。
  - 指示書（`hub/briefs/<id>.md`）：書いた PC のパスが入っている。別の PC で作業の会話を起動するときは、統括がこの PC の「ハブ」と「作業の場所」のパスを足してから起動する。

## 3. 変更の送受信とマージ

- **送る（研究者の指示があるときだけ）**：初めては `git push -u origin main`、次からは `git push`。`archive/<名前>/…` のブランチ、ハブのワークツリーのブランチ、見せた版のタグ（`<論文の id>/review-v<版>` など）も送るときは `git push origin --all` と `git push origin --tags`。
- **取り込む（マージも研究者の指示で）**：`git fetch origin` と `git merge --no-commit origin/main` の後、コミットの前に二つのスクリプトを動かす。
  ```
  python -X utf8 .claude/skills/harness-session-archive/scripts/session_archive.py
  python -X utf8 .claude/skills/harness-record-links/scripts/record_links.py
  ```
- **自動で作る一覧と囲みのマージ**：
  - `records/sessions/README.md`、`records/links.md`、`chats/README.md` は、`.gitattributes` の `merge=union` で両方の行を残してマージされ、次のスクリプト実行で作り直される。
  - スクリプトが書く囲みの中に git の衝突の印（`<<<<<<<` 〜 `>>>>>>>`）が組としてそろって入っていれば、スクリプトが自動で作り直す。衝突が囲みの外まで続いているときや、会話の要約の冒頭の囲みが二重になったときは「崩れている」と出るので、先に手で直す。
  - 会話一覧の「要約が要る」の印は、会話の記録がある PC が付けたものを残す（記録の無い PC で動かしても消えない）。
- コミットの説明は `CLAUDE.md` の形で書く。

## 4. 取り込んだ履歴（`archive/`）と改行コード

- **取り込んだ履歴のブランチ**：別の PC で複製したハブでは、`archive/<名前>/…` は `origin/archive/<名前>/…` としてだけ見える。履歴は `git log origin/archive/<名前>/<ブランチ>` で見る（手元に持つなら `git branch archive/<名前>/<ブランチ> origin/archive/<名前>/<ブランチ>`）。タグは複製に入っている。
- **改行コード**：`.gitattributes` で `.md`・`.py`・`.txt`・`.json` と `.gitignore`・`.gitattributes` を LF にそろえる。新しく複製した作業コピーではどの OS でも LF になる。前からあるハブでひな形の更新の後に `.gitignore` か `.gitattributes` が変更（`M`）として出たときだけ、`git add --renormalize .gitignore .gitattributes` で LF にそろえて別コミットにし、`record_links.py --check` を動かし直す（`INSTALL.md` の 2-5）。
