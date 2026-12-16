# 親エージェントを介した開発委任の調査

調査日 2026-12-16。出発点は [前版の技術調査](research.md)。本稿では、依頼の理解から開発全体の採否までを調べ直した。今回の最重要な判断は、**人から与えられていない価値と権限を補ってはならない一方、調べれば解ける技術問題を人へ返してもいけない**という二つの失敗を、別々に検出することにある。

## 調べ方と限界

公式マニュアルと変更履歴、配布済みコード、一次論文・投稿論文、実運用者の報告を照合した。検索には mixed initiative、transfer of control、interruptions、requirements elicitation、delegated authority、permission fatigue、test gaming、intent drift、agent steering、long-horizon coding、harness ablation、durable execution 等を使用。出典ごとに、何が観測されたか、対照があるか、今回とは何が違うかを確認した。網羅的な文献メタ分析や各論文の追試はしていない。公開直後の arXiv 投稿には未査読の可能性がある。製品提供者の運用データは選択効果を、模擬ユーザーは正解の与え方への依存を含む。以下の採否は Sol / low での性能保証ではない。

## 人の判断が必要になる条件

|観察と一次資料|疑うべき点|ここでの判断|
|---|---|---|
|[Horvitz の Mixed-Initiative UI](https://www.microsoft.com/en-us/research/wp-content/uploads/2016/11/chi99horvitz.pdf) は目的の不確実さ、割り込み、延期、取消を扱う。[Scerri らの Adjustable Autonomy](https://www.cs.cmu.edu/~pscerri/papers/SS02.pdf) は人への移譲と他の仕事の調整を組み合わせる。|注意のコストや事業損失を同じ尺度で測れる保証がない。古い事務支援をコード生成にそのまま当てはめられない。|承認と禁止を先に判定する。次に追加調査の価値、可逆性、待てる仕事を比較。沈黙で許可に移らない。|
|[Human-AI Interaction ガイドライン](https://www.microsoft.com/en-us/research/articles/guidelines-for-human-ai-interaction-eighteen-best-practices-for-human-centered-ai-design/) は修正しやすさ、振る舞いの理由、制御手段を重視。[監督戦略の比較](https://arxiv.org/abs/2604.04918) は48人・192回のウェブ利用で、事前計画があっても介入時機のずれや無記載の安全条件が残ると報告した。|ウェブ操作と複数日開発で同じ誤り率にはならない。承認済み計画がその後の注意を弱める可能性もある。|開始時の範囲確認と実行直前・完了時の照合を併用。途中の目的変更は即時の停止要求と新しい記録にする。|
|[Delegated-Autonomy Boundary](https://arxiv.org/abs/2607.17225) は目的・情報・権限・調整・保証・変更を要求として扱う。[Constraint Drift](https://arxiv.org/abs/2605.10481) は制約を実行中も保持する必要を述べる。|いずれも枠組みの提案を含む。全項目の人手記入や、役割名の細分化に効果があるとは言えない。|親が必要な契約を組み立て、固定できる範囲はデータと実行条件にする。担当名や自然言語による宣誓に権限を持たせない。|
|[開発者による権限判断の混合研究](https://arxiv.org/abs/2610.06047) は18人への面接と115人への調査で、見える変更と裏で行われるデータ利用との理解の差を報告。[実運用の観測](https://www.anthropic.com/research/measuring-agent-autonomy) は経験と自動承認・途中介入の関係を示す。|経験者が自動承認することから、他の人もそれを好むとは言えない。人が止めなかったことも成功の証拠にならない。|送信先、画像、検索、検査、予算、変更範囲を確認画面に明示。以前の承認回数を新しい権限に換算しない。|

## 曖昧さと意図の維持

[Ambig-SWE](https://arxiv.org/abs/2502.13069)、[Ask or Assume?](https://arxiv.org/html/2603.26233v1)、[ClarifySDK](https://arxiv.org/abs/2612.04314) は、欠落・矛盾した仕様への対話が一部で有効なことや、質問の検出・形成能力を調べる。問題文から取り除いた情報をシミュレーターが知っている条件では、質問した方が有利になりやすい。[Dialogue SWE-Bench](https://arxiv.org/abs/2606.13995) は人物条件を与えるが、それでも実際の人が事業上の優先順位をまだ決めていない場面まで表せない。

[Ask Less, Ask Better](https://arxiv.org/html/2610.24411v1) は既出回答と照合する方法と割り込み予算を比較した。[SteerBench-Work](https://arxiv.org/abs/2608.12654) には、危険だった事例の前提を変え、既に問題が解消した類似例を見分ける評価がある。ここから得る仮説は二つ。**既に与えられた根拠で判断できれば質問は不要**。一方、**注意予算を使い切っても必須の相談を省略してはいけない**。質問した回数と見逃した回数の両方を数える。

[Precedent or Intent?](https://arxiv.org/abs/2610.38244) は既存実装と新しい優先順位が衝突する課題で明示的な優先規則が効く例を示す。調べたコードが現行事実を説明できても、利用者が将来望む挙動まで決められない。例として、既存 API が空の値を拒否していることは観測できる。「今後は許容するか」は明示された目的に依存する。[NASA Systems Engineering Handbook 第 4、5、6 章](https://www.nasa.gov/wp-content/uploads/2018/09/nasa_systems_engineering_handbook_0.pdf) で扱う要求の双方向追跡と verification / validation の分離を、原依頼 → 版付き要求 → 実行 → 観察・検査 → 親の判定の連鎖に使う。全社規模の審査過程は持ち込まない。

## 権限と承認疲れ

- [OpenAI の Auto-review 報告](https://openai.com/safety-alignment/auto-review/) と [Anthropic の auto mode 報告](https://www.anthropic.com/research/claude-code-auto-mode) は、頻繁な承認が広い許可や形だけの同意につながり得ること、別の審査モデルで介入を減らせる条件を示す。両社の対象操作、分母、モデル、失敗の定義は違う。自動審査の通過を人が製品方針と金銭的負担を引き受けた証拠にはしない。追加の審査モデルも既定では呼ばない。
- [RFC 8693 第1.1節](https://www.rfc-editor.org/rfc/rfc8693#section-1.1) は権限の委任と本人としての代理を区別する。[RFC 9396 第2節](https://www.rfc-editor.org/rfc/rfc9396#section-2) は対象・動作などを構造化する。[Authenticated Delegation](https://arxiv.org/abs/2501.09674) はエージェント固有の認証を提案する。これらから対象と権限を結ぶ考えを採用した。今回のローカル方式に OAuth や第三者署名による本人確認はない。
- [OWASP の取引認可](https://cheatsheetseries.owasp.org/cheatsheets/Transaction_Authorization_Cheat_Sheet.html) は重要な値と実行直前の最終照合を重視する。承認用の入力は親自身の「承認済み」という記述から独立させ、レビュー中に状態が変わったら成立させない。一件の承認で複数の起動を許すなら、対象、実行可能な作業の集合と総量を事前に示す。
- [Codex 非対話モード](https://learn.chatgpt.com/docs/non-interactive-mode) ではプロジェクトの信頼とスレッドの一時性は別で、MCP がローカルの sandbox の外で動く場合がある。[権限プロファイル](https://learn.chatgpt.com/docs/permissions) の `:workspace` は一時領域も含む。許可した環境の審査と、ハーネス内の進行判定は両方要る。[GitHub のクラウドエージェント](https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/risks-and-mitigations) に見られる、作成者の権限とマージ権限をシステム側で分ける仕組みは、別主体で運用するときの参考になる。

## 長期開発、組織、再計画

[Cursor の長期並列開発](https://cursor.com/blog/scaling-agents) は均質な並列作業の調整に苦労し、探索・実装・終了判定を分けた。[Anthropic の長時間アプリ開発](https://www.anthropic.com/research/harness-design-long-running-apps) は生成と評価の分離や、再起動の有効性がモデルと課題で変わることを報告した。対照として [Beyond the Model](https://arxiv.org/abs/2609.32459) と [HarnessTax](https://arxiv.org/abs/2612.05657) は圧縮や複数エージェントが成功率を改善せずコストを増す条件を示す。[Loop Engineering](https://arxiv.org/abs/2608.21884) は採用事例に比べて効果の証拠が限られると指摘する。多くの役を毎回起動する根拠は弱い。小修正では原因が判明していれば実装と検証に絞る。原因不明、互換性、横断的変更では調査、反証、設計を独立させる。

[Google SRE の指揮交代](https://sre.google/sre-book/managing-incidents/) は一つの現況と明示的な引継ぎを重視する。[AWS の設計判断記録](https://docs.aws.amazon.com/prescriptive-guidance/latest/architectural-decision-records/adr-process.html) は過去の判断を消さず、新しい判断から置き換えを追えるようにする。両方を採る。複数の親が同じ状態を読めても、更新できるのは現在の担当と観測した世代が一致するときだけ。技術判断と実行権を別々に残す。権限を増やす行為は担当交代には含めない。

[Temporal の Activity](https://docs.temporal.io/activities) と [LangGraph の中断](https://docs.langchain.com/oss/python/langgraph/interrupts) が強調する再実行時の副作用を考慮した。再読込で実作業を再実行しない。[SQLite の分離](https://sqlite.org/isolation.html) は短い単一書き手のトランザクションに利用できるが、Git 編集やネットワークまでを原子的に確定できない。進捗が見えない場合は先に照会する。途中終了を確認したら現物と実行権を照合し、不明な副作用を引き継いで自動再送しない。

## インターフェースの比較とソース照合

手元の CLI は `0.177.4`。[変更履歴](https://learn.chatgpt.com/docs/changelog) と [0.178.0 のリリース](https://github.com/openai/codex/releases/tag/rust-v0.178.0) も照合した。下表のハッシュは調べたファイルの Git blob の先頭であり、main の内容はその後変わり得る。

|候補と一次実装|利点と失敗条件|採否|
|---|---|---|
|[Codex Skill](https://learn.chatgpt.com/docs/build-skills)、[探索処理 L230–258](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/ext/skills/src/host_roots.rs#L230-L258) `69bdf9bc9b63`|起動ディレクトリとプロジェクト境界で探索され、必要時にだけ本文を読む。別の Git ルートから自動検出されるとは限らない。|親の判断と手順を短く保ち、詳細は参照にする。対象にインストールしない。|
|[AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md)、[効率改善を報告した研究](https://arxiv.org/abs/2601.20404)、[逆の条件を示した研究](https://arxiv.org/abs/2602.11988)|規約と入口として有用。長いリポジトリ説明の常時投入は逆効果になり得る。|専用の親作業場所でのみ経路を示す。全文を毎回渡さない。|
|[codex exec 起動処理](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/exec/src/lib.rs#L320-L375) `91ccde22d5b6`、[JSONL 処理](https://github.com/openai/codex/blob/rust-v0.178.0/codex-rs/exec/src/event_processor_with_jsonl_output.rs) `738319bc2e6c`|一時スレッド、スキーマ、標準入出力の監視。exec review と出力スキーマ、内蔵 worktree と ephemeral を同時に選べない。|既存の実行・検査経路を継続。親には小さい JSON と詳細を読むための ID を返す。|
|[OpenAI Agents SDK の承認対象照合](https://github.com/openai/openai-agents-python/blob/main/src/agents/run_state.py#L1244-L1279) `04e96633f89a`、[承認操作](https://github.com/openai/openai-agents-python/blob/main/src/agents/run_state.py#L1550-L1565)|所有者と呼出しの同一性を照合する。SDK の状態が手元にあることは人の選択を証明しない。|承認を特定の対象に結びつける。新しいモデルクライアントを組み込まない。|
|[Symphony の仕様](https://github.com/openai/symphony/blob/main/SPEC.md) `cd24131a1e23`、[LangGraph interrupt](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/types.py#L976-L998) `17cb5dcf8cb3`|作業と実行の分離、状態の照合、再開。再開時にノードの先頭が再実行される設計もある。|中断位置を記録し、手続き全体の再生を避ける。常駐オーケストレータと外部のチケットサービスを必須にしない。|
|[Codex app-server](https://learn.chatgpt.com/docs/app-server)|ターン途中の steer と interrupt、双方向の承認。サーバーとクライアントの状態管理が要る。|同じターンを継続しながら指示を変える必要が高まれば再考。今回の訂正は停止と改訂で扱う。|
|[MCP 2026-07-28](https://blog.modelcontextprotocol.io/posts/2026-07-28/)、[Tasks 拡張](https://tasks.extensions.modelcontextprotocol.io/specification/2026-07-28/tasks)、[Elicitation](https://modelcontextprotocol.io/specification/2026-07-28/client/elicitation)|非同期の取得・更新・取消や、入力の拒否・中止を区別できる。拡張の交渉、クライアント対応、認証、配布が別途必要。|同一ホストの親には CLI とカーソルで足りる。複数のホストや異種クライアントに提供するときに、同じサービス層の読み取り操作から検討する。|

## 証拠と終了判定

[SpecBench](https://arxiv.org/abs/2605.21384) は公開された検査と保留した組合せ検査の差を、[TestSuiteBench](https://arxiv.org/abs/2610.13065) は正しい実装で通っても誤実装を識別できない場合を示す。[OpenAI による採点の監査](https://openai.com/index/separating-signal-from-noise-coding-evaluations/) は仕様にない実装を強制する逆方向の問題も扱う。検査の正常終了を必要条件にしても十分条件にはできない。親は負例と正の対照、元の制約、近接する回帰を点検する。人の承認を経た基準の置き換えと、同じ基準でのやり直しを分ける。

[MemTrace](https://arxiv.org/abs/2610.04838) は記録の再利用時に現物との整合を重視する。[Truthgate](https://arxiv.org/abs/2611.23335) は完全性のあるログと、その意味を正しく判断することを区別する。今回の DB は同一ユーザーに対して耐改ざんではない。出所・時点・試行を残し、ファイルと実行環境が変われば成立済みの証拠を再利用しない。[SWE-CI](https://arxiv.org/abs/2603.03823) のように複数の節目をまたぐ回帰を評価する。個別工程が成功しても、最後に統合した成果を再評価する。

## 今後の方向性と反証条件

1. **部分課題から利用者との継続的な開発へ**。[SWE-INTERACT](https://arxiv.org/abs/2606.30573)、[ICAE-Bench](https://arxiv.org/abs/2607.21217)、[HandsOffBench](https://arxiv.org/abs/2612.01122) は長い対話、途中の要求、プロジェクト全体の採点を異なる形で扱う。個別修正と最後までの成功が乖離するなら、追加モデル起動より引継ぎ、要件の継承、統合検査を優先する。
2. **作業時間から判断の質へ**。[METR の時間指標の限界](https://metr.org/notes/2026-01-22-time-horizon-limitations/) と [2026年11月の評価](https://metr.org/blog/2026-11-20-q4-2026-capability-update/) は、明確なフィードバックのない判断を難所として残している。放置時間の長さを自律性の成果としない。必要な人の介入を逃す損失と不要な介入の両方を測る。
3. **プロンプトから権限を持つ運用基盤へ**。監督、承認、実行を別主体に分離したい場合は、独立した認証者、実行者に書けない承認記録、短命かつ範囲限定の実行資格、失効を検証できる API が必要になる。MCP を導入するだけでは得られない。今回のローカルの使い勝手とコストが有利な範囲を超えたら再検討する。
4. **大きな仕組みの削減も候補**。独立した採点に効かない工程、読まれない記録、不要な質問が増える場合は削る。これらは方向性についての仮説であり、提供元のロードマップではない。
