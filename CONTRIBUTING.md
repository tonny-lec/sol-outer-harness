# Sol Outer Harness への貢献

再現例、説明でつまずいた箇所、設計への反例、修正案を歓迎します。日本語でも英語でも構いません。議論では再現した事実と推測を分け、利用者や投稿者への批判を避けて、挙動と根拠に焦点を当ててください。

**脆弱性が疑われる場合は、公開投稿の前に [SECURITY.md](SECURITY.md) を確認してください。** 通常の報告でも、顧客データ、認証情報、実際の DB、会話や診断の全文は添付しないでください。

## どこから始めるか

|目的|入口とあると役立つ情報|
|---|---|
|使い方を確認する|[導入とトラブル対応](docs/installation.md) と [会話例](docs/parent-guide.md)。解決しなければ [既存の Issue](https://github.com/tonny-lec/sol-outer-harness/issues) も確認してください。|
|不具合を報告する|[不具合フォーム](https://github.com/tonny-lec/sol-outer-harness/issues/new?template=bug_report.yml) に、対象の版、最小の操作、期待と実際の結果を記載します。実モデルでの再現は不要です。|
|改善や設計を提案する|[提案フォーム](https://github.com/tonny-lec/sol-outer-harness/issues/new?template=feature_request.yml) に、困っている場面と改善を判断できる例を記載します。実装案がなくても構いません。|
|文書を直す|手順を試した環境、読んだ箇所、どこで期待と食い違ったかがあれば添えてください。|

このリポジトリの [ライセンスは未設定](README.md#問い合わせと利用条件) です。公開できる権利のある内容だけを提案してください。第三者のコード・文書の転用や、利用条件が不明な変更は、提出前に権利関係を確認してください。

## 変更を準備する

1. 対象とする `develop` のコミットを確認し、作業用ブランチを使います。ハーネスは開発対象のリポジトリの外で扱います。ユーザー登録は開発の前提ではありません。
2. 変更する契約と、維持する動作を明確にします。API・スキーマの破壊的変更、依存追加、権限・課金・セキュリティの変更は、影響と代替案を示して事前に合意を得てください。
3. 不具合は修正前の失敗と正常な対照例を確認し、修正後に両方を検査できる回帰テストを残します。説明の変更では、記載したコマンドとリンクを確認します。
4. 関係するファイルだけを明示してステージし、`git diff --cached --check` と `git diff --cached` で内容を確認します。生成物、作業記録、ローカル設定は含めません。フックを無効化しないでください。
5. Pull Request の対象は `develop` です。確認した版、再現結果、実行した検査と未検証の範囲、戻し方を [テンプレート](.github/PULL_REQUEST_TEMPLATE.md) に沿って記載してください。

## 実装を探す

|関心事|最初に読む場所|
|---|---|
|自然言語からの委譲|[親 Skill](parent/.agents/skills/sol-parent/SKILL.md) · [委譲の例](parent/examples/fix.json) · [計画の検証](solharness/parent/contract.py)|
|判断・承認・完了|[判断規則](solharness/parent/policy.py) · [権限](solharness/parent/authority.py) · [完了の査定](solharness/parent/assessment.py)|
|実行と引き継ぎ|[CLI](solharness/cli.py) · [コンテキスト](solharness/context.py) · [実行](solharness/engine.py) · [永続化](solharness/store.py)|
|ユーザー単位の導入|[インストーラ](install.py) · [配布対象](distribution/files.txt) · [導入試験](tests/test_distribution.py)|

`docs/` 以下の文書はインストールされ、配布版 ID に影響します。配布ファイルを追加・改名したら [一覧](distribution/files.txt) と [検証対象](tests/verify_sources.py) が一致することを確認します。リポジトリ用の README、貢献・安全性ガイド、`.github/` は配布一覧に含めません。それらへのリンクを配布文書に置くときは GitHub の URL を使います。

## モデルを使わない検証

POSIX、SQLite を含む Python 3.11 以降、`git init -b` に対応する Git を用意し、信頼できる clone のルートで実行してください。`-B` はソースツリーへのバイトコードの書込みを防ぎます。

```sh
python3 -B tests/verify_sources.py
./sol parent validate --input parent/examples/review.json
./sol parent validate --input parent/examples/fix.json
python3 -B -m unittest discover -s tests -q
```

最初のコマンドは配布対象の構文、例、ローカルリンク、版 ID を検査します。ルートの README や GitHub のフォームは検査対象外なので、変更した場合は相対リンクや YAML の必須項目を別に確認します。通常のテストでは模擬 CLI と一時的な作業先を使います。

進行・引き継ぎ・判断規則を変更したときは、長期実行のシミュレーションと固定例も確認します。

```sh
python3 -B tests/long_run.py
python3 -B tests/parent_long_run.py
python3 -B tests/evaluate_parent.py
```

以下は追加の実行環境が必要な検査です。利用できないものは理由を記録してください。

|コマンド|必要な環境と確認内容|
|---|---|
|`./sol doctor --full`|ローカルの Codex CLI。必要なオプションと同梱モデル一覧を確認|
|`python3 -B tests/offline_codex.py`|実 CLI、OS のサンドボックス、ループバック通信。隔離した HOME と固定応答で CLI 連携を確認|
|`python3 -B tests/operator_surface.py`|実 CLI、Python の Tk とデスクトップ。非表示の画面で導入時の検査、選択・承認・介入を確認|

[検証結果と前提](docs/distribution-verification.md) を参照してください。固定応答で実モデルの判断能力は測れません。実モデルでの実験は、目的・データ送信先・利用枠・費用を確認し、事前に明示的な承認を得た場合に限ります。[評価計画](docs/parent-evaluation.md) に測定方法と限界をまとめています。
