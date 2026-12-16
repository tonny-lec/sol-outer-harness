# 別の実務 PC への配布計画

## 選択と制約

[導入手順](installation.md) の公開リポジトリから、利用者が出所と内容を確認した版を取得し、本体と親 Skill をユーザー単位で導入する。普段のプロジェクトに指示ファイルを配らない。公開版の取得には GitHub の認証を要しない。Codex の保存済み認証、Sol の契約上の利用可否、個別案件の実行許可はそれぞれ独立している。

- clone への直リンクは簡単だが、編集、移動、取得中の中間状態が使用中の版に影響する。許可リストにあるソースを版ごとに複製し、検査した版だけを共通リンクで有効化する。旧版の保持には版数に比例したディスクが要る。
- ユーザー用 Skill ディレクトリを使用する。既存のシェル設定、Codex 設定、ユーザーの AGENTS.md は編集しない。PATH の優先順位と Skill の自動選択を保証できないため、絶対パスと明示呼出しを用意する。
- 単一ユーザーの信頼されたローカル環境が対象。インストーラの並行実行を避け、別の状態ディレクトリを含め稼働中のジョブを止めてから切り替える。ハッシュは内容の同一性を示す。発行者や元のコードの安全性は取得前後の信頼確認が必要。
- [導入機能の試験](distribution-verification.md) は隔離した HOME 内で行う。リモートへの公開、実ユーザーへの登録、ログイン変更、実モデル実験、依存追加、セキュリティ設定の変更は試験に含めない。

## 実装と合格条件

|変更対象|確認すること|
|---|---|
|`install.py`、`distribution/`|標準ライブラリでローカル導入、事前検査、版の一覧、更新、復元、削除。既存項目の衝突や改変、非互換な CLI、実行中の既定 DB を検出した場合は切替前に停止する。|
|`parent/.agents/skills/sol-parent/`、`solharness/context.py`|普段のプロジェクトから Skill の実体と対応する sol を発見する。子から親を再起動させない指示を確認する。|
|`solharness/inspect.py`、`workspace.py`、`cli.py` の共通処理|必要な CLI 機能と状態保存先を既存の実行経路に合わせる。従来の CLI、DB、承認条件を維持する。|
|`tests/test_distribution.py`、`test_context.py`、`offline_codex.py`、`verify_sources.py`|ローカル Git clone、別プロジェクト、インストールの反復、権限外の上書き拒否、復元、削除、記録の再読、実 CLI の Skill 探索、配布物の漏れを検証する。|
|`docs/`|実務 PC の手順、更新前の停止、未確認事項、失敗時の調べ方と再現手順を明記する。|

既存の `sol`、`parent open/plan/brief`、承認時の実行環境照合、状態 DB、親の引継ぎ、実 CLI の固定応答試験を利用する。許可や課金をテスト用に実装から迂回できる分岐は設けない。旧版への復元は検査済みの旧版 ID を明示する。承認や状態 DB は巻き戻さない。導入そのものを取り消す場合は、管理できると照合した登録と版だけを取り除く。

## 検証

短い反復は `python3 -B -m unittest discover -s tests -p 'test_distribution.py' -v` と `python3 -B -m unittest discover -s tests -p 'test_context.py' -v`。最終版では次を行う。

```sh
python3 -B tests/verify_sources.py
python3 -B -m unittest discover -s tests -q
python3 -B tests/long_run.py
python3 -B tests/parent_long_run.py
python3 -B tests/evaluate_parent.py
python3 -B tests/offline_codex.py
python3 -B tests/operator_surface.py
```

実 CLI はループバックの固定応答、Tk は非表示の一時画面を使う。導入試験は実在ユーザーの HOME、認証情報、作業記録を使わない。
