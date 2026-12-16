# Sol Outer Harness

**Codex に開発を依頼し、途中で親セッションが交代しても、目的・判断・検証結果を引き継げるようにするローカルの開発基盤です。** 親の Codex が工程を選び、GPT-6.2 Sol（`gpt-6.2-sol`、推論強度 `low`）が工程ごとに新しい `codex exec` セッションで作業します。

[導入と更新](docs/installation.md) · [会話例](docs/parent-guide.md) · [仕組み](docs/parent-design.md) · [検証結果](docs/distribution-verification.md) · [安全な利用と報告](SECURITY.md) · [貢献方法](CONTRIBUTING.md) · [利用条件](#問い合わせと利用条件)

> 返金すると合計が合いません。原因を調べて直してください。通常の売上集計は維持してください。公開は不要です。

この依頼なら、親は既存の仕様を調べ、修正範囲と合否の条件を決めます。たとえば `[12, -5, 2]` が `14` になる問題を再現し、修正後は `9`、従来どおり `[4, 8]` は `12` と確認します。別のセッションが修正を検証し、親が検査内容と現物を見て完了を判断します。検証後に対象コードが変われば、ハーネスが以前の証拠を古いものとして扱います。

## まず、モデルを使わずに試す

POSIX 環境と Git、SQLite を含む Python 3.11 以降を使います。開発対象のリポジトリの外で取得し、実行前に取得元と版を確認してください。公開リポジトリの取得に GitHub へのログインは不要です。

```sh
git clone https://github.com/tonny-lec/sol-outer-harness.git
cd sol-outer-harness
git rev-parse HEAD
```

```sh
./sol parent validate --input parent/examples/review.json
./sol parent validate --input parent/examples/fix.json
```

この 2 つのコマンドは同梱された計画を検査します。Codex CLI、アカウント、対象プロジェクトは不要です。登録、作業 DB の作成、例に含まれる検査コマンドの実行も行いません。

|入力|結果の `kind`|`required_sessions` が示す最小構成|
|---|---|---|
|[レビューのみ](parent/examples/review.json)|`report`|1 回。変更を加えず、確認したリスクを報告|
|[返金の修正](parent/examples/fix.json)|`change`|2 回。修正と独立検証を分離|

この数は計画上の下限です。実行回数の上限は `limits.max_sessions` で別に指定します。

## 普段のプロジェクトで使う

[対応環境と導入手順](docs/installation.md) を確認し、信頼できる clone の直下で実行します。導入には対応する Codex CLI が必要です。実行承認の画面には Python の Tk とローカルのデスクトップを使います。

```sh
python3 -I -B install.py check
python3 -I -B install.py
python3 -I -B install.py smoke
```

1. `check` が配布ファイルと CLI の互換性を確認します。
2. 引数なしの実行で、利用中の OS ユーザーに `~/.local/bin/sol` と `~/.agents/skills/sol-parent` を登録します。シェルや Codex の設定、開発先のファイルは編集しません。
3. `smoke` で「一時案件は承認待ちで停止しました」と表示されれば成功です。`smoke --json` では `"smoke": "review_proposal"` が目印です。ここまで実モデルを呼びません。

次に、普段の開発先で新しい Codex セッションを開きます。初回はチャットで `$sol-parent` を明示すると、使う Skill を指定できます。

> $sol-parent この変更をレビューしてください。呼出元への影響を調べ、修正はせずに報告してください。

> 前の親が進めていた返金の修正を引き継いでください。最後の検証から何が変わったか教えてください。

**実際の委譲には、Codex の認証、Sol の利用権、送信する情報と利用枠への明示的な承認が必要です。** `python3 -I -B install.py check --auth --ui` で保存済みログインと画面を確認できます。契約上の利用可否や残枠は別途確認してください。更新や削除は [導入手順](docs/installation.md) に従います。

## 判断と記録の分担

|担当|役割|
|---|---|
|人間|目的・優先順位・許容リスク・予算を決め、必要な範囲を承認する|
|親エージェント|原文と仕様を照合し、技術判断、分割、委譲、軌道修正、完了判定を担う|
|Sol|工程内で調査、設計、実装、テスト、レビュー、反証を行う|
|ハーネス|承認した版と範囲、依存関係、実行上限、証拠の鮮度を照合し、履歴を残す|

- **引き継ぎ**　記録の既定は `~/.local/state/sol-outer/work.sqlite3` です。同じ保存先を使う親が原依頼・訂正・未解決事項を復元できます。別 PC への clone で履歴は移りません。
- **介入**　調査だけに絞る、途中で止める、目的を訂正する、撤回するといった指示を会話で伝えられます。質問への回答、判断の委任、実行の承認は別々に扱います。公開やマージには個別の権限が必要です。
- **信頼の境界**　同じ OS ユーザーで任意のコードを実行できる相手は、ローカルの記録も変更できます。信頼できるプロジェクトとツールで使い、送信できない情報を作業に含めないでください。

## ドキュメント

|目的|読むもの|
|---|---|
|導入、動作確認、トラブル対応|[実務 PC の手順](docs/installation.md) · [配布の設計](docs/distribution-plan.md)|
|依頼、介入、再開|[自然言語での利用例](docs/parent-guide.md) · [親 Skill](parent/.agents/skills/sol-parent/SKILL.md) · [単一ジョブの CLI](docs/operations.md)|
|設計判断をたどる|[実行基盤](docs/design.md) · [親の判断と権限](docs/parent-design.md) · [技術調査](docs/research.md) · [親連携の調査](docs/parent-research.md)|
|根拠と限界を確認する|[配布版の試験](docs/distribution-verification.md) · [実行基盤の評価計画](docs/evaluation.md) · [親の評価計画](docs/parent-evaluation.md)|

確認環境は macOS arm64、Python 3.13、Codex CLI 0.177.4 です。固定応答で実 CLI と連携する試験を含みます。実モデルによる開発成功率、自然文だけでの Skill 選択率、他の OS での動作は未評価です。

## 問い合わせと利用条件

通常の不具合や改善案は [Issue](https://github.com/tonny-lec/sol-outer-harness/issues/new/choose) へ。変更を提案する場合は [貢献ガイド](CONTRIBUTING.md) をご覧ください。脆弱性の詳細や作業記録は公開せず、[安全な報告手順](SECURITY.md) を確認してください。

**公開リポジトリです。ライセンスは未設定です。** ソースの閲覧・取得や GitHub 上のフォークが可能です。プロジェクトから、コードや文書の利用・改変・再配布に関する包括的な許諾は付与していません。適用法と [GitHub 利用規約](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service) の範囲を超える利用は、事前に権利者へ確認してください。[GitHub のライセンス説明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository) も参照できます。
