# モジュール境界と料金規則

既存 bot/modules 配下を段階的に拡張し、一括移動は行わない。新しい引数はキーワード指定。DB、時計、Discord、モデル、検索、価格表は生成箇所で注入する。

|所有ファイル|入口と戻り値|境界|
|---|---|---|
|cogs/chat.py|on_message → None|Discord型の変換、権限、送信結果の記録。CLIは tools/chat_cli.py から同じサービスへ|
|modules/chat_models.py|ChatRequest にchannel_id, request_id, display_name, reply_to?, recent_postsを追加|既存guild_id,user_id,text,image_urls,reference_textを保持。recent_postsは一時データ|
|modules/conversation_service.py|async accept(event) → direct/continue/ignore|Kのロックを送信確定まで保持。別Kは並行可|
|modules/chat_service.py|async handle_chat(request) → ChatResponse|既存戻り値維持。message_countは現Kの今回を含む対話行数。送信後 async finalize(request_id,discord_ids,success)|
|modules/context_builder.py|async build(request,config) → list[ChatMessage]|永続履歴を直接変更しない|
|modules/agent_service.py|async generate(messages,settings) → AgentResult|既存Protocol、Fakeを維持。MAF型を外に漏らさない|
|modules/memory_service.py|async search(scope,text) → list[Memory]、async forget(scope,id) → bool|検索と削除を共通化。scopeは認証済みG,K,U,権限|
|modules/repository.py|transaction、load_context、save_turn、finalize_turn|SQLite操作を集約。旧session_store、guild_configは互換入口に限定|
|modules/usage_service.py|reserve(call_id,quote)、settle(call_id,usage)|全有料通信の直前・直後。call_idは物理送信ごとに一意|
|modules/worker.py|async run_due(now) → 処理件数|Bot起動で1回開始。再接続で増殖禁止。停止時に新規取得を止める|

## R7 月次予算

1. JST送信予約時のYYYY-MMに帰属。運用者の価格表は版、provider、model、入力/出力100万token当たりmicroUSD、検索1回単価、画像等の追加単価を持つ。各項を整数切上げして合算。全用途とバックグラウンドも同じ台帳に計上。無料Fakeは0、実際の単価不明なら停止。
2. 最大入力（画像・ツール出力含む）と最大出力、固定料で上限額Qを算出。算出不能なら拒否。BEGIN IMMEDIATEで月内のsettled実額＋reserved/unknown予約額を全体・G別に集計。両方で合計+Q ≤ 上限の場合だけreservedを挿入しcommit後に送信。SDKの暗黙再試行は無効化。追加呼出しは毎回再予約。
3. 成功は実績で一度だけsettledへ。確実な未送信はcancelledで0、送信後タイムアウト・実績欠損・起動時の未確定はunknownとして予約を維持。実績超過は実額を記録し警告。上限時も削除・設定・料金照会は許可。請求書との一致は保証しない。
4. 精算時（unknown含む）に実績＋unknownの比率が到達した各閾値をalertsに一意登録。未送信だけ再試行。全体は運用ログ、Guildは指定通知先、失敗時は管理ログ。本文やキーは出さない。月替わりは新しい集計キーを使い履歴保持。
