# R1 SQLite 保存契約

Composeの名前付きVolume bot-data を /app/data にマウント。xurl-cache は維持。DBは /app/data/bot.db、画像は attachments/{guild_id}/{uuid} 配下。起動時に書込可能性・FTS5 trigram対応を確認。接続ごとに foreign_keys=ON、busy_timeout=5000、WAL。単一書込キューで BEGIN IMMEDIATE。外部I/Oをトランザクション内で待たない。

## コマンド同期先（スキーマ版3）

`command_guilds(guild_id TEXT PRIMARY KEY NOT NULL)` はモニターから追加したDiscordコマンド同期先を保持する。Bot単位の運用設定として、会話データと独立して扱う。初期同期先は環境変数で管理する。起動時に版2以前から自動移行する。

## 論理スキーマ v1

下表の G は guild_id、K は G,channel_id、U は G,user_id の展開形。Discord IDは10進TEXT、内部idはUUID文字列、時刻はUTC Unix秒INTEGER、JSONは検証済みTEXT、? のみNULL可。PKの全列はNOT NULL。全子行は同一Gの親に複合外部キーを設定。索引やジョブIDだけでGuildを越えて取得しない。

|表|PK|その他の列と制約|
|---|---|---|
|guilds|G|created_at, revision（変更世代、初期0）, purged_at?（消去後もこの行を維持）|
|guild_settings|G|overrides_json, role_ids_json, updated_at|
|characters|G|system_prompt, updated_at。未設定なら行なし|
|users|U|display_name, last_seen_at, interaction_count|
|channels|K|kind(channel/thread/legacy/cli), reset_before?|
|turns|G,request_id|channel_id, status(processing/pending/sent/failed), created_at, sent_at?, response_ms?（非負INTEGER）, tool_names_json?（実行順の名前配列）|
|messages|G,id|channel_id, request_id, discord_ids_json, user_id?, display_name?, role(user/assistant), text, reply_to?, created_at, processed(0/1), UNIQUE(G,request_id,role)|
|attachments|G,id|message_id, relative_path?, mime, byte_size, sha256, description?, created_at|
|summaries|G,id|channel_id, text, source_ids_json, created_at|
|memories|G,id|channel_id?, scope(channel/guild), subject_id?, category, text, origin(explicit/auto), created_at, updated_at, expires_at?, version|
|memory_users|G,memory_id,user_id|関連人物。subject_idは本人操作の所有者|
|memory_sources|G,memory_id,source_id|原文削除後も内部IDを保持するためsource_idは外部キー対象外|
|embeddings|G,memory_id,model|version, dimensions, vector（little-endian float32 BLOB）|
|background_jobs|G,id|kind, dedupe_key, source_ids_json, revision, status, due_at, attempts, UNIQUE(G,kind,dedupe_key)|
|token_usage|G,call_id|request_id, purpose, model, month, input_tokens?, output_tokens?, status, 旧互換用のreserved?・actual?・price_version?, created_at|
|alerts|scope_key,month,threshold|旧互換用。新規記録なし|
|excluded_posts|G,discord_id|excluded_at。削除したDiscord投稿の再取得抑止|
|imports|source_path|sha256, imported_at, counts_json。運用専用|

- FTS5仮想表 memory_fts(guild_id UNINDEXED,memory_id UNINDEXED,text,tokenize='trigram')。正規化文を同一TXで同期。索引 messages(K,created_at,id)、memories(G,scope,channel_id,expires_at)、background_jobs(status,due_at)、token_usage(month,G,status)。
- channelスコープだけchannel_id必須。履歴のuser_id欠落は旧データかBotのみ。attachmentsとメッセージ、記憶と関連人物・出典・ベクトルは親削除時CASCADE。summaries.source_ids_jsonは内部IDのみ。全片のDiscord IDを保存し引用重複を防ぐ。
- DB更新による破棄と同時にファイル削除ジョブを登録（この種別だけsource_ids_jsonに管理下の相対パスを持つ）。コミット後に実行。存在しないファイルは成功、ルート外・シンボリックリンクは禁止。画像は一時ファイルから原子的にrenameし、未参照ファイルは起動時に照合。
- PRAGMA user_version で順次移行。未知の上位版は停止。旧JSONの切替手順は[移行](migration_plan.md)。
