# 研究ハーネス（研究ハブのひな形）

一つの研究の論旨、文献、実装、解析、発表を、複数の Claude Code のセッションで分担するためのひな形です。セッションどうしは、文脈をファイルで共有します。

> 導入の最終段階で、ハブの `README.md` は各研究用の案内ページに書き換えます。ひな形の詳しいガイド（研究に合わせて直す・秘密の扱い・ひな形を直すとき）は [harness/guide.md](harness/guide.md) に残ります。

## 何が楽になるか

- **文脈の受け渡し**：実装や解析を別のセッションや別のディレクトリで進めるとき、「何の実験で、論旨のどこを確かめるためか」を毎回説明しなくてよくなります。作業セッションは、ハブの「現在地」と自分宛ての「指示書」を自分で読みます。
- **話が混ざらない**：統括役のセッションが作業を切り出し、報告を受けて記録します。論旨の議論と実装の相談が一つのセッションで混ざりません。
- **試してから決める**：気になる案は「試行」として別に確かめ、結果を見てから本流に入れるかを決められます。
- **相談の準備**：指導教員との相談の記録が、日付つきで残ります。記録するのは、見せたもの、レビュー、決まったこと、実装、実験のデータ、解析と図です。次の相談の前に「前回から何が進み、何を聞くべきか」をすぐまとめられます。
- **文字起こしの修正**：会話の文字起こしを、研究の用語集を参照して直します。用語集は、どの会話からも候補を出し、統括がまとめて育てます。

## 導入

Claude Code に、このリポジトリの URL を貼って、次のように言うだけです。

> https://github.com/haku-noir/research-harness これを導入したいです

Claude が [INSTALL.md](INSTALL.md) に従い、次のことを質問しながら進めます。

- ハブの置き場所
- 新しい研究か、進行中の研究か
- 既存の資料の場所
- 公開範囲

導入は 2 段です。段 1 で骨組み（置き場所、push の守り、プロフィール、現在地、この研究用の `README.md`）を作ります。進行中の研究なら、段 2 で既存の資料を種類ごとに一つずつ取り込みます。進行中の研究では、全体のステップと各ステップの内容を簡単な日本語で確認しながら進められます。導入後は、そのまま同じ会話で統括役を続けるか、ハブのフォルダで新しく開き直すかを選べます。

進行中の研究では、既存の文書、文字起こし、コード、Claude Code の会話の履歴から、現在地・決定・用語集と、導入前の経緯を組み立てます。元の資料は、許可なく動かしたり書き換えたりしません。

## 導入した後の使い方

ハブのフォルダで Claude Code を開くか、導入した会話のまま続けると**統括役**になります。

研究の進め方の全体（論旨の流れ、実装と実験の流れ、試行）は [harness/flow.md](harness/flow.md) にあります。

| 頼み方の例 | 使うスキル |
|---|---|
| 「予備実験の実装を別セッションで進めたい」「解析のセッションを作って」「ゼミ資料を別で作りたい」 | `harness-dispatch` |
| 「これ、本流に入れる前にさくっと確かめたい」 | `harness-dispatch`（試行）→ `harness-merge` |
| （作業セッションで）「ここまでを報告して」 | `harness-report` |
| 「この文字起こしを修正して」（生の文字起こしを貼る） | `base-transcript-fix` |
| 「日付ごとの進捗を見せて」「いつ方針が変わった？」 | `harness-progress-timeline` |
| 「予備実験に関係するものを全部」「この文字起こしを使っている決定は？」 | `harness-record-links`（`records/links.md` と各記録の末尾を作り直す） |
| 「会話の要約を書いて」「この決定はどの会話で決めた？」 | `harness-session-archive`（生の記録はハブの会話が終わるときに自動で写る。要約は Claude が書く） |
| 「新しい論文を書き始めたい」 | 統括（論旨の手引きの「新しい論文を始めるとき」） |
| 「次の相談の準備をしたい」「前回から何が進んだ？」 | `base-meeting-prep` |
| 「見せたものを記録して」「この文字起こしを相談につないで」 | `harness-meeting-record`（文字起こし・準備・確認用の資料のスキルの後にも使う） |
| 「教授に見せる資料を作って」 | `base-review-export`（見本。見せ方は使うたびに聞く） |
| 「既存の資料をハブに取り込みたい」 | `harness-install` |
| 「ひな形に更新はある？」「ひな形の更新を取り込んで」 | 統括（[INSTALL.md](INSTALL.md) の 2） |

## 構成

```
（ひな形の仕組み：更新を取り込む部分）
CLAUDE.md                 全セッション共通の約束
AGENTS.md                 Claude Code 以外の AI の入口（数行。導入と読み替えへの案内）
INSTALL.md                導入の手順（Claude が従う）
.claude/skills/harness-*  仕組みのスキル（研究ごとに変えない）
.claude/skills/base-*     見本のスキル（各研究で置き換える前提）
.github/workflows/        ひな形スクリプト・フックの自動テスト CI（Windows / Linux）
harness/guide.md          研究に合わせて直す方法、秘密の扱い、ひな形を直すとき
harness/base-rules.md     既定の決まり（研究ごとに hub/rules.md で上書きできる）
harness/flow.md           研究の進め方の全体
harness/claude-code-notes.md  Claude Code のアプリ（デスクトップ版・CLI）ごとの操作の補足
harness/multi-pc.md       二つの PC で同じハブを行き来するときの手順と約束
harness/other-ai.md       Claude Code 以外の AI で導入するときに読む、読み替えの材料
harness/roles/            統括の手引きと、作業の種類ごとの手引き（統括と作業の会話が読む）
harness/scripts/          共通補助（hub_common.py）と、統括の起動時プリフライト（hub_preflight.py）
harness/templates/        記録と研究用 README のひな形
harness/tests/            スクリプトとフックの自動テスト（python -X utf8 -B -m unittest discover -s harness/tests）

（導入で作る・書き換える：各自の研究の中身）
README.md                 この研究のハブの案内（導入の仕上げで書き換える）
hub/state.md              現在地 1 ページ。全セッションが最初に読む
hub/profile.md            研究者・指導教員・場所・公開範囲
hub/rules.md              この研究の決まり（既定への追加と上書き）
hub/roles/  hub/templates/  手引きへの追記、記録のひな形の差し替え（必要なときだけ）
.claude/skills/<名前>     研究独自のスキル（頭文字の無い名前。必要なときだけ）
hub/glossary.md           用語、固有名詞、文字起こしの誤認識の表
hub/workstreams.md        作業の一覧
hub/briefs/  hub/reports/ 作業セッションへの指示書と、その報告
hub/decisions.md          いま有効な決定
hub/research.md           研究の全体像（論文をまたいで持ち続ける）
papers/<論文の id>/       論文ごとの論旨（論旨、骨子、本文の仮組など）
chats/                    修正済みの文字起こし、コメント、レビュー
records/meetings/         相談ごとの「見せたもの＋レビュー＋決まったこと」
records/experiments/      実験ごとの目的、実装の版、データの所在、解析と図
records/history/          導入前の経緯など、履歴の記録
records/sessions/         Claude Code の会話の要約（生の記録への参照つき。生の記録は git の外）
records/links.md          記録どうしのリンクの一覧（自動）
literature/index.md       文献の参照の一覧（原文は git に入れない）
slides/                   発表資料
```

コードやデータは、今までどおり別のリポジトリや別のフォルダに置きます。ハブは場所を記録し、作業セッションをそこで動かします。

二つの PC で同じハブを非公開のリモート経由で行き来する手順は [harness/multi-pc.md](harness/multi-pc.md)、研究に合わせたカスタマイズ・秘密の扱い・ひな形を直すときの手順は [harness/guide.md](harness/guide.md) にまとめています。

## 必要なもの

- Claude Code。デスクトップ版なら、作業セッションの起動と報告の受け取りが自動になります。CLI でも、起動の 1 行をコピーすれば同じように動きます。ただし CLI では知らせが届かないので、作業セッションが終わったら、研究者が統括に「終わった」と伝えます。
- git（Windows では、`pre-push` フックと会話の終わりのフックで `sh` / `bash` を使うため、Git for Windows の Git Bash を含む環境）
- Python 3.10 以上（会話の記録、記録どうしのリンク、会話の履歴の取り出し、プリフライトのスクリプト）。`python --version`（無ければ `python3 --version`、Windows では `py -3 --version`）で確かめる。会話の終わりのフックは、3.10 より古い Python を使わない（何もしない）。手で動かしたスクリプトは、3.10 より古い Python ではそう知らせて止まる。

## 他の AI を使う人へ

使っている AI に、このリポジトリを導入したいと頼んでください。その AI は [AGENTS.md](AGENTS.md) から [harness/other-ai.md](harness/other-ai.md) をたどり、導入のときに、自分の機能に合わせた読み替えを研究の側に作ります。ひな形のファイルは書き換えません。読み替えの場所は `hub/profile.md` の「使う AI」の表に残ります。統括は Claude Code のまま、実装やレビューだけをほかの AI に任せることもできます（`harness/other-ai.md` の「初めて作業の会話として使われたとき」）。

## ライセンス

[MIT](LICENSE)。
