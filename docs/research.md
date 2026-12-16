# 技術調査と採否

調査日 2026-12-16。判断の単位は、同じ Sol / low と同じ権限で一件の仕事を正しく終え、第三者が引き継げるかどうかとした。[設計](design.md)・[再現手順](verification.md)・[効果測定案](evaluation.md)に続く。

## 結論と根拠の強さ

- **実機で確認**したのは実行経路と制御の振る舞い。インストール済み CLI と、認証を持たない一時環境のループバック応答を使った。実際のモデルによる推論は 0 回。低い effort での品質改善、費用対効果、到達可能な作業時間は未計測。
- **一次資料で確認**したのはモデルの公称仕様、CLI のフラグ・設定、公開コードの制御分岐。配布カタログ、実際のアカウントで配信される設定、契約・組織ポリシーには差があり得る。
- **他の系で得られた結果**は候補を絞る材料とした。モデル、課題、予算、採点法が違う実験の差を、このハーネスの改善率として扱わない。特に新しい arXiv 論文は投稿版の報告であり、結果は追試していない。
- **設計上の仮説**は、工程間の引継ぎを小さくし、最新の負例と作業場所を結びつけることで、再調査と誤完了の合計コストを下げられるというもの。単発修正では起動回数の増加が上回る可能性がある。初期値は将来の比較対象とする。

## 1. GPT-6.2 Sol / low

|調べた面|判明したこと|設計への反映|
|---|---|---|
|公開モデル仕様|[モデルページ](https://developers.openai.com/api/docs/models/gpt-6.2-sol)はテキスト・画像入力、テキスト出力、知識の基準日 2026-06-01、合計 1,050,000、入力上限 922,000、出力上限 128,000 トークンを掲げる。[モデル一覧](https://developers.openai.com/api/docs/models)で low が選択可能。none は対象外。|ID と effort を毎回明示。新しい API やコードは現行の一次資料や実際のツールで確認させる。長い上限を埋めることを目標にしない。|
|Codex の配布情報|手元の `codex debug models --bundled` で Sol の既定 effort は low、`context_window` 500,000、`max_context_window` 872,000、`effective_context_window_percent` 95、`truncation_policy` は tokens / 10,000。後者は出力全体の上限とは別の設定。[同版のカタログ](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/models-manager/models.json)も確認。|CLI の設定値を実効残量に換算しない。外側で測るのは投入テキストの UTF-8 長と終了時の usage。ツールの大出力はファイル名・対象範囲・再現手段から部分取得する。|
|委譲と推論|配布カタログに `multi_agent_reasoning_effort: xhigh` がある。特定タスクで必ず xhigh が使われる証明にはならない。[設定仕様](https://learn.chatgpt.com/docs/config-file/config-reference)には `agents.enabled`、明示的な effort、別の新規スレッド既定値がある。|委譲は外側の別プロセスに限定。対象の全工程に low を渡す。通知されたモデル変更や予期しない内部委譲は結果を不採用にする。サーバー内部の実モデルを独立に証明するものではない。|
|能力評価|[モデル選択ガイド](https://developers.openai.com/api/docs/guides/model-selection)は既存コードの修正例に Sol / medium を挙げる。[公開発表](https://openai.com/index/introducing-gpt-6-2-astra-sol/)にも別モデルや別条件の結果が混在する。本条件の長期成功率はこれらから決められない。|対象は low を維持。難所では曖昧さを解消し、再現例や実行可能な判定を与え、必要なときだけ独立した工程を設ける。低 effort に特有の弱点と断言しない。|
|履歴と費用|[GPT-6.2 ガイド](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-6.2-astra)は途中履歴の書き換えによる reasoning item の喪失と、完了条件・介入条件の明示を説明する。[モデルページ](https://developers.openai.com/api/docs/models/gpt-6.2-sol)には長い API 入力の料金境界もある。|工程内でツール履歴を外側から書き換えない。工程間は要求と成果を再構成する。キャッシュ再利用を保証せず、CLI のプランと API 課金を混同しない。|

## 2. Codex CLI と codex exec

2026-12-15 公開の [0.178.0 変更履歴](https://github.com/openai/codex/releases/tag/rust-v0.178.0)には、対象アカウントでの新規スレッド既定モデル変更と JSONL の拡張がある。手元は [0.177.4](https://github.com/openai/codex/releases/tag/rust-v0.177.4)。両タグの `models.json` は同一の Git blob。0.178.0 はソース照合と合成イベント試験まで。最新版で動作済みとは扱わない。

|一次資料・実装|確認した契約|採否|
|---|---|---|
|[非対話モード](https://learn.chatgpt.com/docs/non-interactive-mode)、[オプション](https://learn.chatgpt.com/docs/developer-commands?surface=cli)、[stdin 試験](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/tests/suite/prompt_stdin.rs)|標準入力、JSONL、最終応答ファイル、スキーマ指定が使える。通常の進捗表示と構造化出力の経路が異なる。|プロンプトは標準入力。JSONL は増分処理し、最終ファイルと照合。引数に要求本文を載せない。|
|[exec 実装 L326–375](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/src/lib.rs#L326-L375)、[新版](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/exec/src/lib.rs#L330-L375)|`--worktree` と `--ephemeral` は競合。`exec review` は出力スキーマ非対応。実機でも両方を再現。|既存の作業場所を `--cd` で指定。レビューも通常の新規 exec に読み取り権限・独立した課題・スキーマを付与。|
|[永続化のテスト](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/tests/suite/ephemeral.rs)、[メモリ設定](https://learn.chatgpt.com/docs/config-file/config-reference)|ephemeral の効果はセッション記録に関するもの。信頼設定やアプリの全保存領域の消去を意味しない。|毎回新規起動。メモリ注入・生成を要求せず、`resume` や最新スレッド検索に依存しない。資格情報、CLI 自身の診断、サービス側の保持は別境界。|
|[出力スキーマ試験](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/tests/suite/output_schema.rs)、[ファイルの事前確保](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/src/lib.rs#L1125-L1133)、[終了処理](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/src/lib.rs#L1715-L1727)|スキーマは要求に付加される。途中終了・出力切断時は最終ファイルが完成しない場合がある。|毎試行専用の出力先を使い、終了値・一つの完了ターン・最終文の一致・構造・要求 ID を別々に検証。ファイルがあるだけでは不合格。|
|[旧版 JSONL](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/src/event_processor_with_jsonl_output.rs#L481-L605)、[新版 JSONL](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/exec/src/event_processor_with_jsonl_output.rs#L591-L750)、[項目型](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/exec/src/exec_events.rs#L114-L155)|非致命の警告も、モデル変更も error 型の item になり得る。新版では警告の severity、tool_call、hook_prompt、sub_agent_activity 等が加わる。usage の累計処理にも差がある。|モデル変更と内部委譲は停止。警告と一般 item は種類別に集計。トップレベルのエラーや曖昧な終了は保守的に失敗扱い。異なる版の usage を無条件に比較しない。|
|[承認と安全](https://learn.chatgpt.com/docs/agent-approvals-security)、[MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)、[設定](https://learn.chatgpt.com/docs/config-file/config-reference)|ローカル shell の sandbox、承認ポリシー、信頼済みプロジェクトの拡張は別々の境界。MCP サーバーは sandbox の外で動き得る。`--trust` は永続的。|信頼登録、フック迂回、全面アクセス、暗黙の権限追加を行わない。事前に審査した環境でのみ有効化。非対話の `approval_policy="never"` は昇格を求めない設定。人間による承認は外側に置く。|

0.177.4 の `exec --help` は `-c` を非推奨とする一方、effort を指定する専用フラグはない。`codex exec --ask-for-approval ...` はこの位置では受理されない。実機で固定応答を使って有効性を確認した TOML 上書きを一か所に集約した。将来の CLI 変更時は版の固定、公式設定、ローカル試験の順で再確認する。

## 3. Harness Engineering

[OpenAI の開発事例](https://openai.com/index/harness-engineering/)には、巨大な指示ファイルの保守に失敗し、入口を小さくした経緯と、作業場所別のアプリ・観測手段がある。[長期開発の事例](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)は一度に全部を実装しようとすること、未検証の完了、次回起動時の状況復元を課題にした。**採用**するのは短い案内、実行環境の再利用、成果と判定の分離。作業ログを対象リポジトリのルートに作る運用は、外側の記録が必要という今回の条件に合わない。

[11 実装のソース調査](https://arxiv.org/abs/2609.00006)は制御、ツール、文脈、権限等を横断して比較する。設計の抜けを探す観点として使う。採用数は優位性を証明しない。[Beyond the Model](https://arxiv.org/abs/2609.32459)は、課題とモデルで構成要素の効果が変わり、一般的な圧縮や委譲が逆効果になる条件を報告する。[HarnessTax](https://arxiv.org/abs/2612.05657)は成功率より費用に大きい差が出た条件を報告する。前者には別のモデル系列、後者には別のツール構成が含まれる。このため工程数を増やす判断は成功率、誤合格率、所要時間、総使用量の組で行う。

## 4. Context Engineering

|候補|根拠と限界|判断|
|---|---|---|
|全履歴・長い固定説明|[Lost in the Middle](https://arxiv.org/abs/2307.03172)は QA とキー取得で位置依存を示した。Sol のコード編集で同じ曲線になる保証はない。[リポジトリ指示の比較](https://arxiv.org/abs/2602.11988)では大量の説明の費用増と一貫しない改善が報告された。|既存指示を守り、自動生成した巨大な説明を常時追加しない。目的・制約・判定基準を必須とし、既知の無関係な履歴を入れない。|
|要約モデル・再帰的圧縮|[The Complexity Trap](https://arxiv.org/abs/2508.21433)では一部のコード修正条件で古い観測を省く方式が要約に匹敵した。観測の省略による重要情報の消失は依然起こり得る。|モデルを追加で呼ぶ再要約を保留。工程で構造化した出所付き記録を保存し、入口と詳細に分ける。検証結果や制約を黙って短縮しない。|
|選択・逐次開示・必要時取得|[文脈設計の実務知見](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)、[Skills の読み込み](https://learn.chatgpt.com/docs/build-skills)、[Aider の repo map](https://aider.chat/docs/repomap.html)は、索引から周辺情報に進む方法を示す。検索には時間と取りこぼしがある。|祖先工程・版・鮮度・直接依存による決定的な選択を先行。原資料は現物から検索し、長い記録は工程ごとの JSONL で取得。シンボル索引、言語サーバー、埋め込みは検索失敗を測ってから選ぶ。|
|完全な独立と共有|[長期アプリ開発](https://www.anthropic.com/research/harness-design-long-running-apps)では計画・生成・評価の分離に効果があった一方、担当切替コストと評価者の甘さも報告された。|レビューと検証には先行者の判断を渡さない。現物、要求、変更箇所の手掛かりは共有。再調査の時間を含めて測る。|

## 5. Agentic Software Engineering

[SWE-agent](https://arxiv.org/abs/2405.15793) はコード探索・編集・試験を行うインターフェースの影響を調べた。[Agentless](https://arxiv.org/abs/2407.01489) では場所の特定、修正、検証の三段階でも当時の一部ベンチマークで有効だった。両者の成績の直接比較は避ける。課題も時期も異なる。

このプロジェクトでは CLI が持つエディタ、shell、画像理解と、現物を見る自由を残す。調べるファイルや思考手順の列挙を必須にしない。要求 ID、観察、出所、判定、次の意思決定だけを外側の契約にする。未知のコードベースでは `research` で入口・呼出元・実行可能な検査を特定し、再現しにくい障害では `debugging` を選ぶ。既に原因と受入条件の分かる小修正は `fix` から始められる。

## 6. Multi-Agent Systems

[MAST](https://arxiv.org/abs/2503.13657) は複数システムの軌跡から設計不備、担当間の不整合、検証不備を分類した。[Scaling Agent Systems](https://arxiv.org/abs/2512.08296) は条件を揃えた比較で、分離しやすい仕事と逐次計画で構成の効果が異なることを報告した。[実運用の調査エージェント](https://www.anthropic.com/research/multi-agent-research-system) も広い調査での利点と、依存の多い開発やトークン消費の問題を述べている。研究検索の成績をコード開発に移植しない。

- 読み取り専用で、同じ入力を異なる観点から調べられる工程は並列化の候補。単一作業場所の書き込みは一度に一件とする。待機時間、重複探索、統合失敗、合格一件あたりの消費を比較する。
- 独立したセッションにも同一モデルの系統誤差は残る。多数決だけで採否を決める設計は見送り、実行した検査と人による反例を優先する。
- 独立ブランチでの並列開発は、別々の既存作業場所に別ジョブを委譲する。競合解消と最終統合の判断が必要になるため、ハーネスに自動マージを持たせない。

## 7. Agent Orchestration

[Symphony 仕様 §7–10, §14](https://github.com/openai/symphony/blob/main/SPEC.md) と [Elixir 実装の照合処理](https://github.com/openai/symphony/blob/main/elixir/lib/symphony_elixir/orchestrator.ex#L310-L476) は、追跡対象、実行中の処理、作業場所、再試行を分けている。課題管理サービスと app-server に依存するループをそのまま採用すると、親がいなくてもローカルで新規 exec を起動できるという条件を満たしにくい。実行権の一元化、状態の照合、作業場所の再利用を採る。

[Codex app-server](https://learn.chatgpt.com/docs/app-server) は対話途中の操作を設計しやすい一方、今回の公開境界は exec。入力送信済みのターンに後から同じ標準入力で指示を追加する設計は避けた。実行中の変更は版更新として受け付け、子の停止と現物確認を経て新条件で始める。この方式には工程途中の探索を捨てる損失がある。再計画、承認、介入の頻度を計測し、対話制御の必要性を再評価する。

## 8. Memory Architecture

[MemGPT](https://arxiv.org/abs/2310.08560) の階層的な記憶、[LongMemEval](https://arxiv.org/abs/2410.10813) の更新・時系列・回答保留の観点を参考にする。両者の会話記憶タスクと Git 上の事実確認は異なる。[MemTrace](https://arxiv.org/abs/2610.04838) は長期のコード変更で以前の実行証拠が無効になる問題を扱う。類似度の高い情報が現在も正しいとは限らない。

|層|寿命・出所|失効または使用条件|
|---|---|---|
|作業中の記憶|一つのターン。観察、試行、ツール結果|ターンの終了で廃棄可。内部推論の保存に依存しない|
|引継ぎ|今回の工程だけの入力と参照用ファイル|割当中だけ存在し、依存関係と役割で選択する|
|長期記録|仕事の版、要求、担当の主張、訂正、判断根拠、検査、イベント|旧版は監査用。新規入力は現行版から選択。異なる作業指紋の情報は再確認する|
|現物|既存の永続作業場所、依存やビルド資産、参照先|ソースや成果物を再読込する。Git の追跡外で無視された資産や外部サービスは別に確認が必要|

**保留**するのは、全案件共通の自動記憶、曖昧検索を権威にすること、無期限の全文トレース保存。別案件への誤伝播と保持リスクを増やす。明示的に指定した過去資料を読み込む必要が増えたら、出所・版・失効条件・許可範囲を持つ取り込みを先に設ける。

## 9. Durable Execution

[Temporal の durable execution](https://docs.temporal.io/durable-execution) と [Activity の冪等性](https://docs.temporal.io/activity-definition#idempotency)、[LangGraph の persistence](https://docs.langchain.com/oss/python/langgraph/persistence) は、チェックポイントの復元と、外部で一部遂行済みの操作を区別する。再起動で実装を無条件に再実行すると、変更や課金が重複する。

採用したのは、[SQLite のトランザクション](https://sqlite.org/lang_transaction.html) と短い `BEGIN IMMEDIATE` で実行権、開始記録、結果の採否をそれぞれ確定する単一ホスト方式。[SQLite の原子性](https://www.sqlite.org/transactional.html) が及ぶのは DB 内。ファイル編集、CLI、ネットワークをまたぐ exactly-once は提供しない。クラッシュ後は子プロセスの生存と作業指紋を照合し、結果不明の試行を中断として残す。ネットワーク共有 DB や分散リースは扱わない。複数ホストが必要になったら、ワーカーの隔離、古い所有者の無効化、外部操作の重複排除を比較してから Temporal 等を再検討する。

## 10. Long-Horizon Tasks

[METR の時間指標](https://metr.org/time-horizons/) と [原論文](https://arxiv.org/abs/2503.14499) は、人間の熟練者が要する時間に対する成功確率を扱う。エージェントを放置できる壁時計時間とは異なる。[SWE-EVO](https://arxiv.org/abs/2512.18470) は複数ファイルの継続的な変更、[RoadmapBench](https://arxiv.org/abs/2605.15846) はバージョン間のまとまった機能差を扱う。一件のバグ解決率だけでは、要件の撤回や以前の機能の維持を測れない。

計画の粒度は「新しい担当が現物と記録から次の判断を再現できる範囲」にする。[OpenAI の長期計画例](https://developers.openai.com/cookbook/articles/codex_exec_plans) にある進捗、判明事項、意思決定、再現手順は有用。今回は専用ファイルを対象に強制せず、版と試行記録に振り分けた。小修正と複数変更を同じ工程数で処理しない。

## 11. Autonomous Coding Agents

自律性を、調査の順番、実装方法、局所的な検証、仮説の修正を担当が選べることと定義した。ツールの呼出回数を一律に最適化しない。Sol に与えるのは今日の仕事、制約、到達条件、前提の怪しい点、参照導線。外側が持つのは権限、起動回数・時間、依存と受入のルール。テスト・レビュー結果は担当者の反省だけに依存しない。

- [mini-SWE-agent の制御ループ](https://mini-swe-agent.com/latest/advanced/control_flow/) は小さなループでも環境から継続してフィードバックを得られることを示す。内側の道具選択を外側で再実装すると二重制御になる。
- [OpenHands の会話設計](https://docs.openhands.dev/sdk/arch/conversation) にはワークスペースに対応した実行とイベント永続化の境界がある。ここでは会話全体の再現より、判断と未完了作業の再現に範囲を絞る。
- [AGENTS.md の探索](https://learn.chatgpt.com/docs/agent-configuration/agents-md) はグローバルとプロジェクトを区別し、通常プロジェクトルートから起動 CWD までを読む。既定のプロジェクト文書上限は 32 KiB。深いサブディレクトリのローカル規約がすべて初期コンテキストに入るとは限らない。対象ファイルの近くも調べる。
- [Git worktree](https://git-scm.com/docs/git-worktree) なら作業ツリーと index は分けられるが Git の一部は共有される。依存の再構築、共有 DB、ポート、環境変数、テストデータの分離は別に要る。既に準備したルートを受け取る方式なら利用者のブランチ方針、開発サーバー、既存の未コミット作業を尊重できる。

## 12. Verification and Feedback Loops

[Reflexion](https://arxiv.org/abs/2303.11366) はフィードバックを次の試行に活用した。[自己修正の限界の研究](https://arxiv.org/abs/2310.01798) は外部情報なしでの再考が推論課題で悪化する場合を示す。両方を踏まえ、再試行の入力は直近の反例、検査名、観測した終了値、再現手段に限定する。異なるモデルや課題の成績をこの方式の保証にしない。

[SpecBench](https://arxiv.org/abs/2605.21384) は個別機能の公開テストと組合せの保留テストを分ける。[TestSuiteBench](https://arxiv.org/abs/2610.13065) は生成テストが正解実装で通っても変異を十分に検出できない場合を示す。目視評価には [エージェント評価の実務知見](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) の複数試行、採点方法の校正、実際の最終状態を評価する考えを採る。

**四つの独立性**を区別する。

1. 新しい入力とスレッドを使う。実装者の言い分を検証者に供給しない。
2. レビュー・検証は読み取り専用。書き込み後の同じ内容を調べる。
3. 検査コマンドは親が事前に指定し、ハーネスが実行する。重要なテストファイルは保護対象にできる。変更されたら仕事を止める。
4. 外部採点者、別アカウント、別マシン、秘匿した検査データ、実装から隔離した試験環境は運用側の追加条件。今回のローカル実装だけでは保証しない。

[SWE-bench Verified の監査](https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/) は誤棄却と汚染の問題を挙げる。[SWE-Bench Pro 論文](https://arxiv.org/abs/2509.16941) は複雑な修正を測る別の試験を提案したが、[後続の Pro 監査](https://openai.com/index/separating-signal-from-noise-coding-evaluations/) も過度に限定したテスト、仕様不足、カバレッジ不足を報告する。難しいベンチマークに変えただけで正答ラベルが保証されるわけではない。実案件に近い小さな課題群と、仕様に紐付いた独立判定を用意する。

## 13. 比較した公開実装

比較対象は部品として参照した。外部ライブラリやソースの取り込みは行っていない。下表の短いハッシュは取得した**ファイルの Git blob**であり、リポジトリ全体のコミットではない。main へのリンク先は更新され得る。

|一次実装|調べた箇所|採る部分|今回見送る部分|
|---|---|---|---|
|[openai/codex](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/src/lib.rs) `00d0418a9be8`|exec 起動から終了、[イベント変換](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/exec/src/event_processor_with_jsonl_output.rs)、[模擬応答](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/core/tests/common/responses.rs#L795-L873)|既存のエージェント実行とサンドボックス、実 CLI へのローカル応答試験|独自 LLM クライアント、スレッド ID への継続依存|
|[openai/symphony](https://github.com/openai/symphony/blob/main/SPEC.md) `cd24131a1e23`|状態照合、workspace、失敗分類、観測|作業と試行の分離、停止・再起動|必須の常駐サーバー、外部 tracker を正本にする構成|
|[mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent/blob/main/src/minisweagent/agents/default.py#L88-L159) `ca310e37d7c6`|run/step/query と費用制限|短い制御経路、明確な停止条件|モデルへの個別 query の置換|
|[Aider](https://github.com/Aider-AI/aider/blob/main/aider/repomap.py#L365-L532) `541bba6ef4a5`|シンボルのランキングと表示予算|関連度と長さを分けた入力選択|全言語の索引構築・保持を必須にすること|
|[OpenHands SDK](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/event_store.py#L322-L404) `fce84119768a`|イベントの追記と読出し|追跡可能な順序と不変の完了記録|会話全文や全ツール出力の永続化|
|[LangGraph](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/pregel/_loop.py#L820-L890) `426258c00519`|途中結果、完了した作業の再利用|確定済みと未完了を区別する復旧|外部処理を自動的に再生する汎用エンジンへの依存|
|[Temporal](https://docs.temporal.io/durable-execution)|履歴からの復元、activity の再実行|外部の副作用を別扱いにする判断|サービス基盤と分散実行。必要性が出るまでは単一ホストを選ぶ|

[Agentic Harness Engineering](https://arxiv.org/abs/2604.25850) の変更仮説を後から観測と照合する考えも有用である。ただしハーネス自身や判定基準を実行中に自動更新すると、承認した範囲と比較可能性が失われる。版を分けて評価する。
