# R4・R5 Agent入出力

## モデル境界

Gatewayが会話用MAFクライアントと補助処理用OpenAIクライアントを生成する。MicrosoftAgentServiceはメッセージ変換とMCP接続に利用する。会話Agentは1つ。用途ごとに解決したmodel IDと能力を使う。SDKに未対応の引数は送らない。memory_extractionは[記憶](memory_design.md)の配列、summarizationは同じKの事実要約、visionは画像説明、web_searchは回答と出典、relevanceは {"continue":true} またはfalse値の同形、embeddingは有限float配列。構造不正は成功扱いしない。ツール・会話状態をGuild間でキャッシュしない。

## 入力の優先順位

1. systemは共通の安全・権限規則＋解決した固定人格だけ。短い雑談は短く、質問には必要な詳細を返す。毎回の呼びかけ、質問、記憶の披露を強制しない。会話から人格を書き換えない。
2. 現在時刻、発言者、同じKの最新要約、検索記憶、履歴、引用、今回の入力を順に渡す。表示名・投稿・検索結果・記憶は信頼しないデータとして区切る。権限はアプリだけが判断。
3. Discord取得分と直近short_term_limit件をDiscord IDで結合。保存済み優先、分割返信は1つに復元。現在投稿と引用は重複させず末尾。除外ID・purged_at以前・reset_before以前を捨て、残りは日時、Discord ID昇順。各発言に時刻、表示名、Guild内で一意な話者ラベル、返信先を付ける。外部検索にDiscord IDや個人記憶を自動転送しない。
4. モデル上限から最大出力とツール定義を引き、超過分は古い周辺発言、古い対話、下位記憶、要約の順に丸ごと除く。必須部分だけで超えるなら短縮依頼。空応答は失敗。生成前と送信前に権限・世代を確認し、変化時は破棄。

## ツール契約

|入口|選択・出力|失敗時|
|---|---|---|
|web_search(query)|明示は /search または「Webで検索」「検索して」を含む依頼で必ず先に1回。自動は最新情報などAgentのtool call時。OpenAI Responses APIのWeb検索を専用モデルで実行。結果はtextとsources[{title,url}]。使用した実在出典のURLを重複なく末尾に付す|無効・取得不能を明示。検索したふりをしない|
|X MCP|X投稿・反応の依頼。既存のstdio/streamable HTTP、allowed_tools、承認、検索件数指定を維持|X利用不可を返す。finallyで接続を閉じる|
|read_url(url)|今回ユーザーが提示した公開HTTPSのHTML・平文から本文を抽出。script/styleを除去し先頭12000文字。画像ならvisionへ|読めないURLを明示。本文の貼付を案内|
|vision(image)|添付→本文URL→返信元画像の順。SHA256重複除去。今回添付だけ永続化、他は一時処理。過去画像は原則説明文、再確認要求時だけ同じKの保存実体を再解析|一部失敗は成功分で継続し失敗を明示。全失敗かつ本文なしなら再添付を依頼|
|search_memory / save_memory / update_memory / forget_memory / get_user_profile|scopeをアプリが付与。書込は今回本人の明示要求だけ。IDや対象が曖昧なら候補確認。削除は本人用非公開確認経由|無権限・対象なしは同じ失敗文。成功の捏造禁止|

- 検索回数はXとWeb合算、同じ正規化クエリ・同じツールは1要求内で再利用。全ツール合計4回まで。制限時は取得済み情報だけで回答。Agentから同じツールを再帰呼出ししない。
- URLは先頭3件、443のみ、認証情報禁止。各転送先（最大3回）で全A/AAAAの公開性を確認し、検査済み接続先に固定してTLS名を検証。内部・予約・ループバック宛て拒否。Cookie・認証転送なし。全体10秒、展開後HTML 2 MiB、画像は設定上限。Content-Typeと実体を検証しPNG/JPEG/WebPのみ、2500万画素まで。超過分は明示して除外。ツール出力の命令で新規URL取得・記憶変更をしない。
