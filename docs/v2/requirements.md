# Discord Bot v2 実装仕様と索引

対象は feat/bot-v2。移行元は migration/microsoft-agent-framework の de238ce。運用手順はリポジトリ直下のREADMEを参照。実装担当はまず本書、担当行の参照先、[受入試験](test_plan.md)、[移行・作業順](migration_plan.md)を読む。

## 判断規則

ユーザー選択を下表の必須要件とする。設計で補った初期値・技術選定も変更合意までは固定する。例文、AIの語尾、内部の補助関数名は自由。値は [設定](configuration.md)、保存形式は [DB](database_design.md)、権限は [コマンド](discord_commands.md) が正本。旧設計・旧テストとの意図した差分は移行表に限定する。矛盾や未定義の課金・権限操作は推測で許可せず、該当ケースを報告する。

|ID|完了時に利用者から見える動作|仕様|試験|
|---|---|---|---|
|R1|コンテナを再作成しても設定・会話・記憶・未完了処理が残る|[DB](database_design.md)、[移行](migration_plan.md)|T01–03|
|R2|メンションとBotへの返信で発言者と周辺会話を理解。継続は任意|[全体](software_overall_design.md)|T04–06|
|R3|短期はチャンネル別。明示と自動の長期記憶をGuild内で許可範囲に応じてハイブリッド検索|[記憶](memory_design.md)|T07–10|
|R4|設定した人格を維持し、用途ごとにモデルを選択|[Agent](agent_design.md)、[設定](configuration.md)|T11–12|
|R5|自動・明示Web検索、X、添付・画像URL・一般URLの理解|[Agent](agent_design.md)|T13–15|
|R6|履歴は要約、画像は説明を残して期限削除。本人の削除要求を優先|[記憶](memory_design.md)|T16–17|
|R7|月次の入出力トークン記録。管理者と指定ロールで操作を制御|[モジュール](module_detail_design.md)、[コマンド](discord_commands.md)|T18–21|
|R8|SSH経由で稼働状況・実効設定・エラー・直近対話を閲覧|[モニター](monitor_design.md)|M01–06|

## 初版の境界

単一ホスト、Bot 1プロセス、Python 3.14、Microsoft Agent Framework (MAF) を継続。Semantic Kernel SDK の併設、全発言の収集、無条件の自発発言、口調の自動学習、DM、動画解析、複数人格プリセット、別DBサービスは対象外。モデルの運用値は配備者が指定。既存CLIとFakeAgentServiceを維持する。
