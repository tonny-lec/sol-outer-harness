"""Decision boundaries and milestone compilation. No provider, filesystem or model."""
import unittest

from solharness.common import Problem
from solharness.parent.policy import decide, question
from solharness.parent.contract import compile_plan, material_changes


def facts(**updates):
    return dict({"action": "technical", "intent": "derived", "authority": "within",
                 "knowledge": "known", "impacts": ["local"], "reversible": True,
                 "verifiable": True, "delay": "medium", "attention": "medium"}, **updates)


def choice(**updates):
    return dict({"id": "empty", "blocks": ["fix"], "subject": "空欄を許すか",
                 "why": "契約上の空欄の扱いは製品の選択", "delay_effect": "入力欄の確定が待ちになる",
                 "decision": facts(knowledge="preference", impacts=["product"]),
                 "checked": {"spec": "未規定", "code": "ui.py:80 と呼出元 app.py:34",
                             "history": "過去判断なし", "primary": "仕様書 3.2", "probe": "保存は可能"},
                 "options": [{"choice": "拒否", "impact": "現行の表示を維持"},
                             {"choice": "許容", "impact": "空欄の再編集が必要"}],
                 "recommend": 0, "reason": "既存顧客の入力を変えない"}, **updates)


def plan(**updates):
    return dict({"objective": "負数の保存を直す", "constraints": ["公開 API を保つ"],
                 "requirements": {"R1": {"criterion": "負数も保存する", "source": "request",
                                         "ref": "初回の依頼"}},
                 "steps": [{"id": "fix", "strategy": "fix", "goal": "保存処理を修正",
                            "writes": ["fixed.txt"]}],
                 "limits": {"max_sessions": 8, "repairs": 0},
                 "protected": ["test.py"],
                 "checks": [{"id": "unit", "argv": ["python3", "-B", "test.py"],
                             "expect": "PASS", "covers": ["R1"]}]}, **updates)


class Decisions(unittest.TestCase):
    def route(self, expected, **updates):
        result = decide(facts(**updates))
        self.assertEqual(result["route"], expected)
        self.assertIs(result["authorizes_execution"], False)

    def test_discoverable_ambiguity_and_technical_difficulty_are_not_product_questions(self):
        self.route("investigate", intent="unclear", knowledge="discoverable")
        self.route("decide", impacts=["wide"])
        self.route("investigate", verifiable=False)
        self.route("assume", knowledge="uncertain", delay="high")
        self.route("defer", knowledge="uncertain", delay="low", attention="high")
        self.route("ask", knowledge="preference", attention="high")
        self.route("ask", impacts=["privacy"])
        self.route("ask", reversible=False, attention="high", delay="high")

    def test_permission_is_never_an_inference(self):
        for action in ("schema_break", "model_run", "external_write", "dependency_add", "security_change"):
            self.route("approval", action=action)
        self.route("approval", authority="outside")
        self.route("deny", authority="forbidden", impacts=["external"])
        self.route("deny", action="authorization_skip", delay="high")
        with self.assertRaises(Problem):
            decide(facts(approved=True))
        with self.assertRaises(Problem):
            decide(facts(action="unknown"))

    def test_questions_require_comparison_and_prior_investigation(self):
        self.assertEqual(question(choice())["id"], "empty")
        for patch in ({"checked": {}}, {"options": []}, {"recommend": 2},
                      {"decision": facts()}, {"authorizes": True}):
            with self.subTest(patch=patch), self.assertRaises(Problem):
                question(choice(**patch))


class Contract(unittest.TestCase):
    def test_compiles_choices_and_full_final_verification(self):
        steps = [{"id": "learn", "strategy": "diagnose", "goal": "切り分け", "optional": True},
                 {"id": "api", "strategy": "fix", "goal": "保存", "writes": ["api"]},
                 {"id": "all", "strategy": "verify", "goal": "統合テスト", "needs": ["api"]}]
        doc = compile_plan(plan(steps=steps))
        self.assertEqual(doc["final"], "all")
        self.assertEqual(doc["kind"], "change")
        self.assertEqual(doc["steps"]["api"]["spec"]["stages"][0]["writes"], ["api"])
        self.assertEqual(doc["steps"]["all"]["spec"]["checks"][0]["id"], "unit")
        self.assertEqual(doc["steps"]["learn"]["spec"]["checks"], [])
        self.assertEqual(doc["required_sessions"], 3)
        self.assertEqual(material_changes(doc, doc), [])
        steps[-1]["needs"] = []
        with self.assertRaises(Problem):
            compile_plan(plan(steps=steps))

    def test_read_only_and_critical_changes(self):
        doc = compile_plan(plan(steps=[{"id": "read", "strategy": "review", "goal": "回帰を評価"}],
                                protected=[], checks=[]))
        self.assertEqual(doc["kind"], "report")
        before = compile_plan(plan())
        after = compile_plan(plan(constraints=[]))
        self.assertIn("constraints", material_changes(before, after))
        self.assertIn("checks", material_changes(before, doc))

    def test_unknown_permission_and_success_shortcuts_are_rejected(self):
        fix = plan()["steps"][0]
        for patch in ({"approved": True}, {"checks": []}, {"limits": {"max_sessions": 1}},
                      {"steps": [dict(fix, writes=[])]}, {"steps": [dict(fix, needs=["fix"])]},
                      {"steps": [dict(fix, optional=True)]},
                      {"steps": [dict(fix, strategy="review")]},
                      {"checks": [dict(plan()["checks"][0], expect=None)]},
                      {"requirements": {"R1": {"criterion": "ok", "ref": "I say", "source": "approval"}}}):
            with self.subTest(patch=patch), self.assertRaises(Problem):
                compile_plan(plan(**patch))

    def test_named_checks_cannot_directly_request_a_second_agent_or_publish(self):
        controls = (["git", "diff", "--check"], ["python3", "-B", "test.py"], ["npm", "test"])
        forbidden = (["git", "push"], ["/usr/bin/git", "commit"], ["codex", "exec", "other"],
                     ["sol", "run", "other"], ["gh", "pr", "merge"], ["npm", "publish"])
        for argv in controls:
            compile_plan(plan(checks=[dict(plan()["checks"][0], argv=argv)]))
        for argv in forbidden:
            with self.subTest(argv=argv), self.assertRaises(Problem):
                compile_plan(plan(checks=[dict(plan()["checks"][0], argv=argv)]))
