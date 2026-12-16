"""Local operator surface. The affirmative response has no command-line representation."""
import json
import unicodedata

from ..common import Problem

LABELS = {
    "scope": "対象", "requirements": "受入条件", "objective": "目的", "constraints": "制約",
    "non_goals": "対象外", "prohibited": "禁止", "reserved": "人に残す判断",
    "checks": "合否を決める検査", "completion": "完了条件", "escalate": "相談する条件",
    "protected": "変更を検知すると停止するパス", "steps": "委譲する作業",
    "limits": "上限", "request": "今回の依頼", "final": "最終作業", "kind": "成果の種類",
    "required_sessions": "必須作業のセッション枠",
}
ORIGINS = {
    "request": "親による原依頼の読み取り", "answer": "親による回答の転記", "rule": "対象の規約",
    "observation": "調査した事実", "judgment": "親の技術判断", "assumption": "暫定的な仮定",
    "hypothesis": "未確認の仮説",
}


def quoted(value):
    """Keep untrusted text inside one visual line, even in a bidirectional script."""
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in ("Cf", "Zl", "Zp") else c for c in raw)


def _lines(data, depth=0):
    if isinstance(data, dict):
        items = data.items()
    elif isinstance(data, list):
        items = enumerate(data, 1)
    else:
        return ["    " * depth + quoted(data)]
    lines = []
    for key, value in items:
        name = LABELS.get(key, str(key))
        prefix = "    " * depth + name
        if isinstance(value, (dict, list)) and value:
            lines.append(prefix)
            lines.extend(_lines(value, depth+1))
        else:
            lines.append(prefix + "    " + quoted(value))
    return lines


def banner(offer):
    """Facts computed from the executable plan stay visible even when another tab is open."""
    if offer["kind"] == "stop":
        return "保留の解除は既存の許可範囲だけに有効です。撤回後の再開はできません。"
    if offer["kind"] == "choice":
        return "この質問だけを決めます。モデル実行の許可は含みません。"
    grant = offer["grant"]
    gate = offer["kind"] == "gate"
    limits = grant["scope"]["spec" if gate else "plan"]["limits"]
    effects = grant["side_effects"]
    flags = ["作業場所に書込み" if effects.get("write_paths") or effects.get("write_stages") else "読取専用"]
    if effects.get("write_checks") or any(c["sandbox"] == "workspace-write"
                                          for c in effects.get("check_commands", [])):
        flags.append("検査で一時領域にも書込み可")
    if effects["search"]:
        flags.append("検索あり")
    if effects["image_inputs"]:
        flags.append("画像送信あり")
    if offer.get("changes"):
        flags.append("前回から変更あり")
    unit = "この作業" if gate else "案件累計"
    return (f"OpenAI  /  Sol low    利用枠・課金あり    {unit} 最大 {limits['max_sessions']} セッション"
            + "    " + " ・ ".join(flags))


def _summary(offer):
    grant = offer["grant"]
    dest = grant["destination"]
    gate = offer["kind"] == "gate"
    spec = grant["scope"]["spec" if gate else "plan"]
    limits = spec["limits"]
    lines = ["依頼と提案を照合してください。記載内容は親の申告を含みます。"]
    request = ["元の依頼    " + quoted(offer["original"])]
    current = offer["request"] if gate else grant["scope"]["request"]
    if current != offer["original"]:
        request.append("現在の依頼    " + quoted(current))
    if gate:
        lines.append("追加確認が必要な工程    " + quoted(grant["scope"]["approve_gates"]))
        request.append("今回の目的    " + quoted(spec["intent"]))
    else:
        request.append("今回の目的    " + quoted(spec["objective"]))
        request.extend("対象    " + quoted(value) for value in spec["scope"])
        lines.append("成果    " + ("変更と統合検査" if spec["kind"] == "change" else "読み取り専用の報告"))
        if offer["changes"]:
            lines += ["前回承認した内容から変更があります。差分タブで削除・緩和を確認してください。",
                      "変更項目    " + "、".join(LABELS[k] for k in offer["changes"])]
        if offer["reason"]:
            request.append("改訂理由    " + quoted(offer["reason"]))
    lines += ["", "対象の作業ディレクトリ    " + quoted(dest["workspace"]),
              "送信先    OpenAI   /   GPT-6.2 Sol   /   low",
              "モデルの利用枠や料金が発生し得ます。作業内容や画像が提供元へ送られます。",
              "セッション数の上限    " + str(limits["max_sessions"]) +
              ("  このジョブ内" if gate else "  プロジェクト累計"),
              f"同時実行は最大 {limits['parallel']} 件、1 セッションは最大 {limits['session_seconds']} 秒。",
              ("報告済みトークンの起動停止目安    " + str(limits["max_tokens"]) if limits["max_tokens"]
               else "トークンによる起動停止は設定されていません。"),
              "金額の上限は保証できません。検査コマンドは別途実行します。"]
    if not gate:
        spent = grant["revision"]["spent_at_grant"]
        lines += [f"これまで {spent['sessions']} セッション、報告済み {spent['tokens']} トークン。"
                  f"使用量不明 {spent['unknown']} 件。"]
    lines += ["", "許可する書込み範囲と追加の副作用"]
    if gate:
        lines.extend(f"• {s['id']}    {quoted(s['writes'])}" for s in spec["stages"] if s["writes"])
    else:
        paths = grant["side_effects"]["write_paths"]
        lines.extend(_lines(paths) if paths else ["工程は読み取り専用"])
        for key, step in spec["steps"].items():
            if step["max_check_runs"]:
                lines.append(f"{key} は委譲ごとに検査が最大 {step['max_check_runs']} 回、"
                             f"再試行を含め最大 {step['attempts']} 回の委譲です。")
            for probe in step["baseline"]:
                lines.append(f"{key} の変更前にも {probe['check']} を実行し、"
                             f"終了値 {probe['exit']} と {quoted(probe['expect'])} を照合します。")
        lines.append("範囲の逸脱は実行後にも検出します。ファイルの自動復元は行いません。")
    for name, label in (("image_inputs", "画像"), ("search", "検索")):
        value = grant["side_effects"][name]
        lines.append(label + "    " + (quoted(value) if value else "なし"))
    for check in spec["checks"]:
        mode = "読取専用" if check["sandbox"] == "read-only" else "作業場所と一時領域に書込み可"
        lines.append(f"検査 {check['id']}    {mode}    " + " ".join(quoted(arg) for arg in check["argv"]))
    lines += ["", *request, "", "受入条件"]
    for key, item in spec["requirements"].items():
        if gate:
            lines.append(key + "    " + quoted(item))
        else:
            lines.append(f"{key}    {ORIGINS[item['source']]}    " + quoted(item["criterion"]))
            lines.append("  根拠    " + quoted(item["ref"]))
    lines += ["", "ローカルのフックや連携ツールには別の権限があります。信頼できる環境で利用してください。",
              "公開、マージ、外部への書込みを委任する権限は含みません。",
              "今回の識別子    " + offer["digest"]]
    return "\n".join(lines)


def panels(offer):
    kind = offer["kind"]
    if kind == "stop":
        state = ("現在は保留中です。解除後は元の承認範囲で親が再開できます。" if offer["hold"] else
                 "案件を保留すると、進行中の処理に停止を要求し、人が解除するまで新規起動を止めます。")
        return [("作業の中断", state + "\n既存の作業ファイルと記録は保持します。\n\n依頼    "
                 + quoted(offer["request"]))]
    if kind == "choice":
        c = offer["question"]["card"]
        lines = ["決めること    " + quoted(c["subject"]),
                 "相談の理由    " + quoted(c["why"]), ""]
        for i, opt in enumerate(c["options"], 1):
            lines += [str(i) + "  " + quoted(opt["choice"]), "     " + quoted(opt["impact"])]
        lines += ["", f"親の推奨は {c['recommend']+1}。理由    " + quoted(c["reason"]),
                  "保留した場合    " + quoted(c["delay_effect"]),
                  "選択を任せる場合も候補はこの一覧に限ります。", "", "依頼    " + quoted(offer["request"])]
        return [("選択肢", "\n".join(lines)), ("確認した根拠", "\n".join(_lines(c["checked"])))]
    tabs = [("実行の確認", _summary(offer))]
    if offer.get("previous"):
        old = offer["previous"]
        current = offer["grant"]["scope"]
        changes = []
        for k in offer["changes"]:
            before, after = (old, current) if k == "request" else (old["plan"], current["plan"])
            changes += ["■ " + LABELS[k], "以前", *_lines(before[k], 1), "今回", *_lines(after[k], 1), ""]
        tabs.append(("前回との差分", "\n".join(changes) or "計画は同一です。対象の版と実行環境を再確認してください。"))
    tabs.append(("実行内容の詳細", "\n".join(_lines(offer["grant"]))))
    return tabs


def build(root, tk, ttk, offer, finish):
    """Keep the decision controls outside all untrusted proposal text."""
    root.title("Sol   |   " + offer["project"])
    root.geometry("900x690")
    root.minsize(660, 420)
    shell = ttk.Frame(root, padding=18)
    shell.pack(fill="both", expand=True)
    ttk.Label(shell, text="Sol    /    " + offer["project"], font="TkHeadingFont").pack(anchor="w", pady=(0, 10))
    ttk.Label(shell, text=banner(offer), wraplength=610, justify="left").pack(anchor="w", pady=(0, 10))
    tabs = ttk.Notebook(shell)
    tabs.pack(fill="both", expand=True)
    for label, body in panels(offer):
        frame = ttk.Frame(tabs)
        tabs.add(frame, text=label)
        display = tk.Text(frame, wrap="word", font="TkTextFont", padx=16, pady=10, spacing3=5,
                          borderwidth=0, highlightthickness=0, height=12, width=65)
        scroll = ttk.Scrollbar(frame, command=display.yview)
        display.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        display.pack(fill="both", expand=True)
        display.insert("1.0", body)
        display.configure(state="disabled")
    bar = ttk.Frame(shell, padding=(0, 12, 0, 0))
    bar.pack(fill="x")
    buttons = {}

    def button(label, result, target=bar):
        btn = ttk.Button(target, text=label, command=lambda: finish(result))
        btn.pack(side="left", padx=3)
        buttons[result] = btn

    button("変更せず閉じる" if offer["kind"] == "stop" else "保留して閉じる", "later")
    if offer["kind"] == "choice":
        if not offer["question"].get("delegated"):
            button("この選択だけ親に任せる", "delegate")
        options = ttk.Frame(shell, padding=(0, 5, 0, 0))
        options.pack(fill="x")
        for i, _ in enumerate(offer["question"]["card"]["options"]):
            button(str(i+1) + " を選ぶ", i, options)
    elif offer["kind"] == "stop":
        if offer["hold"]:
            button("案件の保留を解除", "proceed")
        else:
            button("案件を一時停止", "hold")
        button("この依頼を撤回", "withdraw")
    else:
        button("許可しない", "decline")
        button("表示の範囲でモデル利用と検査を許可", "grant")
    buttons["later"].focus_set()
    root.protocol("WM_DELETE_WINDOW", lambda: finish("later"))
    root.bind("<Escape>", lambda _: finish("later"))
    root.after(900000, lambda: finish("later"))
    return buttons


def dialog(offer):
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError as exc:
        raise Problem("local Tk operator interface unavailable; no permission recorded") from exc
    result = []
    try:
        root = tk.Tk()

        def finish(decision):
            result.append(decision)
            root.destroy()

        build(root, tk, ttk, offer, finish)
        root.mainloop()
    except tk.TclError as exc:
        raise Problem("local display unavailable; no permission recorded") from exc
    return result[0] if result else "later"
