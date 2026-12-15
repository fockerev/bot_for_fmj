# モジュール境界とトークン集計

既存 bot/modules 配下を段階的に拡張し、一括移動は行わない。新しい引数はキーワード指定。DB、時計、Discord、モデル、検索は生成箇所で注入する。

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
|modules/usage_service.py|record、totals、summary|API応答の入出力トークンを記録し、Guild単位で集計|
|modules/worker.py|async run_due(now) → 処理件数|Bot起動で1回開始。再接続で増殖禁止。停止時に新規取得を止める|

## R7 月次トークン記録

API応答を受け取った時刻のJST年月で集計する。リクエストID、モデル、用途、入力・出力トークン数を物理応答ごとに保存する。Embeddingの出力は0。使用量が不明なら推測せず除外する。料金計算、予算チェック、通知は行わない。
