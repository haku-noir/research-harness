# 別の AI を CLI で起動・再開するとき（Codex CLI / Gemini CLI / Claude Code CLI）

統括セッションから、別の AI（Codex CLI、Gemini CLI、または統括を別 AI に任せた場合の Claude Code CLI）へ**レビュー**や**実装などの作業**を切り出すための手順です。

## 1. 起動方法は 2 通り（AI ごとの既定と、その場の指定）

| 起動方法 | 内容 | 向いている場面 |
|---|---|---|
| **`cli`（自動起動・自動受け取り）** | 統括がバックグラウンドのコマンドとして `harness/scripts/external_ai.py` を起動し、完了通知・セッション ID・最終応答を自動で受け取る。再レビューや追加指示も同じセッション ID で再開できる | コピペや開き直しを省きたいとき、レビューや区切りの明確な実装 |
| **`manual`（手動で開く・従来どおり）** | 統括が作業フォルダ（レビューならハブ外の空フォルダ）と起動の 1 文を示し、研究者が自分で別 AI を開いて送る | 途中経過を画面で見ながら直接対話して進めたいとき |

- **AI ごとの既定を `hub/profile.md` の「使う AI」の表（「起動の既定」列）に設定できます。**
  - 研究者が依頼時に起動方法を明言したとき（例：「今回は手動で開きたい」「今回は CLI で自動で回して」）→ **その場の指定に従う**。
  - 明言が無いとき → **わざわざ毎回聞かず、表にあるその AI の「起動の既定」をそのまま採用する**。
  - 「起動の既定」が空のときだけ、初回に「CLI 自動起動と手動のどちらにするか（今後もそちらを既定にするか）」を聞き、決まった既定を `hub/profile.md` に書く。
  - 研究者が「Codex は今後デフォルトで CLI にして」「Gemini は手動をデフォルトにして」と指示すれば、統括が表を書き換えていつでも変えられる。

確認だけ行うコマンド（読み取り専用）：

```
python -X utf8 <hub>/harness/scripts/external_ai.py --ai codex --role review --check-profile
```

## 2. `cli` モードでの初回起動（統括がバックグラウンドで実行）

統括は指示書（`hub/briefs/<id>.md`）を作ってコミットした後、バックグラウンドのコマンドとして次を実行します（完了すると終了通知と出力が統括へ自動で返ります）。

```
python -X utf8 <hub>/harness/scripts/external_ai.py \
  --ai <codex|gemini|claude> \
  --role <review|work> \
  --hub "<hub>" \
  --cwd "<作業フォルダ（レビューならハブ外の空フォルダ）>" \
  --prompt "<hub>/hub/briefs/<id>.md を読んで、その指示に従って始めてください。" \
  --json
```

- **許可チェック**：`hub/profile.md` の「使う AI」の表に載っていない AI、または該当の「役」（レビュー / 作業）が含まれない AI は、スクリプトが実行前に止める（先に研究者の許可を得る）。
- **初回に初めて作業させる AI のとき**：`--prompt` に「先に `<hub>/harness/other-ai.md` の「初めて作業の会話として使われたとき」を読んで読み替えを作ってください。」を添える。
- **複数行や引用を含む指示文**：Windows 等での引用符崩れを防ぐため、一時ファイルに書いて `--prompt-file <ファイル>` で渡してよい（実行後に消す）。
- **セッション ID の保存**：完了すると JSON の `session_id` にその AI のセッション ID（Codex は `thread_id`、Gemini / Claude は `session_id`）が返る。統括は `hub/workstreams.md` の「セッション」欄（および報告を読む際の記録）にこの ID を残す。完了した作業を後から再レビューする可能性があるなら、`hub/reports/<id>.md` の「会話の ID」欄にも残っていることを確かめる。

## 3. 同じセッションの再開（再レビュー・実装の未決回答・追加指示）

以前と同じセッションを呼び出したいときは、保存しておいた `session_id` を `--resume` に渡します。

```
python -X utf8 <hub>/harness/scripts/external_ai.py \
  --ai <codex|gemini|claude> \
  --role <review|work> \
  --hub "<hub>" \
  --cwd "<前回と同じ作業フォルダ>" \
  --resume "<session_id>" \
  --prompt "指摘を反映しました。最新の差分と <hub>/hub/briefs/<id>.md を確認し、報告 <hub>/hub/reports/<id>.md に追記してください。" \
  --json
```

- **研究者の承認や回答を伝えるとき**：統括の言い換えではなく、**研究者の言葉をそのまま引用して** `--prompt`（または `--prompt-file`）に含める（`CLAUDE.md` の「承認と決定」）。
- **実装の作業を `cli` モードで任せるとき**：非対話実行では途中で止まって研究者に質問できないため、指示書の「決まっていないこと」にあるとおり「判断が要ることが出たら推測で進めず、報告の『未決』に書いて終了する」形で進める。統括は完了通知を受け取ったら「未決」を研究者に確認し、答えを引用して `--resume` で再開させる。

## 4. 各 CLI の呼び出し仕様と版差の吸収

`external_ai.py` が内部で組み立てる既定のコマンドは次のとおりです（CLI の版によってフラグやモデル指定・サンドボックス指定を追加したいときは `--extra-arg` を複数回渡せます）。

| AI (`--ai`) | 初回起動（指示文は標準入力から渡す） | セッション再開 (`--resume`) | セッション ID の取得元 |
|---|---|---|---|
| `codex` | `codex exec -C <cwd> --json [--skip-git-repo-check] --add-dir <hub> -` | `codex exec resume <id> --json [--skip-git-repo-check] --add-dir <hub> -`（`cwd` で実行） | JSONL の `thread.started` → `thread_id` |
| `gemini` | `gemini --output-format stream-json --include-directories <hub>` | `gemini --resume <id> --output-format stream-json --include-directories <hub>` | JSONL の `init` → `session_id` |
| `claude` | `claude -p --output-format json --add-dir <hub>` | `claude --resume <id> -p --output-format json --add-dir <hub>` | JSON の `session_id` |

- 指示文はどの CLI でも標準入力（`stdin`）から渡すため、Windows の `.cmd` ラッパーでも複数行の指示文や日本語の引用が途切れません。また、`codex` でレビュー用の空フォルダなど git 管理外のフォルダを指定したときは `--skip-git-repo-check` を自動で付けます。
- 実行前に `--dry-run` を付けると、許可チェックと実際に組み立てられるコマンドだけを確認できます。
- 完了後、統括は `harness-dispatch` の「6. 報告を受けたら」に従って報告・証跡を確認し、必要なら `record_links.py` を動かして研究者に要点を伝えます。
