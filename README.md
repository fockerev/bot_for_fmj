# bot_for_fmj v2

Python 3.14、discord.py、Microsoft Agent Framework Core 1.27.0 と OpenAI を使う Discord Bot。Botへの直接メンションと返信に応答する。短期履歴はチャンネル・スレッド単位、長期記憶は本人とチャンネルの組み合わせ、または明示的に共有したサーバー内の情報に限定する。

## 起動前に確認すること

1. 旧版を運用中なら**先に下記のデータ退避を行う**。旧コンテナを削除するとJSONが消える場合がある。
2. Docker Compose v2とBuildKitを使用。初回だけ `cp .env.example .env` を実行し、DISCORD_BOT_TOKEN、OPENAI_API_KEY、GUILD_ID（複数ならカンマ区切り）を設定。Discord Developer Portalで利用する特権Intentsを有効化し、Botにチャンネル閲覧、履歴閲覧、投稿、スレッド投稿とアプリコマンドの権限を付与する。
3. [設定一覧](docs/v2/configuration.md)を確認する。配布時は gpt-6.2-sol を使用し、X検索と管理画面は無効。実行時のキーやパスワードをGitに入れない。
4. `docker compose up -d --build` で起動し、`docker compose logs --tail=50 bot` で確認。共通設定はイメージ内に含まれるため変更後は再ビルドする。データは名前付きVolume bot-dataの /app/data に置く。1つのDBに対してBotは1プロセスに限定する。

### トークン利用量とモデル

**APIキー設定後は料金表なしで有料APIを呼び出します。Bot側の予算上限・通知はありません。** 旧設定の usage や単価は無視します。

- サーバー別にAPI応答の入力・出力トークンを記録し、毎月1日JSTに集計を切り替えます。Discordの /usage で用途別内訳、管理画面で月間合計を確認できます。使用量が返らない通信は集計対象外です。
- モニターの「サーバー設定を編集」で用途別モデルと画像生成モデルを選択できます。BotのAPIキーで取得したOpenAIの一覧と設定ファイルの候補を照合します。取得できない場合は設定ファイルの候補を表示します。詳しくは[モデル設定](docs/v2/configuration.md)を参照してください。
- 用途別の models は [既定値](bot/modules/defaults.yaml) を参照。画像生成は専用の agent.image_model を使用します。その他の生成系は未指定ならchat、chatはagent.modelを継承します。必要な場合だけ model_options にモデル名をキーとして max_input と temperature（送信の有無）を指定します。旧 prices の同名項目も引き継ぎます。任意の purposes 配列で用途を制限できます。例として `model_options: {custom: {purposes: [chat]}}` を指定すると、サーバーで選択した custom は画像解析などに継承されません。
- 入力・画像・関連する会話は処理のため外部モデルへ送信される。検索やURL取得も外部通信を行う。運用前にメンバーに利用範囲を説明する。

## 操作

### Discordの設定パネル

サーバー管理者かBot管理ロールのメンバーが `/panel` を実行すると、本人だけに設定画面を表示します。5分間操作しなかった場合は、もう一度開いてください。ローカルモニターを起動していなくても使えます。

| メニュー | 操作 |
|---|---|
| 会話・検索・人格 | 会話継続とWeb検索はボタンで切り替えます。継続時間、ターン上限、固定人格は入力フォームで編集します。 |
| モデル | 会話・画像解析・Web検索・記憶抽出・要約・関連性判定・埋め込みの用途を選び、モデルを選択します。候補は設定ファイルに基づきます。APIキーごとの提供状況はモニターで確認してください。 |
| 雑談検索 | サーバー管理者のみ。取り込み元で開き、新着だけの有効化、過去ログの取り込み、停止・削除ができます。有効化と追加取り込み時はチャンネルに通知します。 |

変更前後を確認して「保存」を押すと、サーバー全体に反映されます。個別に設定した項目は「共通設定に戻す」で継承に戻せます。設定を開いた後に他の人が設定を保存した場合は、画面を開き直してください。既存のコマンドとモニターも引き続き利用できます。


- メンション、Botへの返信、/search で開始。/config_set continuation.enabled true で本人のみ120秒未満、最大5回の会話継続を有効化。「会話終了」で打ち切る。
- `/image prompt:夜空を見上げる黒猫 size:横長` でPNGを1枚生成し、実行したチャンネルに投稿する。正方形（既定）・横長・縦長から選択。Botにファイル添付権限が必要。通常のメッセージから画像生成は開始しない。
- **画像生成は有料で、既定では全メンバーが利用可能。** モニターの「設定値」→「サーバー設定を編集」→「画像生成」でサーバーごとに切り替えられる。既存の `OPENAI_API_KEY` と `agent.image_model`（既定 `gpt-image-2`）を使用。指定した説明だけを画像生成APIに送り、説明と生成画像はBotの対話履歴に登録しない。生成結果はDiscord上に残る。
- `/memory_add text:猫が好き` で記憶を追加。`/profile` でIDを確認して `/memory_edit` で訂正し、`/memory_forget` で削除を確認する。「覚えて」「訂正」「忘れて」を含む発言も通常の会話として扱う。通常の会話は周辺履歴を一時参照し、Botとの対話を保存。20行または最終応答から10分経過で要約と記憶抽出を予約する。抽出失敗時は1分、5分、30分後に再試行し、それでも失敗した分だけ24時間後に再試行する。後続の会話は先に処理できる。業務上の秘密を入力しない。
- チャンネルを閲覧できるメンバーは誰でも `/memory_extract` で、今のチャンネル（スレッド内ならそのスレッド）の未処理のBot対話を待ち時間なしで要約・記憶抽出の対象にできる。本人だけに予約件数を通知する。抽出結果は各自が `/profile` で確認できる。長期的な事実がなければ記憶は増えない。処理済み・処理中・再試行待ちの履歴は重複処理しない。
- 本文は90日、画像実体は30日を標準とし、要約未完了なら原文の削除を延期。長期記憶・要約は残る。/history_reset は現在のチャンネルの履歴用。Discordの元投稿やバックアップの削除は別途必要。
- 管理者と指定ロールは /chara、/config_set_model などを利用できる。/admin_role、/guild_purge は管理者のみ。詳細は [権限表](docs/v2/discord_commands.md)。

### サーバー内で雑談を横断検索する（任意）

モニターの「雑談検索」または `/channel_rag` で選ぶのは**履歴の取り込み元**です。例えば「ゲーム」だけを有効にすると、「雑談」でのメンションにも「ゲーム」の過去の投稿を使えます。「雑談」の投稿はこの操作では索引に追加されません。利用先の設定や再取り込みは不要です。

- 「サーバー全体」は、同じサーバー内でBotと質問者が履歴を閲覧できる場所から参照できます。別のサーバーやDMからは参照できません。
- 「この場所のみ」は、非公開・年齢制限付きのチャンネルや、閲覧・履歴を一部のメンバーに制限した場所です。公開スレッドは親の公開範囲も確認します。
- 参照範囲は現在のDiscord権限で決まります。非公開から公開に変更すると取り込み済みの過去ログも共有対象になるので、必要に応じて公開前に「停止・削除」を実行してください。すでに送信した回答やその履歴は残ります。

「先週話していた集合場所は？」のような質問に、Bot宛てでない過去の会話も使えます。既定は無効です。サーバー管理者が対象のテキストチャンネルまたはスレッドで実行してください。親チャンネルの設定はスレッドに引き継がれません。Botにはチャンネルの閲覧、履歴の読み取り、送信の権限と Message Content Intent が必要です。

| コマンド | 動作 |
|---|---|
| `/channel_rag action:enable limit:500` | 最新500投稿を調べ、新着の取り込みを開始。0なら新着のみ |
| `/channel_rag action:import limit:5000` | 有効な場所で直近最大5,000投稿を再走査。重複はスキップ。停止中の投稿の補完にも使用 |
| `/channel_rag action:status` | 有効状態と索引に登録された投稿数を確認 |
| `/channel_rag action:disable` | 取り込みを停止し、この場所の雑談検索データを削除。既存の対話履歴や長期記憶は維持 |

有効化・再取り込み時にはチャンネルに通知します。参加者と取り扱いを確認してから利用してください。検索語には発言内容が残るため、DBやバックアップは対話履歴と同様に保護してください。索引の保存期間は `memory.history_days`（既定90日）です。投稿の取り込みにOpenAI APIは使用しません。

メンションや返信などでBotが応答する際、参照できる取り込み元をまとめてキーワード検索し、Discordで再確認できた最大3件の本文（各先頭500文字）・チャンネル名・日時・表示名を会話モデルに渡します。入力トークンは増えます。添付ファイルは検索対象外です。投稿の編集や削除はDiscordから通知を受けた時点で索引に反映します。Botの停止中に編集された投稿は古い語でヒットする場合があります。回答時には現時点の本文を使用します。

初回起動時にSQLiteをバージョン4へ移行します。旧バージョンへ戻す可能性があれば、更新前にBotを停止してデータボリュームをバックアップしてください。

## モニターの設定（ローカル・SSH・LAN）

Docker Composeでは、**ループバックとLANのIPを同じポートで併用できます。** `MONITOR_HOST` を省略すると、BotのPCとSSH転送経由だけで利用できます。Pythonで直接起動する場合はループバック限定です。

### 1. 初回のみモニターと認証を設定する

すでにモニターを利用している場合は手順2に進んでください。初期状態では無効です。`bot/setting.yaml` の既存の `monitor` セクションで `enabled` を `true` にします。

```yaml
monitor:
  enabled: true
```

BotのPCで、リポジトリ直下から以下を2回実行します。`owner` と `operator` にはそれぞれ異なる長いパスワードを入力してください。同じパスワードではログインできません。

```sh
docker compose run --rm --no-deps bot python -c 'from getpass import getpass; from argon2 import PasswordHasher; print(PasswordHasher().hash(getpass()))'
```

出力されたArgon2idハッシュをそれぞれシングルクォートで囲み、リポジトリ直下の `.env` に設定します。

```dotenv
MONITOR_OWNER_HASH='ここにowner用のハッシュを貼り付ける'
MONITOR_OPERATOR_HASH='ここにoperator用のハッシュを貼り付ける'
```

### 2. 接続先を選ぶ

以下はポート `8082` の例です。`MONITOR_PORT` の既定値は `8080` です。

**ローカル・SSHのみ**で利用する場合は、`.env` に `MONITOR_PORT=8082` を設定し、`MONITOR_HOST` は省略します。

**LANからも接続する場合**は、BotのPCで `ip -br -4 addr` を実行し、有線LANまたはWi-FiのIPv4アドレスを確認します。例えば `192.168.1.100/24` と表示された場合、`/24` を除いた値を `.env` に指定します。

```dotenv
MONITOR_HOST=192.168.1.100
MONITOR_PORT=8082
```

指定できるのはBotのPCに割り当てられたプライベートIPv4（`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`）です。IPが変わるとコンテナが起動できなくなるため、ルーターでのDHCP予約を推奨します。

**LAN経由のHTTP通信ではパスワードや対話履歴が暗号化されません。** 信頼できるLANでのみ使用し、ルーターでインターネット側へのポート転送は行わないでください。Dockerの転送経路で送信元IPが変わる場合があります。必要に応じてDockerの公開ポートに適用されるファイアウォールでも接続元を制限してください。

### 3. 反映して接続を確認する

BotのPCで以下を実行します。LANを併用する場合は、`docker compose ps bot` の `PORTS` に `127.0.0.1:8082` と `192.168.1.100:8082` の両方が表示されることを確認してください。

```sh
docker compose up -d --build --force-recreate bot
docker compose ps bot
```

| ブラウザを開く場所 | 接続先の例 |
|---|---|
| BotのPC | `http://127.0.0.1:8082/` |
| SSH転送中の手元のPC | `http://localhost:8082/` |
| 同じLANの別PC・スマホ | `http://192.168.1.100:8082/` |

VS CodeのRemote - SSHでは「ポート」タブでリモートの `8082` を転送し、「転送されたアドレス」を開きます。SSHコマンドを使う場合は、手元のPCで以下を実行し、接続を維持します。`user@hostname` は普段のSSH接続先に置き換えてください。

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8082:127.0.0.1:8082 user@hostname
```

どの接続先でも、ユーザー名と手順1で入力したパスワードでログインします。`owner` は非公開チャンネルを含む全サーバーの保存済み対話を閲覧できます。`operator` は概要・設定値・エラーのみ閲覧できます。[モニター仕様](docs/v2/monitor_design.md)

**LAN公開を止めるには**、`.env` から `MONITOR_HOST` を削除し、手順3のコマンドを再実行します。公開先が `127.0.0.1` だけに戻っても、SSH転送は引き続き利用できます。

### エラーを確認する

Discordの返信とモニターの「エラー」に、取得できたHTTPステータス、エラーコード、日本語メッセージを表示する。例えば `[HTTP 429 / insufficient_quota]` はAPIの利用枠不足を示す。APIキーや投稿内容が含まれる可能性があるため、例外原文は表示しない。未知のコードはHTTPステータスや処理の種類に応じて分類する。バックグラウンド処理の障害はDiscordに投稿しない。

### 雑談検索のチャンネルを変更する

1. モニターに `owner` でログインし、対象サーバーの「雑談検索」を開きます。チャンネル名・IDで絞り込めます。
2. 「遡る投稿数」を選び、対象の「有効にする」を押します。既定は500件です。「新着のみ」なら過去の投稿は取り込みません。確認後にDiscordへ通知を投稿し、すぐに設定を反映します。
3. 有効な場所では登録件数を確認し、「追加取り込み」で過去ログを補完できます。「更新」でDiscord側での変更も確認できます。

「停止・削除」は確認後、そのチャンネルの雑談検索用の索引を削除します。対話履歴と長期記憶は維持します。切り替え先で有効化できたことを確認してから元の場所を停止してください。Botが取得できなくなった登録先もIDで停止できます。モニターと `/channel_rag` は同じ設定を使います。

### サーバー設定を変更する

`owner` でサーバーを選び、「設定値」→「サーバー設定を編集」を開く。会話継続、履歴と記憶、検索、URL、画像、用途別モデルと出力上限、固定人格をまとめて変更できる。「継承に戻す」で項目ごとの上書きを解除し、「保存」で確定する。保存先はサーバーごとのSQLite設定で、次のリクエストから反映する。Discordの設定コマンドとも共有する。保存すると会話継続の状態がリセットされる。

- 画像の保存日数は履歴の保存日数以下にする。短縮すると次の定期整理で期限切れデータが削除される。
- X MCPは共通設定で有効な場合のみ切り替え可能。temperatureは対応モデルでのみ表示する。
- 固定人格は `operator` も閲覧できる。秘密情報は入力しない。認証情報、モニターの公開設定、管理ロールは編集対象外。

### スラッシュコマンドの同期先を追加する

1. Discordで追加先にBotを招待する。
2. モニターに `owner` でログインし、「更新」→「コマンド同期先の追加」を開く。
3. 候補からサーバーを選ぶかIDを貼り付け、サーバー名を確認して「追加して同期」を押す。

同期が成功すると追加IDをSQLiteに保存する。コンテナ再作成後も `.env` の `GUILD_ID` と合わせて同期する。`.env` は書き換えず、初期IDは引き続き必須。参加サーバーの表示やメッセージのアクセス制限には使わない。`operator` は閲覧のみ。

初回起動時にDBをスキーマ版3に更新する。以前のバージョンへ戻す可能性があれば、更新前にBotを停止し、データボリュームをバックアップする。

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

Discord の質問に応じて、投稿、ニュース、ユーザー検索、プロフィール、指定ユーザーの投稿、日本のトレンド、スペースから検索先を選びます。本人の投稿やプロフィールを調べる場合は `@ユーザー名` を指定してください。トレンドは日本全国（WOEID 23424856）の一覧を取得し、必要に応じて話題を絞ります。

`mcp.search_result_limit` の既定値は 20 件です。各ツールが対応する件数指定と上限・下限に合わせます。投稿検索では直近の検索を優先し、利用可能なツールによっては全期間検索を使います。サーバー側の `allowed_tools` を指定した場合はその範囲内で選択します。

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
      request_timeout: 30
```

MCP のツール一覧に表示されても、認証方式や契約によって実行できない場合があります。コミュニティ検索はユーザー認証が必要なため、この Bot の検索対象には含めていません。利用権限や料金は X 側でも確認してください。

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
