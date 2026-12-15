# 実装順と旧環境の移行

## 作業単位

各行を独立した差分にする。先に該当T番号の失敗テストを追加し、機能追加後に既存回帰と合わせる。次行に未実装の機能を成功扱いするstubを残さない。途中段階は本番切替しない。

|順|対象と依存|完了ゲート|
|---|---|---|
|1|requirements.txt、agent_service、CLI。設計時確認版agent-framework 1.27.0を基準に実装時の最新安定版をPyPIで再確認し、Python 3.14で互換確認後に正確な版を固定。SDK差分はadapterに限定|既存Fake CLI・MCP変換・画像テスト、バージョン記録|
|2|repository、schema、Compose、旧JSON importer|T01–03。旧JSONへの二重書込なし|
|3|受信・送信、履歴、ContextBuilder、固定人格|T04–06、T11|
|4|モデル解決・トークン記録|T12、T18–19|
|5|記憶・要約・Worker・忘却|T07–10、T16–17|
|6|Web、X、画像、URL|T13–15|
|7|管理コマンド・権限・継続設定の公開|T20–21とT06再試験|
|7a|[ローカルモニター](monitor_design.md)。段階2でturnsの追加列、段階3で計測を準備|M01–06。無効時もBot単独で動作|
|8|復元演習、README・運用設定の同期|全T、既存回帰、実通信結果を別記|

## 初回切替

1. 旧Botを停止し、**旧コンテナを削除する前に**コンテナIDを記録。docker cp で /app/data 全体をホストの空の保護ディレクトリに退避。現行Composeのxurl-cacheには会話がない。件数、サイズ、SHA256、復元可能性を照合。イメージに含まれるbot/dataを本番データとして自動採用しない。
2. 新しい空のbot-dataをnocopyで接続。退避元は /legacy に読取専用マウント。新規環境は明示的な新規モード。移行指定時の入力欠落は停止。ログイン前に全件検証し単一TXで投入。旧GuildSpecificConfig.from_dictとChatMessage.from_dictの形式を使い、日時欠損・破損・Guild不一致は補完せず中止。
3. guild_configs.json の明示設定を優先、未設定時だけsessions/guild_{id}.jsonのsystem_promptを利用。発言者不明はNULL、Kは専用legacy。request_idはファイルハッシュ＋配列位置。元時刻・順序・画像を維持し、埋込画像は検証後ファイル化。旧URLは自動取得しない。legacyは管理者のローカル照合専用。通常検索・抽出・Discord表示から除外し、手動整理まで期限処理対象外。
4. importsと同一ハッシュは無変更、同一パスの変更・既存設定との競合は中断。失敗時はrollback、作成した未参照画像だけ回収。成功後に件数、integrity_check、foreign_key_check、再実行、再作成試験。/legacyを外す。検証中は旧Botと同時接続しない。
5. 切替失敗時は新Bot停止、旧イメージと退避データを別コンテナへ復元。切替後の新規分は自動逆変換されないので新Volumeを保全。通常バックアップは書込停止中にSQLite backup APIと画像を一組で別ストレージへ。復元試験は隔離Volumeで行う。down -v はデータを消すので通常手順に含めない。

## 旧仕様からの差

Guild全体の短期履歴・JSON上書き・件数による物理削除を廃止。cliは専用K=cli、開発用別DBを使い既存引数維持。旧テストのこれらの期待値だけを新契約へ移し、旧形式読取は移行テストに残す。コマンドの権限、返信条件、画像実体の保存先は各新仕様を優先。
