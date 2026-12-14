# 設定の正本

以下は設計上の初期値。秒・件・日・バイトは整数。現行 setting.yaml の agent、bot、logging、mcp は残す。新キーが欠けた場合だけ既定値を補完する。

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
  max_search_calls: 2
  max_images: 4
  max_image_bytes: 20971520
usage:
  timezone: Asia/Tokyo
  global_limit_usd: null
  guild_limit_usd: null
  thresholds: [50, 80, 95, 100]
  notification_channel_id: null
models:
  chat: null
  memory_extraction: null
  summarization: null
  vision: null
  web_search: null
  relevance: null
  embedding: text-embedding-3-small
```

- models各値は非空のOpenAIモデルID。null は chat → 旧agent.model、他の生成用途 → 解決後のchat。embeddingは独立。旧Guild modelはchatへ、custom_system_promptは人格へ移す。旧history_sizeは既存明示値をshort_term_limitに引き継ぐ（現行16、新規30）。履歴削除件数には使わない。
- Guild上書き > YAML > 上記初期値。人格はGuild設定 > bot.default_system_prompt。Guildで上書き可能なのはコマンド表の項目のみ。共通のモデル許可リスト・価格表、全体予算、接続先、秘密情報は運用者専用。APIキーは環境変数だけで受け取る。
- 期間・件数は正整数（履歴取得のみ0で無効、最大100）。boolを整数と解釈しない。image_days ≤ history_days。モデル能力は用途ごとに検証。無効なYAMLは起動失敗、無効な変更は旧値維持。設定は保存成功後の次の要求から反映。
- USDは非負の小数6桁以内。null は未設定、0 は停止。どちらかの予算未設定なら有料処理を開始せず管理者に通知。30/10ドルは提案例で自動適用しない。初期管理ロールは空。通知先未設定時は管理用ログに警告。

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

portは1024〜65535、更新間隔は5〜3600秒、件数は各1〜100、テーマはsystem/light/dark。変更後は再起動。ポート変更時はComposeとSSH転送先も合わせる。無効時は認証情報不要。
