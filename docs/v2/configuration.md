# 設定の正本

通常の起動に必要なのは [.env.example](../../.env.example) の先頭3項目。Bot本体は [bot/setting.yaml](../../bot/setting.yaml) を読み込む。`config.yaml` は使用しない。ComposeではYAML変更後に再ビルドし、環境変数の変更後はコンテナを再作成する。Pythonで直接起動するとリポジトリ直下の `.env` を読み、既存の環境変数を優先する。

## 環境変数の要否

| 変数 | 要否 | 役割・省略時 |
|---|---|---|
| DISCORD_BOT_TOKEN、OPENAI_API_KEY | 必須 | DiscordとOpenAIの認証。Gitに登録しない |
| GUILD_ID | 必須 | コマンド同期先のサーバーID。複数はカンマ区切り。モニターで追加したIDはSQLiteから合流する。アクセス制限用ではない |
| BOT_PREFIX、TZ | 任意 | コマンド接頭辞は `/`、Composeのタイムゾーンは Asia/Tokyo。月次集計はJST固定 |
| MONITOR_OWNER_HASH、MONITOR_OPERATOR_HASH | 管理画面のみ | 別々のパスワードから生成したArgon2idハッシュ |
| MONITOR_HOST | 任意 | Composeの追加公開先。ホストのプライベートIPv4（10/8、172.16/12、192.168/16）。未設定時は127.0.0.1のみ |
| MONITOR_PORT | 任意 | Composeでは8080。公開ポートと内部待受を同じ値に設定 |
| X_BEARER_TOKEN | XのHTTP接続のみ | mcp.enabled を true にして利用。Web検索には不要 |
| X_CLIENT_ID、X_CLIENT_SECRET、X_REDIRECT_URI、INSTALL_NODE | XのOAuth接続のみ | READMEのstdio設定を使用。ComposeでNodeを組み込むときだけ INSTALL_NODE=true |
| LEGACY_DIR | 旧データ移行時のみ | compose.import.yaml が IMPORT_LEGACY=1 を設定。通常のComposeには引き渡さない |
| BOT_DATA_DIR、CLI_DATA_DIR | 直接起動・検証用 | BotとCLIの保存先。Composeでは /app/data を名前付きボリュームに固定 |

## 配布設定と変更の判断

| 項目 | 配布値 | 理由 |
|---|---|---|
| agent.model | gpt-6.2-sol | 生成系の共通モデル。gpt-5.4-mini、gpt-4.1 への手動切替も可能。自動切替はしない |
| agent.max_tokens | 4096（省略可） | 生成1回の共通上限。会話の出力枠は履歴を入力に収める際にも使用 |
| output_limits | memory_extraction と summarization は2048、relevance は512 | 設定した用途だけ上書きする。chat、vision、web_search は配布時に共通上限を継承。embedding は対象外。正整数のみ指定可能 |
| agent.image_model | gpt-image-2 | /image の専用モデル。OpenAI Images APIのPNG出力とmedium品質に対応するモデルを指定 |
| agent.image_detail | auto | 画像の解像度を自動選択。lowより利用量が増える場合がある |
| model_options | 同梱のGPT-6系とGPT-5系は temperature 送信なし | モデル固有の引数を分離。旧モデル用の温度は既定1.0 |
| bot | 関西弁、失敗入力を保存 | 既存の人格を維持。失敗した入力の保存が不要なら save_failed_user_message を false にする |
| conversation.short_term_limit | 16行 | 履歴を増やして入力が膨らむのを避ける。旧bot.history_sizeも読取可能 |
| tools、mcp | Web検索・URL取得は有効、Xは無効 | X接続だけ別途認証が必要。配布時のHTTP設定ではタイムアウト30秒、推奨20件 |
| provider、logging | OpenAI、INFO、logs/bot.log | 固定値と同じ指定を省略。ログは1MBごとに回転し3世代保持 |

既存のサーバー別モデル・人格設定は優先される。埋め込みは既存の検索データを維持するため変更しない。YAMLの真偽値には引用符を付けない。

## YAMLを省略した場合の既定値

以下は [defaults.yaml](../../bot/modules/defaults.yaml) の値。秒・件・日・バイトは整数。

```yaml
conversation:
  channel_history_limit: 20
  short_term_limit: 30
  continuation: {enabled: false, timeout_seconds: 120, max_turns: 5}
memory:
  idle_seconds: 600
  batch_messages: 20
  retrieval_limit: 10
  history_days: 90
  image_days: 30
tools:
  web_search: true
  url_reader: true
  image_generation: true  # /image の有効化。サーバー別にモニターで変更可能
  max_search_calls: 2
  max_images: 4
  max_image_bytes: 20971520
models:
  chat: null
  memory_extraction: null
  summarization: null
  vision: null
  web_search: null
  relevance: null
  embedding: text-embedding-3-small
```

- models各値は非空のOpenAIモデルID。null は chat → 旧agent.model、他の生成用途 → 解決後のchat。embeddingは独立。旧Guild modelはchatへ、custom_system_promptは人格へ移す。旧history_sizeは既存明示値をshort_term_limitに引き継ぐ（配布設定16、省略時30）。履歴削除件数には使わない。
- Guild上書き > YAML > 上記初期値。人格はGuild設定 > bot.default_system_prompt。Discordの設定コマンドとモニターの編集画面は同じGuild設定を共有する。モニターで上書きできる項目は[モニター仕様](monitor_design.md)を参照。共通のモデル許可リスト、接続先、秘密情報は運用者専用。APIキーは環境変数だけで受け取る。
- 期間・件数は正整数（履歴取得のみ0で無効、最大100）。boolを整数と解釈しない。image_days ≤ history_days。モデル能力は用途ごとに検証。無効なYAMLは起動失敗、無効な変更は旧値維持。設定は保存成功後の次の要求から反映。
- 初期管理ロールは空。旧usage設定は無視する。model_optionsでモデルごとにmax_inputとtemperature送信可否を指定可能。purposesは任意。指定時はmodelsの既知の用途または image_generation を1つ以上列挙する。未指定用途がGuildのchatを継承できない場合は共通chat、agent.modelの順で解決する。明示した共通モデルが用途外なら起動時に拒否する。

## R8 ローカルモニター

既存導入先で意図せず待受を開始しないよう、明示的に有効化する。[接続・認証・表示条件](monitor_design.md)を参照。Bot全体の設定で、Guild上書き不可。

```yaml
monitor:
  enabled: false
  port: 8080
  refresh_interval_seconds: 30
  history_limit: 100
  error_limit: 100
  default_theme: system
```

portは1024〜65535、更新間隔は5〜3600秒、件数は各1〜100、テーマはsystem/light/dark。変更後は再起動。Composeでは MONITOR_PORT がYAMLより優先される。直接起動時は環境変数を省略するとYAMLのportを使う。無効時は認証情報不要。

## モニターでのモデル選択

「設定値」→「サーバー設定を編集」で、会話・記憶抽出・要約・画像解析・Web検索・関連性判定・埋め込みは「用途別モデル」、画像生成は「生成設定」で変更する。

- 共通設定のモデルと `model_options` が候補になる。追加の埋め込み用候補には `purposes: [embedding]`、画像生成用には `purposes: [image_generation]` を指定する。用途指定のないモデルは汎用の6用途に表示する。
- Botの `OPENAI_API_KEY` で取得したモデルIDと照合する。結果は10分間共有する。取得失敗時は設定ファイルの候補を表示し、1分経過後に再度開くと再試行する。モデル一覧への掲載だけでは、各APIの機能や引数への対応は保証されない。
- 現在値が一覧外でも自動変更しない。「継承に戻す」でサーバー固有の設定を解除できる。埋め込みモデルを変更すると既存の記憶の再埋め込みでAPI料金が発生する場合がある。
