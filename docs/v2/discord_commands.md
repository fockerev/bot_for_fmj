# R7 Discord操作契約

P=Guildメンバー、M=現在のAdministratorまたは設定されたrole IDを1つ以上持つ人、A=Administratorのみ。上位は下位を含む。操作ごとに現在のGuild・チャンネル閲覧権・ロールを再確認。拒否時は「この操作を実行できません」、DB変更・外部呼出しなし。管理者でも他人の本人限定記憶の閲覧不可。

|権限|コマンドと引数|作用域・成功結果|
|---|---|---|
|P|/help、/config|使用可能コマンド、現在の人格名・モデル・継続状態。秘密・内部URLは除く|
|P|/history|現在Kの対話だけ直近short_term_limit件を時系列で表示|
|P|/search query|明示検索。空文字拒否|
|P|/image prompt [size=正方形]|指定文（1〜4000文字）からPNGを1枚生成しチャンネルに投稿。正方形・横長・縦長に対応。同一サーバーで同じ人の同時生成は1件まで。API利用料金が発生する|
|P|/profile、/memory|本人かつK内の情報、後者は閲覧可能な共有事項もID付き表示|
|P|/memory_add text [scope=channel]|本人の記憶。guild指定はMかつ公開条件を満たす場合のみ|
|P|/memory_edit id text|現在のチャンネルにある本人の記憶を1〜500文字で訂正|
|P|/memory_extract|現在のチャンネル・スレッドの未処理のBot対話を即時要約・記憶抽出のために予約。本人だけにBotの返信を含む対象メッセージ数を通知。処理済み・実行中・再試行待ちは除外|
|P|/memory_forget id、/profile_reset|本人の指定記憶、または同一G内の本人記憶全件を忘却。共有事項の削除はMのみ|
|M|/history_reset|現在Kの対話・画像・要約を消去しreset_beforeを設定。長期記憶は維持|
|M|/memory_reset|当該Gの共有記憶だけを忘却|
|M|/chara text、/chara_show、/chara_reset|1〜4000文字の固定人格を保存・表示・上書き解除。履歴と記憶を維持|
|M|/config_set_model provider model [purpose=chat]|openaiのみ。許可リスト確認後に対象用途だけ変更|
|M|/config_set key value|continuation.enabled、continuation.timeout_seconds、continuation.max_turns（conversation配下）、tools.web_searchのみ|
|M|/config_reset|人格、モデル、継続、検索の上書き解除。ロールを保持|
|M|/usage|自Guildの当月の入出力トークン数と用途別内訳|
|A|/admin_role add/remove role|管理ロールID集合の追加・削除。everyone不可|
|A|/guild_purge|自Guildの会話・記憶・画像・設定を削除。再取込防止記録と利用量・除外の最小記録を保持|

既存hybrid名を維持。新規はslashのみ。検索・画像生成・help以外の結果はephemeral、prefixで非公開応答が必要ならslashへ誘導して未実行。削除・reset・purgeは件数と範囲を示し本人限定60秒の確認を必須にする。確認時に対象ID集合・世代・権限を再検査、差異や期限切れは無変更。確認は1回限り。
