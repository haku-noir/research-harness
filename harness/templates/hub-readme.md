# 研究ハブ：{{研究の題（仮）}}

{{研究の問い・目的を 1〜3 行で。未決なら「未決」}}

> **非公開のハブです。** このフォルダには論旨・文字起こし・未発表の考えが入るため、公開しません（詳細は [harness/guide.md](harness/guide.md) の「秘密の扱い」）。

## まず見る場所（いまの状態）

| 見たいもの | 場所 |
|---|---|
| 現在地（毎回最初に読む 1 ページ） | [hub/state.md](hub/state.md) |
| 研究の全体像（論文をまたぐ問い・知見） | [hub/research.md](hub/research.md) |
| プロフィール・コードやデータの場所・秘密 | [hub/profile.md](hub/profile.md) |
| この研究の決まり（書き方・運用ルール） | [hub/rules.md](hub/rules.md) |
| 用語集・文字起こしの誤認識の表 | [hub/glossary.md](hub/glossary.md) |
| いま有効な決定 | [hub/decisions.md](hub/decisions.md) |
| 進行中の作業の一覧 | [hub/workstreams.md](hub/workstreams.md) |
| 論文ごとの論旨 | `papers/{{論文の id}}/` |
| 文字起こし・レビュー | [chats/README.md](chats/README.md) |
| 相談・実験・会話・経緯の記録 | `records/`（横断一覧：[records/links.md](records/links.md)） |
| 文献の参照一覧（原文は git の外） | [literature/index.md](literature/index.md) |

## 普段の使い方（スキル名を覚えなくて大丈夫です）

ハブのフォルダで AI を開くか、導入した会話のまま続けると **統括役** になります。普段は統括に普通の日本語で話しかければ、目的に合うスキルが自動で選ばれます。

| やりたいこと | 統括への頼み方の例 | 裏で働くスキル・仕組み |
|---|---|---|
| いまの状況を思い出す | 「現在地を説明して」「何ができる？」 | 統括（`hub/state.md` から案内） |
| 実装・解析・論旨・文献・発表・レビューを別に進める | 「予備実験の実装を別セッションで進めたい」「別の目でレビューしてほしい」 | `harness-dispatch`（指示書を書いて別会話へ切り出し） |
| 案を本流に入れる前にさくっと試す | 「この案をまず試行で確かめたい」→「本流に入れるか決めたい」 | `harness-dispatch`（試行）→ `harness-merge` |
| 指導教員との相談を準備する・資料を出す | 「次の相談の準備をしたい」「教授に見せる資料を作って」 | `base-meeting-prep` / `base-review-export` → `harness-meeting-record` |
| 相談の文字起こしを直し、相談記録につなぐ | 「この文字起こしを修正して」 | `base-transcript-fix` → `harness-meeting-record`（用語集も更新） |
| 経緯や記録のつながりを振り返る | 「日付ごとの進捗を見せて」「なぜこう決めたんだっけ？」 | `harness-progress-timeline` / `harness-record-links` / `harness-session-archive`（経緯の記録は統括が `harness-history-log` で区切りごとに積み上げる） |
| ひな形の更新を確認・反映する | 「ひな形に更新はある？」「ひな形の更新を取り込んで」 | [INSTALL.md](INSTALL.md) の 2 |

※作業セッション側で区切りがついたら「ここまでをハブに報告して」と言えば、`harness-report` が報告と会話要約を残します。

## ハーネスの仕組み・カスタマイズ

- 研究の進め方の全体：[harness/flow.md](harness/flow.md)
- フォルダ構成・研究に合わせて直す方法・秘密の扱い・ひな形を直すとき：[harness/guide.md](harness/guide.md)
- ひな形の更新の取り込み：[INSTALL.md](INSTALL.md) の 2
- 二つの PC で行き来するとき：[harness/multi-pc.md](harness/multi-pc.md)
