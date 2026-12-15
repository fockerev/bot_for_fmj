# モジュール境界とトークン集計

既存 bot/modules 配下を段階的に拡張し、一括移動は行わない。新しい引数はキーワード指定。DB、時計、Discord、モデル、検索は生成箇所で注入する。

|所有ファイル|入口と戻り値|境界|
|---|---|---|
|cogs/chat.py|on_message → None|Discord型の変換、権限、送信結果の記録。CLIは tools/chat_cli.py から同じサービスへ|
|modules/conversation_service.py|ask、handle|askはKのロックを取得する。Discord受信側でロックを取得済みならhandleを呼ぶ。送信確定まで直列化する|
|modules/context_builder.py|ContextBuilder.build → list[ChatMessage]|保存済みの対話とDiscord取得分を統合し、引用・記憶・資料を含む入力を組み立てる|
|modules/gateway.py|Gateway.chat、Gateway.__call__|会話、検索、画像、記憶処理等のモデル呼び出し。Meterで物理応答ごとの利用量を取得|
|modules/agent_service.py|convert_messages、build_mcp_tool|MAF形式への変換とMCP接続|
|modules/memory_service.py|search、forget、save|本人・チャンネルと共有範囲の確認、記憶の管理|
|modules/repository.py|tx、history、message、image|DiscordとCLIの履歴取得を共通化。ロールバック時はその取引で追加した画像も削除|
|modules/usage_service.py|record、totals、summary|API応答の入出力トークンを記録し、Guild単位で集計|
|modules/worker.py|run_due|MemoryServiceが継承。Bot起動で1回開始し再接続で増殖させない|

旧ChatServiceとAgentService.generateは互換用に維持する。v2のDiscord・CLIのモデル通信はGatewayを経由する。

## R7 月次トークン記録

API応答を受け取った時刻のJST年月で集計する。リクエストID、モデル、用途、入力・出力トークン数を物理応答ごとに保存する。Embeddingの出力は0。使用量が不明なら推測せず除外する。料金計算、予算チェック、通知は行わない。
