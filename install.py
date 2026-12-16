#!/usr/bin/env python3
"""Install Sol and its parent skill for one user, entirely from a trusted local checkout."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))

if sys.version_info < (3, 11) or os.name != "posix":
    sys.exit("POSIX と Python 3.11 以降が必要です")
try:
    import sqlite3
except ImportError:
    sys.exit("SQLite を組み込んだ Python 3.11 以降が必要です")

from distribution.checks import credentials, desktop, idle, smoke
from distribution.layout import Layout
from distribution.payload import Payload
from solharness.common import Problem, require


def arguments():
    cli = argparse.ArgumentParser(
        allow_abbrev=False, description="Sol 本体と親 Skill のユーザー単位の導入。モデルは起動しません。",
        epilog="指定なしで導入。check は事前検査、smoke は導入版の検査、rollback には status の旧版 ID を指定。")
    cli.add_argument("action", nargs="?", default="install",
                     choices=("install", "check", "status", "update", "rollback", "smoke", "uninstall"))
    cli.add_argument("version", nargs="?", help="rollback 先の 64 桁の版 ID")
    cli.add_argument("--expect", metavar="SHA256", help="配布物が指定の SHA-256 と異なれば停止")
    cli.add_argument("--auth", action="store_true", help="check 時に限り codex login status を実行")
    cli.add_argument("--ui", action="store_true", help="check 時に限り非表示の Tk ウィンドウを作成して破棄")
    cli.add_argument("--dry-run", action="store_true", help="導入、切替、削除を予行する")
    cli.add_argument("--json", action="store_true", help="機械可読形式で表示")
    return cli.parse_args()


def describe(layout, snapshot, report):
    report.update(current=snapshot.current, releases=list(snapshot.releases),
                  registered=bool(snapshot.current and not snapshot.missing),
                  state=str(layout.state), path=layout.path_status(),
                  command=str(layout.cli), skill=str(layout.skill))


def perform(args, report):
    op = args.action
    require((args.version is not None) == (op == "rollback"), "版 ID は rollback のときだけ指定してください")
    require(not args.auth or op == "check", "--auth は check でのみ指定できます")
    require(not args.ui or op == "check", "--ui は check でのみ指定できます")
    require(args.expect is None or op in ("install", "update", "check"), "--expect の指定先が不正です")
    require(not args.dry_run or op in ("install", "update", "rollback", "uninstall"),
            "--dry-run は変更を伴う操作でのみ指定できます")
    layout = Layout()
    before = layout.inspect(removing=op == "uninstall")
    describe(layout, before, report)
    if op == "status":
        return
    if op == "smoke":
        require(report["registered"], "未導入または登録が不完全です。同じ版の導入を再実行してください")
        smoke(layout.cli, report)
        return
    if op == "uninstall":
        if before.current:
            report["would_change"] = True
            if args.dry_run:
                idle(layout.state)
            else:
                layout.remove(before)
                describe(layout, layout.inspect(removing=True), report)
                report.update(previous=before.current, changed=True)
        return

    if op == "rollback":
        require(args.version in before.releases, "status にある旧版の ID を指定してください")
        version = args.version
        payload = None
    else:
        payload = Payload.read(ROOT)
        version = payload.version
        require(args.expect is None or version == args.expect, "配布物が指定された SHA-256 と一致しません")
    report["candidate"] = version
    if op == "install":
        require(before.current in (None, version), "別の版が導入済みです。切り替える場合は update を使ってください")
    if op == "update":
        require(before.current, "先に install で導入してください")
    change = op != "check" and (before.current != version or bool(before.missing))
    report["would_change"] = change
    if change:
        idle(layout.state)
    publish = change and not args.dry_run
    if publish:
        layout.app.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix=".sol-setup-", dir=layout.app.parent if publish else None) as tmp:
        work = Path(tmp).resolve() / "install"
        (work / "releases").mkdir(mode=0o700, parents=True)
        if version in before.releases:
            candidate = layout.app / "releases" / version
        else:
            candidate = work / "releases" / version
            payload.write(candidate)
        smoke(candidate / "sol", report)
        Payload.read(candidate, installed=True)
        if args.ui:
            desktop(report)
        if args.auth:
            credentials(report)
        if publish:
            after = layout.activate(before, version, candidate, work)
            describe(layout, after, report)
            report.update(changed=True, previous=before.current)


def display(result):
    if not result["ok"]:
        print("停止しました　" + result["error"], file=sys.stderr)
        return
    if result["dry_run"]:
        print("予行を完了しました。登録は変更していません。")
    elif result["action"] == "uninstall":
        print("登録と管理版を削除しました。" if result["changed"] else "登録はありません。")
        print("作業記録は削除していません。")
    elif result["registered"]:
        print("導入済み　" + result["current"])
    elif result["current"]:
        print("登録が不完全です。同じ版で再実行してください。")
    else:
        print("未導入")
    if result.get("candidate") and result.get("candidate") != result.get("current"):
        print("検査対象　" + result["candidate"])
    if result.get("previous"):
        print("操作前　" + result["previous"])
    if result["action"] == "status":
        for version in result["releases"]:
            if version != result["current"]:
                print("保管版　" + version)
    print("作業記録　" + result["state"])
    if "smoke" in result:
        print(f"Python {result['python']} / SQLite {result['sqlite']} / Git {result['git']} / "
              f"Codex CLI {result['codex']} / {result['model']} ({result['effort']})")
        print("一時案件は承認待ちで停止しました。実モデルは未使用で、契約上の利用可否は未確認です。")
        if result["authentication"] == "credentials_present":
            print("Codex は保存済みの認証情報を検出しました。")
        if not result["tk"]:
            print("注意　Tk がありません。人の承認画面を開くには Tk が必要です。")
        elif result["display"] == "withdrawn_window":
            print("非表示の Tk ウィンドウを作成して閉じました。")
        else:
            print("Tk を検出しました。画面の作成は check --ui で確認できます。")
    if result["registered"]:
        print("コマンド　" + result["command"])
        print("親 Skill　" + result["skill"])
        if result["path"] != "ready":
            print("注意　PATH から登録版を選べません。表示した絶対パスを使ってください。")
        print("新しい Codex セッションで $sol-parent を選び、依頼を伝えてください。")


def main():
    os.umask(0o077)
    args = arguments()
    report = dict(action=args.action, ok=False, changed=False, would_change=False, dry_run=args.dry_run,
                  authentication="not_checked", display="not_checked", account_access_tested=False, model_called=False)
    try:
        perform(args, report)
        report["ok"] = True
    except Problem as exc:
        report["error"] = str(exc)
    except subprocess.TimeoutExpired:
        report["error"] = "環境検査が時間切れです。Codex CLI、Git と Python を確認してください"
    except sqlite3.Error:
        report["error"] = "既存の作業 DB を安全に確認できません。状態と版を確認してください"
    except (OSError, ValueError, RuntimeError) as exc:
        report["error"] = f"配布物、導入先とアクセス権を確認してください（{type(exc).__name__}）"
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        display(report)
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
