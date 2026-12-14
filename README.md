# bot_for_fmj v2

Python 3.14、discord.py、Microsoft Agent Framework Core 1.27.0 と OpenAI を使う Discord Bot。Botへの直接メンションと返信に応答する。短期履歴はチャンネル・スレッド単位、長期記憶は本人とチャンネルの組み合わせ、または明示的に共有したサーバー内の情報に限定する。

## 起動前に確認すること

1. 旧版を運用中なら**先に下記のデータ退避を行う**。旧コンテナを削除するとJSONが消える場合がある。
2. Docker Compose v2とBuildKitを使用。初回だけ `cp .env.example .env` を実行し、DISCORD_BOT_TOKEN、OPENAI_API_KEY、GUILD_ID（複数ならカンマ区切り）を設定。Discord Developer Portalで利用する特権Intentsを有効化し、Botにチャンネル閲覧、履歴閲覧、投稿、スレッド投稿とアプリコマンドの権限を付与する。
3. bot/setting.yaml のモデル・予算・価格表を設定する。Xを使わない場合は mcp.enabled を false にする。実行時のキーやパスワードをGitに入れない。
4. `docker compose up -d --build` で起動し、`docker compose logs --tail=50 bot` で確認。共通設定はイメージ内に含まれるため変更後は再ビルドする。データは名前付きVolume bot-dataの /app/data に置く。1つのDBに対してBotは1プロセスに限定する。

### 予算とモデルの指定

**初期状態で有料API呼び出しは無効。** 下記は書式説明用の架空の値。setting.yaml の usage、prices を置換し、実際に使用する全モデル・用途の能力と価格を確認する。モデル名は既存のagent.modelと一致させる。用途別の models は [既定値](bot/modules/defaults.yaml) を参照。生成系は未指定ならchat、chatはagent.modelを継承する。

```yaml
price_version: example-only
usage:
  global_limit_usd: 30
  guild_limit_usd: 10
  notification_channel_id: null
prices:
  gpt-4.1:
    purposes: [chat, vision, summarization, memory_extraction, relevance, web_search]
    input: 2000000
    output: 8000000
    max_input: 1047576
    search: 10000
    temperature: true
  text-embedding-3-small:
    purposes: [embedding]
    input: 20000
    output: 0
    max_input: 8192
```

- input/output は100万トークン当たりのマイクロ米ドル、search はWeb検索1回のマイクロ米ドル。1ドルは100万マイクロ米ドル。temperature非対応モデルでは false にする。max_inputは予約用の最大入力トークン数で、画像・検索を含め過小設定しない。
- 毎月1日JSTに新規集計。全体とGuildの両方で最大費用を予約できる場合だけ実行し、応答のusageで精算する。再起動・タイムアウト等で結果不明の場合は当月の予約額を保持する。設定上限が予約額を下回ると実際の短文が安価でも停止する。/usage で内訳を確認できる。これはOpenAIの概算で、税・割引・X等の外部料金は別途確認する。
- 入力・画像・関連する会話は処理のため外部モデルへ送信される。検索やURL取得も外部通信を行う。運用前にメンバーに利用範囲を説明する。

## 操作

- メンション、Botへの返信、/search で開始。/config_set continuation.enabled true で本人のみ120秒未満、最大5回の会話継続を有効化。「会話終了」で打ち切る。
- 「覚えて 猫が好き」で本人の記憶を追加。/profile でIDを確認し「訂正 ID 新しい内容」で訂正。/memory_forget で削除を確認する。通常の会話は周辺履歴を一時参照し、Botとの対話を保存。20行または最終応答から10分経過で要約と記憶抽出を予約する。業務上の秘密を入力しない。
- 本文は90日、画像実体は30日を標準とし、要約未完了なら原文の削除を延期。長期記憶・要約は残る。/history_reset は現在のチャンネルの履歴用。Discordの元投稿やバックアップの削除は別途必要。
- 管理者と指定ロールは /chara、/config_set_model などを利用できる。/budget、/admin_role、/guild_purge は管理者のみ。詳細は [権限表](docs/v2/discord_commands.md)。

## SSH経由の閲覧専用モニター

既定は無効。利用時は monitor.enabled を true にし、別々の十分長いパスワードから以下を2回実行してArgon2idハッシュを作成する。ハッシュだけを .env の MONITOR_OWNER_HASH と MONITOR_OPERATOR_HASH にシングルクォートで囲んで設定し再ビルドする。

```sh
docker compose run --rm --no-deps bot python -c 'from getpass import getpass; from argon2 import PasswordHasher; print(PasswordHasher().hash(getpass()))'
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8080:127.0.0.1:8080 user@hostname
```

手元のブラウザで http://127.0.0.1:8080/ を開く。ownerは非公開チャンネルを含む全Guildの保存済み対話を閲覧可能。operatorは概要・設定・エラーのみ。ホスト管理者からDBを隠す機能はない。ポート変更時は .env の MONITOR_PORT とYAML・転送指定を合わせる。LANへの公開設定を追加しない。[モニター仕様](docs/v2/monitor_design.md)

## 旧JSONからの移行と保全

旧Composeプロジェクトのディレクトリで、他の操作より先に実行する。退避先は新しいディレクトリにする。

```sh
docker compose stop bot
export LEGACY_DIR="$(mktemp -d)"
docker cp "$(docker compose ps -aq bot)":/app/data/. "$LEGACY_DIR/"
```

退避内容を確認し別ストレージにも保管。新しい構成で次を実行する。

```sh
docker compose -f docker-compose.yaml -f compose.import.yaml up -d --build
docker compose logs --tail=50 bot
```

同じ入力は再取込しない。変更された既取込ファイルや衝突は停止する。旧履歴は発言者や場所を確定できないためlegacyに隔離。確認後は通常のComposeで再作成し /legacy を外す。以後は停止中に bot-data の内容をDBと画像一緒にバックアップする。**運用環境で down -v を実行するとVolumeが消える。** [切替・復元計画](docs/v2/migration_plan.md)

## X MCP 連携

`bot/setting.yaml` の `mcp.enabled` を `true` にすると、Microsoft Agent Framework の MCP tool 経由で X API MCP server を Agent tool として利用します。OAuth user context が必要な場合は X 公式の `xurl` bridge を使います。

`mcp.search_result_limit` は X MCP の検索 tool に渡す推奨取得件数です。X MCP は検索件数の最小値が 10 のため、10 未満に設定しても Agent への指示では 10 件以上を要求し、必要な件数だけ要約・表示します。現在の既定値は `30` です。

```yaml
mcp:
  enabled: true
  servers:
    - name: "xapi"
      transport: "stdio"
      command: "npx"
      args: ["-y", "@xdevplatform/xurl", "mcp", "https://api.x.com/mcp"]
      env:
        CLIENT_ID: "X_CLIENT_ID"
        CLIENT_SECRET: "X_CLIENT_SECRET"
        REDIRECT_URI: "X_REDIRECT_URI"
      approval_mode: "never_require"
      request_timeout: 300
```

初回 OAuth ログインにはブラウザが必要です。サーバーや Docker など headless 環境では、事前に `xurl auth oauth2 --headless` で認証してください。Docker 実行時は `xurl-cache` volume を `/root/.xurl` に mount し、認証済み token cache を永続化します。

X Developer Portal では、使用する redirect URI を OAuth 2.0 設定に登録してください。既定値は X 公式 docs と同じ `http://localhost:8080/callback` です。

OAuth bridge は `npx` を使うため、Docker build 時に Node.js/npm が必要です。このルートを使う場合だけ `.env` で `INSTALL_NODE=true` にしてください。

Client ID / Secret がなく App-only Bearer token だけを使う場合は、OAuth bridge ではなく hosted HTTP MCP server へ直接接続します。この方式は読み取り中心で、ユーザー本人としての操作や書き込み系 tool は使えません。

```yaml
mcp:
  enabled: true
  servers:
    - name: "xapi"
      transport: "http"
      url: "https://api.x.com/mcp"
      headers:
        Authorization: "X_BEARER_TOKEN"
      approval_mode: "never_require"
      request_timeout: 300
```

初版の検索対象は xapi の検索ツールです。MCP の接続権限や料金は X 側でも確認してください。

## ローカル開発・試験

Python 3.14環境で次をリポジトリ直下から実行する。

```sh
python -m pip install -r bot/requirements.txt
python -m pytest -q -m "not smoke and not requires_api_key"
(cd bot && python -m tools.chat_cli --guild-id 1 --fake-agent --text hello)
bash tests/integration/recreate.sh
```

CLIは bot/cli-data を使用し、CLI_DATA_DIRで変更可能。--fake-agent は外部通信なし。Docker試験は一時プロジェクトで実行し、その試験のVolumeだけを後始末する。組織のCAが必要な場合は BUILD_CA_FILE に信頼済みCAバンドルを指定する。Dockerfileは任意のBuildKit secret pip_ca に対応する。

[要件と設計](docs/v2/requirements.md) ・ [受入試験](docs/v2/test_plan.md)
