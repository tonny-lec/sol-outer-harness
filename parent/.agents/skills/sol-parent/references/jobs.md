# 作業契約と実行手順

`sol` は確認済みのハーネスの絶対パス、CASE は案件 ID、P はこの親セッションだけの識別子。すべての親の更新で `--by P --at N` を付ける。N は最新の `seq`。応答と `brief` から毎回取得し、競合時は意図・担当・最新判断を読み直す。古い操作を無条件に再送しない。データは安全な標準入力から渡す。対象リポジトリに指示ファイルや入力 JSON を置かない。

## 受付と提案

1. `sol parent list` → `sol parent brief CASE` → `sol parent show CASE intent`。受付が必要なら `sol parent open CASE --by P --repo /absolute/project` に原文を UTF-8 で渡す。既存ディレクトリを指定。実行前に Git ルートが必要。
2. 原文と訂正から受入条件を導き、規約、観察、仮説を区別する。検査の入力と期待出力を実装者の判断から分離する。適用可能なら現状で失敗する例と正常例を確認する。実際のプロジェクトの手順を尊重する。
3. `sol parent validate` へ計画 JSON を渡して構造・上限を確認し、`sol parent plan CASE --by P --at N` に同じ入力を渡す。改訂時は `--reason` も与え、全体を再提出する。旧案は `show CASE draft` で復元できる。条件の削除、緩和や別目的を黙って紛れ込ませない。

最小の読取専用例。

```json
{"objective":"保存不具合の原因を証拠とともに報告","requirements":{"R1":{"criterion":"原因の位置、再現例、修正案を示す","source":"request","ref":"原依頼"}},"steps":[{"id":"trace","strategy":"diagnose","goal":"正常な対照と比較する"}],"limits":{"max_sessions":2,"session_seconds":900}}
```

例はハーネスルートの [小さな変更](../../../../examples/fix.json)、[複数の節目](../../../../examples/milestones.json)、[レビュー](../../../../examples/review.json)。実際の対象に合わせて再構成する。

- 最上位に `scope, non_goals, constraints, reserved, prohibited, escalate, completion` の文字列配列を必要に応じて指定。各要求の `source` は request / answer / rule / observation / judgment / assumption / hypothesis。`ref` は該当箇所。権限はこの欄から発生しない。
- 各作業には一意な `id`、`goal` と `strategy` または `stages`。戦略は research / diagnose / design / review / verify / audit / fix / debug_fix / feature / project / refactor / integrate。数行の修正は fix、不明な障害は diagnose または debug_fix。レビューのみは review、調査・設計のみは design。必要なら [既存の DAG 仕様](../../../../../docs/operations.md) を参照し、任意の `stages`、`needs`、`gate`、`split_from` を使う。並列は読み取りだけ。
- `steps[].needs` は前提作業、`covers` は要求 ID 群、`checks` は検査 ID 群。`optional:true` は追加の読取調査用。最後の作業か `final` で指定した作業はすべての必須作業に依存し、全要求と全検査を扱う。書込みがあれば最後に独立検証が必要。別々の書込みの後は verify で全体を検証する。
- 書込み工程は `writes` に許可パスを列挙する。`protected` に既存の独立検査等を置く。最上位の `checks` は `id, argv, covers` と、変更案件では `expect` が必要。独立の検査は `share:false` で作業者の入力から除ける。パスを隠してもアクセス隔離にはならない。既定は読み取り専用。出力だけの検査やテスト未検出を避ける。
- `limits.max_sessions` は改訂前からの累計。`limits.max_tokens` は報告済み使用量に基づく次回起動の停止目安。`0` は無効。`parallel, repairs, session_seconds, prompt_bytes` は各ジョブ内。`steps[].attempts` は同じ版での委譲と失敗後の再開の合計上限。安易に上限を拡大しない。

## 操作

- 旧版で誤動作を再現できる場合は、書込み作業に `"baseline":[{"check":"検査ID","exit":1,"expect":"特定の失敗を示す文字列"}]` を加える。修正後と同じ読取専用コマンドを変更前に実行し、指定の失敗と判別できる場合だけ先へ進む。[小さな変更](../../../../examples/fix.json) を参照。既に直った場合、別のエラー、検査不良を区別する。
- 現物や実行環境が想定外に変わった場合は再調査し、活動中の仕事を採否または退役させる。同じ原案なら `plan --refresh --reason …` で再照合する。変更のない有効な契約に対して上限を戻す目的で再提案しない。

- `sol parent proposal CASE` で送信先、書込み範囲と副作用を確認。権限が必要な場合に限り `sol human CASE --at N` を人に提示する。利用者に技術的検討を丸投げしない。画面での判断後は `brief` で確認。同じ承認を繰り返さない。
- `ready` から依存関係と調査結果を基に選び、`sol parent dispatch CASE STEP --by P --at N`。必要なメモだけ `--note イベント番号` で渡す。検証とレビューには注入されない。`active` は子ジョブ ID。
- `sol parent run CASE --by P --at N --detach` で監視可能な実行を開始する。必要なら `--once` で一組ずつ進める。停止後の再開は `parent resume`。`sol parent watch CASE --cursor 値 --timeout 60` で変化を待つ。タイムアウト時は `brief` と子の `sol status JOB --quick` を確認。ハートビートと実際に進んだ証拠を区別する。停滞していれば [介入と完了の手順](finish.md) を使う。
