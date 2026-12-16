# 判断と質問

以下では `sol` は確認済みのハーネスの実行ファイル。書込みには末尾に `--by 親ID --at 現在のseq` を付ける。CLI へのデータは標準入力から渡す。利用者が入力する必要はない。

## 迷うときの確認

`sol parent decide` は分類を検算する。実行許可を発行しない。例は次の通り。

```json
{"action":"technical","intent":"derived","authority":"within","knowledge":"discoverable","impacts":["local"],"reversible":true,"verifiable":true,"delay":"medium","attention":"high"}
```

- `intent` は derived / unclear / changes。`authority` は within / unknown / outside / forbidden。`knowledge` は known / discoverable / uncertain / preference。`impacts` は local / wide / product / preference / priority / compatibility / operations / privacy / security / risk / external / money / lock_in / rights / reserved のリスト。延期と質問のコストは low / medium / high。
- 通常の `action` は inspect / technical / local_change / prioritize / verify。例外はハーネスの `solharness/parent/policy.py` の DENIED と APPROVAL を照合する。既知の承認対象を ordinary な技術判断に言い換えない。
- `investigate` なら該当仕様、関連実装・呼出元、既決事項、一次資料を確認。`decide` なら技術的判断を行う。`assume` は仮定を明記し、局所的・可逆な部分まで。`defer` は独立部分を先に進める。`ask` は質問を準備。`approval` は操作の正確な承認範囲を照合し、不足時は実行を控える。`deny` は禁止。判断が複合する場合は価値の選択と権限の拡張を別件として判定する。

`sol parent record CASE` で重要な判断だけを残す。例は `{"kind":"assumption","text":"空欄の扱いは現行を維持","source":"assumption","ref":"parser.py:52","revisit":"要件に空欄許可が見つかったら入力設計に戻る"}`。種別は finding / decision / risk / assumption / hypothesis / progress / correction / counterexample / dependency / unknown。訂正は `supersedes` に古いメモのイベント番号。要件を覆す反例は `counterexample` とし、旧承認と完了が失効する。新制約・目的変更は必ず `amend`。

## 相談が必要な場合

`sol parent ask CASE` に関連する質問を最大8件の配列で渡す。`blocks` には影響する作業 ID を列挙する。下流も止まる。先に計画案があればその ID に合わせる。各根拠は実際の確認結果か、適用されない理由を書き、未確認を埋め合わせない。

```json
[{"id":"retention","blocks":["export"],"subject":"削除後の履歴を表示しますか","why":"保存期間は製品側の選択です","delay_effect":"履歴表示だけ保留できます","decision":{"action":"technical","intent":"derived","authority":"within","knowledge":"preference","impacts":["product"],"reversible":true,"verifiable":true,"delay":"medium","attention":"medium"},"checked":{"spec":"表示条件は未規定","code":"view.ts と一覧の呼出元で非表示","history":"決定なし","primary":"既存の表示仕様を確認","probe":"削除済み行で現行を再現"},"options":[{"choice":"現状のまま非表示","impact":"既存画面と統一"},{"choice":"削除済みとして表示","impact":"表示仕様の追加が必要"}],"recommend":0,"reason":"現在の一覧とそろう"}]
```

利用者には短い自然文で相談する。通常の回答は `parent reply CASE` と `{"id":"retention","answer":"非表示","ref":"今回の回答"}` で出所を記録する。これは親による転記。明示的に留保された選択には `impacts` に `reserved` を含め、`sol human CASE --at N --question retention` で人が選ぶ。人が画面でこの選択を任せた場合だけ `parent choose CASE` と `{"id":"retention","index":0,"reason":"一覧と統一"}` で候補を選択できる。番号は 0 始まり。どの回答も実行条件を変えない。承認された内容が変われば旧条件で進めず `amend` する。
