# 介入、独立した検証と引継ぎ

## 読み方と引継ぎ

`sol parent brief CASE` を起点に `parent show CASE intent|milestones|questions|memory|grant|done|draft|plan` の必要な節だけを読む。`memory` と `questions`、`parent history CASE`、`parent list` は `--after` と `--limit` でページを送る。`parent event CASE N` は判断や証拠の詳細。`grant` と `done` は履歴なので、今有効かは必ず `brief` で照合する。

親が交代したら対象、原依頼、変更点、現在の承認範囲、未解決の反例、最新の検査と担当を確認する。`parent take CASE --by 新ID --at N` で引き継ぐ。実行中の仕事は重複起動しない。子の状況は `sol events JOB`、`sol records JOB --query 語`、`sol attempt JOB 番号`、`sol artifact JOB 番号 パス` で絞る。

## 介入

人が作業全体の一時停止を求めたら `parent hold CASE --by P --at N` と理由を使う。明示的に再開を依頼されたときだけ `parent proceed CASE --by P --at N` と理由で解除し、状況を読み直す。画面で人が停止した案件は、同じ `human --intervene` 画面で人が解除するまで再開できない。解除だけではモデルを起動しない。技術的な一時停止である `pause` とは区別する。

- 更新コマンドには `--by P --at N`。`parent pause CASE` は一時停止、`stop` は今回の作業を中止、`withdraw` は依頼全体の撤回。標準入力例は `{"reason":"利用者の中止要求"}`。`amend` は `{"request":"改訂後の依頼全体","reason":"新しい制約"}` で旧権限を失効させる。親が不在でも `sol human CASE --at N --intervene` で人が停止を要求できる。停止を確認し、部分的な変更を調べる。自動で消さない。
- 死亡した実行者の復旧時は `sol status JOB` と現物を確認し `parent recover CASE --by P --at N --observed 指紋`。生存中なら復旧を強行しない。
- 検査やレビューが失敗したら反例、検査の欠陥、要件の誤解を区別する。失敗の原因が解消され、`brief` が再試行可能と示す場合だけ再開。同じ失敗を反復しない。`parent assess CASE` に `{"verdict":"reject","reason":"具体的な反例"}` を渡すと再委譲が可能な場合がある。権限や条件の変更が必要なときは `replan`、中断したジョブの精算は `abandon`。新しい版でやり直すなら改訂理由を明記する。

## 完了の検討

要求単位の照合には `sol parent trace CASE 要求ID`、これまでの消費と介入回数には `sol parent metrics CASE` を使う。補助検査の有無により試行番号は変わる。変更前の再現と修正後の合格を混同しない。

1. `sol result JOB` で現在の対象、試行、要求ごとの証拠を確認する。変更案件は `--require-verified` も通す。受入条件が依頼の目的に対応し、既存制約を落としていないかを原典から照合する。
2. 実装者の主張を前提にせず、差分・呼出元・再現例・正常例・失敗すべき変種・検査の検出条件を確認する。小さな局所変更なら親も直接検証する。共有の誤解が疑われる場合は別の原典や独立した保留例を使い、必要なら別の読取工程に委譲する。検査の欠陥は `record` の counterexample で旧承認を失効させる。
3. 追加検査による期待利益、所要時間、費用、回帰リスクを比較する。必須の根拠が欠けたまま打ち切る場合は未完了。試行番号や結果を創作しない。

`sol parent assess CASE --by P --at N` の入力例。各要求に `acceptance` の対応する検証試行番号を使う。検査がある要求には対応する検査番号と負例・正常例も要る。

```json
{"verdict":"accept","reason":"境界と既存呼出元を点検し、追加の表示検査は今回の変更に関係しない","criteria":{"R1":{"attempt":2,"check":3,"source":"ledger.py:3 と返金の仕様","observation":"単独の返金と複数行で純額を照合","negative":"負数を捨てる旧実装は 14 になる","control":"正数のみの合計は 12 のまま"}},"intent":"返金が純額に反映される","constraints":"公開シグネチャは同じ","risks":[],"regression":"ゼロ、空、正数を確認","test_quality":"旧実装で失敗、修正後に同一入力で合格","ready_to_release":false}
```

検証工程のない調査・レビューでは `attempt` に最新の報告を使い、`regression, test_quality` は省く。検査のない要求なら `check, negative, control` も省く。`ready_to_release` は最終作業だけ。報告のみなら false。レビュー限定で `review_findings` があれば、指摘を `risks` と利用者への報告に残す。指摘の解消や検査の合格を主張しない。途中の作業は次の `brief` に進む。

`sol parent brief CASE --require-complete` が現在の対象で成功してから報告する。報告の完了と、発見された問題の解消は別。承認済みの実行範囲に外部公開は含まれない。
