<div align="center">

# claude-code-guards

[English](README.md) · 日本語

**実際に起きたインシデントから作った、Claude Code 用のガードレール**

`CLAUDE.md` にルールを書いても再発したミスを防ぐ、hook 2本と CLI ツール2本。<br>
シークレットの表示、不要なファイルのコミット、終わらない待機ループ、メモリの枯渇を防ぐ。

[![test](https://github.com/Omupp/claude-code-guards/actions/workflows/test.yml/badge.svg)](https://github.com/Omupp/claude-code-guards/actions/workflows/test.yml) [![Claude Code](https://img.shields.io/badge/Claude%20Code-hooks-D97757?logo=anthropic&logoColor=white)](https://code.claude.com/docs/en/hooks) [![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/) [![Dependencies](https://img.shields.io/badge/dependencies-none-2EA44F)](#インストール) [![License](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

[インストール](#インストール) · [設定](#設定) · [各ルールの背景](#各ルールの背景) · [テスト](#テスト)

</div>

> [!NOTE]
> 意図しないミスを防ぐためのガードレールであり、サンドボックスではない。hook はフェイルオープンで動作し、入力を解釈できない場合やチェック自体が失敗した場合は、ツール呼び出しをそのまま通す。

```text
# Claude の実行
until curl -sf http://localhost:8080/health; do sleep 2; done

# hook が拒否
This wait loop has no upper bound and can spin forever. Always cap it,
e.g. timeout 300 bash -c 'until ...; do sleep 2; done' (a counter works too).

# Claude の再実行
timeout 300 bash -c 'until curl -sf http://localhost:8080/health; do sleep 2; done'
```

拒否メッセージに修正方法を含めているため、Claude は同じターンの中で安全な形に書き直して再実行する。

## 目次

- [概要](#概要)
- [構成](#構成)
- [各ルールの背景](#各ルールの背景)
- [インストール](#インストール)
- [設定](#設定)
- [CLI ツール](#cli-ツール)
- [仕組み](#仕組み)
- [テスト](#テスト)
- [ディレクトリ構成](#ディレクトリ構成)
- [ライセンス](#ライセンス)

## 概要

Claude Code が毎日運用している自宅サーバーで使っているスクリプトを、汎用化して切り出したもの。どのルールも、最初は `CLAUDE.md` の1文（「待機ループには必ずタイムアウトを付ける」など）だった。それでも同じミスが再発したため、ツール呼び出しの前に実行されるチェックに置き換えた。

- 各ルールの対象は狭い。問題を起こした形だけを拒否し、安全な書き方は通す。
- 拒否メッセージには代替手段を含める。エージェントはユーザーに確認せずに自分で修正できる。
- 標準ライブラリのみで動作し、ネットワークにアクセスしない。1回の実行は約70ms（大半は Python の起動時間）。

## 構成

|スクリプト|種類|機能|
|--|--|--|
| [`claude-bash-guard`](hooks/claude-bash-guard) | hook（`PreToolUse`: Bash・Read・Grep） | シークレットを含むファイルの表示、不審な未追跡ファイルがある状態での `git add -A`、上限のない待機ループ、自分自身にマッチする `pkill -f`、ループ内での1件ごとの `sudo` を拒否する |
| [`claude-agent-limit`](hooks/claude-agent-limit) | hook（`PreToolUse`: Agent、`SubagentStop`） | 1つのセッションで同時に実行するサブエージェントの数を、モデルのクラスごとに制限する |
| [`claude-session-reaper`](tools/claude-session-reaper) | CLI・systemd タイマー | `claude remote-control` が残すアイドル状態のセッションを停止する |
| [`secret-shapes`](tools/secret-shapes) | CLI | シークレットらしい値を形式から検出し、値を出力せずに位置だけを報告する |

## 各ルールの背景

### claude-bash-guard

|ルール|発生した問題|拒否する操作|許可する操作|
|--|--|--|--|
| `secrets` | 認証情報のファイルを、その場でマスクしようとして3回トランスクリプトに出力した | 保護対象のファイルを指定するコマンドのうち、右の列に無いもの（`cat`、`head`、`grep -n`、`sed -n`、`awk`、`diff`、`git diff` など）。そのディレクトリへの再帰 `grep`、Read ツール、content モードの Grep ツールも拒否する | `wc -l`、`grep -c` / `-l` / `-q`、`stat`、`test`、`cp`、`mv`、`rm`、`source`、`--env-file`、`>>`、`sed -i`、`PW=$(...)` で読み取って別のコマンドに渡す操作 |
| `git-add` | `git add -A` で個人データを含む一時ファイルがステージされ、そのコミットが push された | 隠しファイル、データやシークレットらしい名前（`.env`、`*.sqlite`、`*.log`、`*.pem` など）、2MB を超えるファイルが未追跡の状態での `git add -A` / `--all` / `.` | 新規ファイルが通常のソースファイルだけの場合の同じコマンド、ファイル名を指定した `git add` |
| `loop` | 上限のない `until sudo test -f ...; do sleep 2; done` が4日間動作し続け、journal を埋めた | `sleep` を含み上限のない `until` / `while` ループ | `timeout` 付きのループ、カウンター・`$SECONDS`・`seq` で上限を設けたループ、`while read` |
| `pkill` | `pkill -f app.py` が自分自身の `bash -c` のコマンドラインにマッチし、実行元のシェルを終了させた | パターンがコマンド文自体にマッチする `pkill -f`、および条件式や `$(...)` の中で使用する `pgrep -f` | `pkill -f '[a]pp.py'`、`pkill -x`、一覧表示だけの `pgrep -af` |
| `sudo-loop` | ループ内でファイル1件ごとに `sudo` を呼び出し、約6,700回の実行で journal と認証ログが肥大化した | 要素数が不明なリストに対するループ内の `sudo test` / `cmp` / `mv` / `rm` など、`find -exec sudo ... \;`、`xargs -n1 sudo` | `sudo bash -c 'for ...'`、`sudo find ... -exec ... {} +`、`find ... -print0 \| xargs -0 sudo`、固定リストに対するループ |

### その他の3本

|スクリプト|発生した問題|
|--|--|
| `claude-agent-limit` | 負荷の高いサブエージェントを多数並列で起動した結果、同時にレート制限に達し、すべてが作業の途中で停止した |
| `claude-session-reaper` | `claude remote-control` が、終了した会話ごとに250〜400MB のプロセスを残し続けた。スワップを使い切り、セッション数の上限に達すると新しい会話を開始できなくなった |
| `secret-shapes` | `.env` の値だけを照合する漏えいチェックが、JSON の設定ファイルに含まれる秘密鍵とパスワードハッシュを検出できず、そのファイルがレビューのために外部の LLM API へ送信された |

## インストール

要件: Python 3.9 以降（標準ライブラリのみ）。`claude-session-reaper` は Linux（`/proc`）が必要。

```bash
git clone https://github.com/Omupp/claude-code-guards.git
cd claude-code-guards
./install.sh                 # 4本のスクリプトを ~/.local/bin にコピーする
```

`./install.sh /some/dir` でインストール先を変更できる。その場合は、`settings.json` と systemd ユニットのパスも合わせて変更する。CLI ツール2本をコマンド名だけで実行するには、インストール先が `PATH` に含まれている必要がある。各スクリプトは単一ファイルのため、必要なものだけをコピーしてもよい。

## 設定

### hook の登録

[`examples/settings.json`](examples/settings.json) の内容を、`~/.claude/settings.json`（全プロジェクト）または `.claude/settings.json`（プロジェクト単位）にマージする。

```json
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Bash|Read|Grep", "hooks": [{ "type": "command", "command": "$HOME/.local/bin/claude-bash-guard", "timeout": 8 }] },
      { "matcher": "Agent",          "hooks": [{ "type": "command", "command": "$HOME/.local/bin/claude-agent-limit", "timeout": 10 }] }
    ],
    "SubagentStop": [
      { "hooks": [{ "type": "command", "command": "$HOME/.local/bin/claude-agent-limit", "timeout": 10 }] }
    ]
  }
}
```

### 保護するファイル（`secrets` ルール）

`secrets` ルールは、保護対象のファイルを `~/.config/claude-code-guards/protected-paths` に1行1件で記述するまで無効になっている。

```bash
mkdir -p ~/.config/claude-code-guards
cp examples/protected-paths ~/.config/claude-code-guards/protected-paths
```

|記述|意味|
|--|--|
| `/srv/app/CREDENTIALS.md` | `CREDENTIALS.md` という名前のファイルと、その名前で始まるファイル（`CREDENTIALS.md.bak-1`）を、すべてのディレクトリで保護する。フルパスで指定しているため、`/srv/app` への再帰 `grep` も拒否する |
| `.env` | パスを含まない名前も同様に動作する（`.env`、`.env.local` など）。再帰 `grep` のチェックは行わない |
| `!.env.example` | 例外。保護対象の名前で始まるが、表示してよいファイル |

照合はファイル名で行うため、`cd` でそのディレクトリに移動した後のコマンドも対象になる。名前は他と重複しにくいものを指定する（`credentials` を指定すると `credentials.py` も保護対象になる）。ワイルドカードと行末コメントは使用できない。

保護対象のファイルを指定するコマンドは、上の表の「許可する操作」に該当しない限り拒否される。

### オプション

|設定|対象|説明|
|--|--|--|
| `CLAUDE_GUARD_CONFIG=/path` | `claude-bash-guard` | 保護対象のリストを別のパスから読み込む |
| `CLAUDE_GUARD_DISABLE=loop,pkill` | `claude-bash-guard` | ルールを無効にする。指定できる名前: `secrets`、`git-add`、`loop`、`pkill`、`sudo-loop` |
| `CLAUDE_AGENT_LIMITS=opus=4,sonnet=6` | `claude-agent-limit` | モデルのクラス（`opus`、`sonnet`、`haiku`）ごとの上限。記載の値がデフォルトで、指定のないクラスは無制限。解釈できない値を指定した場合はデフォルトに戻る |
| `touch ~/.cache/claude-agent-limit/OFF` | `claude-agent-limit` | このファイルを削除するまで制限を無効にする |

環境変数は hook のコマンドの前に記述する（例: `"command": "CLAUDE_AGENT_LIMITS=opus=2,sonnet=4 $HOME/.local/bin/claude-agent-limit"`）。

`claude-agent-limit` は、サブエージェントのモデルのクラスを次の順で決定する。Agent 呼び出しの `model` パラメーター、エージェント定義（`.claude/agents/<type>.md`）の `model:` 行、どちらも無ければ `opus`。`inherit` と未知のモデル名は `opus` として扱う。

## CLI ツール

### claude-session-reaper

```bash
claude-session-reaper --dry-run      # 停止対象を表示するだけ
claude-session-reaper --hours 6      # 6時間以上アイドルのセッションを停止する（デフォルトは12時間）
claude-session-reaper --max-ticks 50 # 10秒間のサンプリングで許容する CPU tick 数（デフォルトは30）
```

次の条件をすべて満たすセッションだけを停止する。`claude remote-control` の子プロセスである、ステータスが `idle` である、アイドル時間が `--hours` を超えている、プロセスの起動時刻がセッションの記録と一致する（PID の再利用ではない）、reaper 自身の祖先プロセスではない、10秒間のサンプリングで CPU をほぼ使用していない。送信するシグナルは `SIGTERM` のみで、`SIGKILL` は送信しない。会話の内容はサーバーとローカルのトランスクリプトに残る。

systemd のユーザータイマーで3時間ごとに実行する場合:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/claude-session-reaper.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now claude-session-reaper.timer
```

ユニットは `~/.local/bin/claude-session-reaper` を実行する。ユーザータイマーはログイン中にのみ動作するため、サーバーで常時動作させる場合は `loginctl enable-linger "$USER"` を実行する。

> [!NOTE]
> reaper は Claude Code の内部ファイル `~/.claude/sessions/<PID>.json` を参照する。Claude Code 2.1.332 を対象に実装しているため、メジャーアップデートの後は一度 `--dry-run` で動作を確認することを推奨する。

### secret-shapes

```console
$ secret-shapes config.json deploy.yml
config.json:4: privateKey has a value of length 120
deploy.yml:3: api_token has a value of length 40
```

|終了ステータス|意味|
|--|--|
| `0` | 検出なし |
| `1` | 検出あり（標準出力に1件1行）。読み取れないファイルも検出として扱う |
| `2` | ツール自体が内部エラーで失敗した（この場合も標準出力に1行出力する） |

PEM・PGP 形式の秘密鍵、bcrypt ハッシュ、およびキー名の後に長い値が続く箇所（JSON・YAML・代入形式）を報告する。参照（`${VAR}`、`os.environ[...]`、`UPPER_CASE_CONSTANT`）、プレースホルダー、パス、URL は対象外。

git の `pre-commit` hook として使用する例（`.git/hooks/pre-commit` として保存し、実行権限を付与する）。検出があると `xargs` が終了ステータス123を返し、コミットは中止される。

```bash
#!/bin/sh
git diff --cached --name-only -z --diff-filter=ACM | xargs -0 -r secret-shapes
```

## 仕組み

- **hook のプロトコル**: Claude Code はツール呼び出しを JSON として標準入力に渡す。拒否する場合、hook は `permissionDecision: "deny"` と理由を出力する。許可する場合は何も出力しない。理由は Claude に表示されるため、すべての理由に安全な代替手段を含めている。
- **シェルの解析**: `claude-bash-guard` はコマンドを単純コマンドに分割し、`$(...)`、バッククォート、`( ... )`、`bash -c '...'`、`eval`、シェルに渡すヒアドキュメントの内側も解析する。`sudo bash -c "cat secret"` は `cat secret` として判定される。`$(...)` の出力を変数や別のコマンドの引数に渡す場合は `secrets` ルールで許可し、`echo` に渡す場合は拒否する。コミットメッセージやファイルに書き出すヒアドキュメントなど、データとして渡される文字列はコマンドとして扱わない。
- **スロットの管理**: `claude-agent-limit` は、実行中のサブエージェント1つにつき空ファイルを1つ `~/.cache/claude-agent-limit/<session>/` に作成し、ファイルロックで排他制御する。スロットは `SubagentStop` で解放する。イベントを取りこぼしてもセッションがブロックされないよう、3時間を超えたスロットは破棄する。
- **フェイルオープン**: 解釈できない入力、予期しない例外、応答の遅い `git status` の場合は、呼び出しを通す。ガード自体の不具合で作業が止まると、ガードが外されてしまい、結果として何も保護できなくなる。

## テスト

```bash
for t in tests/test_*.py; do python3 "$t"; done
```

テストに依存パッケージは不要。`test_bash_guard.py` は244件のケースを hook に通し、それぞれ「拒否されるべき」「通るべき」を検証する。`test_session_reaper.py` は擬似的な `claude remote-control` のプロセスツリーを起動し、すべての停止条件を検証する。CI では Python 3.9 と 3.13 で実行する。

## ディレクトリ構成

```
hooks/
  claude-bash-guard         Bash・Read・Grep 用の PreToolUse hook
  claude-agent-limit        PreToolUse（Agent）と SubagentStop の hook
tools/
  claude-session-reaper     アイドル状態の remote-control セッションを停止する
  secret-shapes             シークレットらしい値を、値を出力せずに報告する
examples/
  settings.json             settings.json にマージする hook の登録例
  protected-paths           secrets ルール用のリストのサンプル
systemd/                    claude-session-reaper 用のユーザーサービスとタイマー
tests/                      スクリプトごとのテスト
install.sh                  スクリプトを ~/.local/bin にコピーする
```

## ライセンス

[MIT](LICENSE)
