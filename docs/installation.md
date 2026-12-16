# 実務 PC で Sol に開発を任せる

**最初の一度だけ、信頼できる clone の直下で `python3 -I -B install.py` を実行します。** 検査に合格すると、自分のアカウントに `sol` と親 Skill が登録されます。端末のシェル設定、Codex の設定、開発先のリポジトリは編集しません。導入で実モデルが起動することもありません。

[親との会話例](parent-guide.md) ／ [設計上の判断](distribution-plan.md) ／ [モデルなしの検証結果](distribution-verification.md) ／ [配布ファイル一覧](../distribution/files.txt)

## 1　別の PC に持っていく

### 前提

- macOS で検証しました。POSIX、シンボリックリンク、ローカルのファイルシステム、Python 3.11 以降の標準ライブラリと SQLite、`git init -b` に対応する Git、[Codex CLI](https://learn.chatgpt.com/docs/cli) が必要です。Windows ネイティブは対象外です。Linux や WSL ではサンドボックスや GUI を実機で確認してください。
- 実行の承認には Python の Tk と対話できるデスクトップが必要です。画面が使えない場合も、計画と閲覧までは可能です。
- 端末で `python3`、`git`、`codex` が信頼した実行ファイルを指すことを確認します。専用の pip パッケージ、常駐サービス、管理者権限は不要です。インストーラが依存を追加することはありません。

### 取得

配布元は GitHub の非公開リポジトリ [tonny-lec/sol-outer-harness](https://github.com/tonny-lec/sol-outer-harness) です。読取権限のあるアカウントを使い、既存の開発リポジトリの外で実行します。GitHub CLI を使う場合は `gh auth status --hostname github.com` で接続先を確認します。未ログインの場合は利用者自身が [`gh auth login --hostname github.com --web`](https://cli.github.com/manual/gh_auth_login) で認証してください。

```sh
gh repo clone tonny-lec/sol-outer-harness
cd sol-outer-harness
git rev-parse HEAD
git status --porcelain
```

GitHub CLI を使わない場合は、認証済みの Git で最初の一行を `git clone https://github.com/tonny-lec/sol-outer-harness.git` に置き換えられます。通常の取得先は `develop` です。[GitHub CLI の clone 手順](https://cli.github.com/manual/gh_repo_clone) も参照してください。

最後のコマンドの出力が空であることを確認します。特定の配布版を使うときは、信頼できる経路で受け取った完全なコミット ID に `REVISION` を置き換え、`git switch --detach REVISION` を実行します。`git rev-parse HEAD` がその ID と一致することを確認します。署名付きタグを運用する場合は信頼した署名者と `git verify-tag TAG` の結果も確認します。取得先のコードを実行する前に出所を確認してください。インストーラ自身が計算するハッシュだけでは発行者を証明できません。[GitHub の clone 手順](https://docs.github.com/en/repositories/creating-and-managing-repositories/cloning-a-repository) と [署名の確認](https://docs.github.com/en/authentication/managing-commit-signature-verification/about-commit-signature-verification) も参照してください。

HTTPS を使う場合は配布元の HTTPS URL と承認済みの認証手段を使います。トークンやパスワードを URL、コマンド引数、会話、配布物へ入れないでください。非公開 GitHub への読取権限と Codex のログインは別々です。[GitHub の認証方法](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-authentication-to-github)

## 2　導入と確認

```sh
python3 -I -B install.py
```

これで一時環境での検査と登録が完了します。配布側から版の SHA-256 を受け取っている場合は、この一行の末尾に `--expect SHA256` を付け、`SHA256` を64桁の値に置き換えてください。Git のコミット ID と異なる値です。まだ登録したくない場合は `python3 -I -B install.py check` で同じ候補を先に検査できます。

|確認したいこと|信頼済みの clone で行う操作|何が分かるか|
|---|---|---|
|登録状況|`python3 -I -B install.py status`|現在の版、保管版、登録先、PATH、今回の作業記録の保存先|
|導入したコマンドの動作|`python3 -I -B install.py smoke`|一時的なレビュー案件で承認案の送信先と副作用を照合し、承認待ちで停止します。普段の DB には試験案件を入れません。|
|CLI の互換性|`"$HOME/.local/bin/sol" doctor --full`|隔離した HOME で CLI の版、必要な exec と sandbox のオプション、同梱の `gpt-6.2-sol` と `low` を検査します。|
|保存済み認証|`python3 -I -B install.py check --auth`|明示したときだけ [`codex login status`](https://learn.chatgpt.com/docs/cli/reference) の終了値を調べます。認証情報や生の出力を表示しません。|
|ローカルの画面|`python3 -I -B install.py check --ui`|非表示の Tk ウィンドウを作成して破棄します。人の判断や承認を記録しません。|

`check --auth --ui` も使えます。`check` は現在の clone、`smoke` は導入済みの版が対象です。`--json` を付けると親エージェントも結果を読めます。成功時は終了値 0、検査や登録での通常の拒否は 2 です。`smoke` の `review_proposal` は承認が必要な地点まで正常に進んだことを表します。

### ログインと Sol の利用可否

必要なら利用者自身が [Codex のログイン手順](https://learn.chatgpt.com/docs/auth?surface=cli) に従って `codex login` を行います。実行子には環境変数の API キーを渡しません。CLI が同じユーザーの HOME と CODEX_HOME から利用できる認証が必要です。認証ファイルを別 PC からコピーしないでください。

**同梱カタログへの掲載と保存済み認証が確認できても、Sol の利用権・残枠・接続は未確認です。** 組織管理者のモデル制限、契約、データの送信可否、利用上限を確認します。実行の可否を実証する段階では、個別の事前承認を得てから、機密情報のない使い捨ての Git プロジェクトで、読取り1工程、1セッション、短い時間上限の試験を行います。送信先・モデル・利用量・結果を確認し、拒否や別モデルへの切替があれば止めます。この手順の導入試験はそこまで進みません。

## 3　普段の開発先から依頼する

開発先で新しい Codex セッションを開きます。初回は Skill 一覧から「Sol 開発委任」を選ぶか、チャットで `$sol-parent` を付けると対象が明確になります。以下は **Codex への会話例** です。

> $sol-parent この集計の不具合を調べて、修正まで進めてください。公開はしないでください。

> Sol にこの変更のレビューを任せてください。修正はまだ不要です。

> 前の親が進めていた集計の修正を引き継いでください。残った判断だけ教えてください。

親は対象の指示と既存案件を確認し、計画を組み、必要な承認だけを提示します。実行の確認画面で利用範囲を確認するのは人の役割です。導入・ログイン・質問への回答は実行許可を発行しません。通常の会話をすべて自動で委譲する設定は追加しません。選択に迷う場合は明示呼出しを使ってください。[Codex の Skill 探索規則](https://learn.chatgpt.com/docs/build-skills) により、説明が最初の一覧から省かれる場合や、複数の同名 Skill が表示される場合があります。

### 何がどこに置かれるか

|場所|役割|
|---|---|
|`~/.local/bin/sol`|有効な版へのリンク。CLI を PATH に追加しなくても親は Skill の実体から対応する版を解決できます。|
|`~/.agents/skills/sol-parent`|ユーザー用の [親 Skill](../parent/.agents/skills/sol-parent/SKILL.md) へのリンク。適用先はそのユーザーの各プロジェクトです。|
|`~/.local/share/sol-outer-harness/`|管理用の印、`current`、`releases/版ID`。検査用コード・手順・例も版に含まれます。clone の移動や編集で稼働版は変わりません。|
|`~/.local/state/sol-outer/work.sqlite3`|通常の作業記録。実際に案件を管理するときに作成します。登録と別に保持します。|

作業記録の場所は `sol --home DIR`、`SOL_HOME`、`$XDG_STATE_HOME/sol-outer`、上記の既定の順で決まります。Git 外の本人専用の場所を選び、親の交代時も同じ場所を使います。通常のディレクトリは 0700、DB は 0600 です。記録には原依頼や調査結果が含まれます。GitHub に含めたり、共有ドライブで複数 PC から同時に開いたりしないでください。**clone で別 PC に作業履歴は移りません。**

親のサンドボックスが外部の記録先への書込みを制限する場合は、何にアクセスするかを確認してからホストの許可手順を使います。CLI で継続的な作業が必要なら、記録用ディレクトリを用意し、明示的に許されたセッションでだけ [`--add-dir`](https://learn.chatgpt.com/docs/cli/reference) にそのディレクトリを指定する選択肢があります。承認情報を含む全案件の DB に直接書ける権限を与えるため、信頼できる親に限ります。HOME 全体への許可やサンドボックスの無効化は必要ありません。同一 OS ユーザーの信頼境界は [親連携の設計](parent-design.md) を参照してください。

## 4　再実行、更新、旧版への復元

同じ版で導入を繰り返しても重複登録されません。管理ファイルが正常でリンクだけが欠けている場合は、同じコマンドで不足を補います。別の版への変更は `update` が必要です。

1. 親に「更新するので作業を停止し、未処理の変更と検査結果を残してください」と伝えます。`status` の稼働版 ID を控え、別の `--home` や別環境で動くジョブも含め、実行が止まったことを確認します。インストーラを同時に複数起動しないでください。
2. 元の clone で `git status --porcelain` を確認します。変更があれば消さずに調べ、必要なら別の新しい clone を使います。`NEW_REVISION` は信頼できる経路で入手した新しい完全なコミット ID に置き換えます。

```sh
git fetch origin
git switch --detach NEW_REVISION
git rev-parse HEAD
git status --porcelain
```

3. 新しい配布元と差分を確認後、同じ clone で実行します。新しい版のハッシュを受け取っている場合は `update` に `--expect SHA256` を追加します。

```sh
python3 -I -B install.py update --dry-run
python3 -I -B install.py update
python3 -I -B install.py smoke
```

4. 新しい親セッションから同じ案件を引き継ぎ、現物と承認を再確認します。実行コードや CLI の変更により `stale` になった場合、親が状況を精算し、必要なら根拠付きの `plan --refresh` で改訂します。再承認の必要性は現在の範囲で判定します。

旧版は `status` に表示されます。戻す場合は `OLD_ID` を戻したい64桁の版 ID に置き換えます。対象の版が信頼でき、現在の DB と互換であることを確認してください。

```sh
python3 -I -B install.py status
python3 -I -B install.py rollback OLD_ID
python3 -I -B install.py smoke
```

切り替わるのはハーネス本体と親 Skill の参照です。対象のソース、Codex 自体、作業記録、承認や費用の履歴は巻き戻しません。自動的に再実行もしません。保存版は削除時まで残ります。更新をやり直す場合は、使用する clone の版をもう一度確認します。

## 5　削除

全案件の停止を確認し、信頼する clone から実行します。clone が手元になければ、内容を確認の上、`install.py` の代わりに `"$HOME/.local/share/sol-outer-harness/current/install.py"` を指定できます。

```sh
python3 -I -B install.py uninstall --dry-run
python3 -I -B install.py uninstall
```

登録した2個のリンクと照合できた保管版を取り除きます。**作業記録、開発プロジェクト、元の clone、Codex、ログイン、シェル設定と共用の親ディレクトリは残ります。** 再導入後は同じ状態ディレクトリを指定すれば案件を再読できます。削除後は既に開いた Codex セッションも切り替えてください。コマンドや Skill が置き換わった場合、保管版にファイルを追加した場合、管理用の印が不正な場合は自動削除を拒否します。

## 困ったとき

|症状|対処|
|---|---|
|`git clone` が拒否される|非公開リポジトリの所在、アクセス権、組織の SSO、許可済みの SSH または HTTPS 認証を確認します。Sol のログインは GitHub の権限に影響しません。|
|`sol` が見つからない、別の実行ファイルが出る|`command -v sol` と `status` を比較します。まず `"$HOME/.local/bin/sol" doctor --full` を使います。意図的に優先するときだけ現在のシェルで `export PATH="$HOME/.local/bin:$PATH"` を使えます。別の同名コマンドに注意してください。|
|既存の登録と衝突する|`~/.local/bin/sol`、`~/.agents/skills/sol-parent`、`$CODEX_HOME/skills/sol-parent`、`~/.codex/skills/sol-parent` と保管先を確認します。由来不明のリンクを消したり、所有者や権限を一括で変えたりしないでください。|
|Skill が表示されない|`status` と `smoke` を確認してセッションを開き直し、必要なら Codex を再起動します。別ユーザー、別 HOME、無効化設定、同名 Skill、一覧の上限と管理ポリシーを確認します。許可のある場合は clone の `parent/` を起点にする [従来の入口](../parent/AGENTS.md) も使えます。|
|CLI の互換性検査で停止|`codex --version` と `./sol doctor --full` を確認します。確認済みの CLI は 0.177.4 です。インストーラは版番号だけで合否を決めません。新しい CLI は [実 CLI の固定応答試験](distribution-verification.md) でも確認してください。モデル名や effort を別の値に変えて通さないでください。|
|認証検査に失敗、または実際の実行が拒否される|同じ OS ユーザー・HOME・CODEX_HOME であること、保存済みログイン、組織の制限、利用上限を確認します。秘密や未加工の診断は貼り付けません。|
|GUI やプロセスが起動できない|デスクトップのローカル端末で `check --ui`、ホストの許可、対象の信頼設定、サンドボックスの実行可否を確認します。画面が出なければ許可は成立しません。親の自己承認による代用はできません。|
|稼働中・復旧待ち、書込み中、DB 形式の警告|同じ保存先で親に状況を確認させ、[中断・復旧の手順](../parent/.agents/skills/sol-parent/references/finish.md) に従います。インストーラは標準の SQLite ロールバック形式を想定します。WAL への変更やジャーナル、所有者情報を勝手に消さないでください。|
|更新・削除が予期せず中断した|`status` で現在の版と登録を再照合します。管理版と同じ版の再実行で不足リンクを復元できます。`~/.local/share` に `.sol-setup-*` や `sol-uninstall-*/retired` が残っていたら、内容を確かめて退避し、再導入前に元の版と照合してください。|
|変更したはずのない版が改変扱いになる|保管版内の出力、追加ファイルや権限の変化を調べます。試験は clone 側で `python3 -B` を使います。管理領域や DB の一括削除は避けます。|

## 配布担当者向け

本体とこの文書を含む [一覧](../distribution/files.txt) だけが配布対象です。承認された配布時に、ファイル内容・実行ビット・隠しディレクトリ `parent/.agents` を含めてレビューしてください。`python3 -B tests/verify_sources.py` が出す `deliverable_sha256` が版 ID です。配布元を用意する際は非公開の権限、組織ポリシー、保護ブランチのレビュー、公開先と版の個別承認を守ります。配布時には URL、固定したコミット ID、版 ID とこの手順を渡します。認証情報や実際の `work.sqlite3` を Git に含めません。
