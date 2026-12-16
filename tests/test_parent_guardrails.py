"""Exercise temporal, budget and re-planning boundaries beyond the happy path."""
from solharness.common import Problem, as_bytes
from solharness.parent import authority, inspection, ledger, projects
from solharness.parent.assessment import assess
from solharness.parent.execution import candidates
from solharness.parent.human import panels, quoted
from test_parent import ProjectCase
from test_parent_contract import choice, facts, plan


def note(value="未確認の入力形式", **patch):
    return dict({"text": value, "ref": "reader.py:80", "source": "observation", "kind": "finding"}, **patch)


class Boundaries(ProjectCase):
    def brief(self):
        return inspection.brief(self.store, "demo", self.runtime)

    def test_multiple_milestones_reserve_and_verify_integrated_result(self):
        trace = {"id": "learn", "strategy": "diagnose", "goal": "調査", "optional": True}
        final = {"id": "all", "strategy": "audit", "goal": "統合検証", "needs": ["fix"]}
        self.prepare(plan(steps=[trace, *plan()["steps"], final], limits={"max_sessions": 4}))
        self.assertEqual(self.brief()["ready"], ["fix"])
        with self.assertRaises(Problem):
            self.dispatch("learn")
        with self.assertRaises(Problem):
            self.dispatch("all")
        first = self.dispatch()
        self.assertEqual(self.store.get(first)["spec"]["limits"]["max_sessions"], 2)
        self.run_job()
        self.assess()
        self.assertFalse(self.brief()["completed"])
        self.assertEqual(self.brief()["ready"], ["all"])
        last = self.dispatch("all")
        self.assertNotEqual(first, last)
        self.run_job()
        self.assess()
        self.assertEqual(self.brief()["spent"], {"sessions": 4, "checks": 2, "tokens": 44, "unknown": 0})
        self.assertEqual(self.project()["closure"]["job"], last)
        self.assertTrue(self.brief()["completed"])
        (self.repo / "fixed.txt").write_text("changed unexpectedly")
        self.assertFalse(self.brief()["completed"])
        self.assertEqual(self.brief()["next"], "inspect_and_replan")

    def test_read_only_report_is_not_a_claim_of_fixed_code(self):
        self.prepare(plan(steps=[{"id": "audit", "strategy": "review", "goal": "評価のみ"}],
                          checks=[], protected=[]))
        self.dispatch("audit")
        self.run_job()
        with self.assertRaises(Problem):
            self.assess(ready_to_release=True)
        self.assess()
        self.assertTrue(self.brief()["completed"])
        self.assertEqual(self.brief()["disposition"], "report")
        self.assertFalse(self.project()["closure"]["verified"])
        self.assertFalse(self.brief()["release_authorized"])
        self.assertFalse((self.repo / "fixed.txt").exists())

    def test_cumulative_token_and_unknown_usage_stop_more_calls(self):
        self.prepare(plan(limits={"max_tokens": 10}))
        self.dispatch()
        job = self.run_job()
        self.assertEqual((job["state"], job["reason"]), ("blocked", "budget"))
        assess(self.store, self.fence(), {"verdict": "reject", "reason": "予算切れ"}, self.runtime)
        self.assertEqual(candidates(self.project()), [])
        with self.assertRaisesRegex(Problem, "token"):
            projects.propose(self.store, self.fence(), plan(limits={"max_tokens": 8}), reason="rebase")
        projects.propose(self.store, self.fence(), plan(limits={"max_tokens": 30}), reason="上限を見直す")
        self.authorize()
        key = self.dispatch()
        self.assertEqual(self.store.get(key)["spec"]["limits"]["max_tokens"], 19)
        previous = self.runtime.session
        def missing(*args):
            report = previous(*args)
            del report["usage"]
            return report
        self.runtime.session = missing
        self.assertEqual(self.run_job()["reason"], "budget")
        self.assertEqual(self.brief()["spent"]["unknown"], 1)

    def test_used_note_correction_fences_the_current_child(self):
        self.prepare()
        old = projects.record(self.store, self.fence(), note())["seq"]
        self.dispatch(notes=[old])
        projects.record(self.store, self.fence(), note("仕様と異なる", kind="correction", supersedes=old))
        self.assertIsNone(self.project()["grant"])
        with self.assertRaises(Problem):
            self.run_job()
        self.assertEqual(ledger.detail(self.store, "demo", old)["data"]["text"], "未確認の入力形式")

    def test_request_change_supersedes_old_questions_and_old_context(self):
        self.prepare()
        old = projects.record(self.store, self.fence(), note())["seq"]
        projects.ask(self.store, self.fence(), [choice()])
        authority.operator_decision(self.store, "demo", self.fence().at, "empty", lambda _: "delegate")
        projects.intervene(self.store, self.fence(), "amend", {"request": "別の目的", "reason": "新方針"})
        with self.assertRaises(Problem):
            projects.resolve(self.store, self.fence(), "choose", {"id": "empty", "index": 0, "reason": "以前"})
        self.assertEqual(self.brief()["open_questions"], 0)
        projects.propose(self.store, self.fence(), plan(steps=[
            {"id": "look", "strategy": "review", "goal": "新規"}], checks=[]), reason="新方針")
        self.authorize()
        with self.assertRaises(Problem):
            self.dispatch("look", notes=[old])

    def test_long_working_set_is_bounded_but_traceable(self):
        for n in range(18):
            projects.record(self.store, self.fence(), note(f"{n} " + "観測" * 530, kind="risk"))
        status = self.brief()
        self.assertEqual(status["risks"], 18)
        self.assertLessEqual(len(as_bytes(status)), inspection.BRIEF_BYTES)
        page = inspection.show(self.store, "demo", "memory", 0, 8)
        self.assertTrue(page["more"])
        tail = inspection.show(self.store, "demo", "memory", page["next"], 10)
        self.assertEqual(len(tail["memory"]), 10)
        self.assertFalse(tail["more"])
        self.assertNotIn("観測" * 100, str(status))

    def test_no_repeat_consent_for_an_unchanged_live_proposal(self):
        self.prepare()
        seq = self.project()["seq"]
        projects.propose(self.store, self.fence(), plan(), reason="same")
        self.assertEqual(self.project()["seq"], seq)
        self.assertTrue(self.project()["grant"])

    def test_operator_sees_removals_and_escaped_untrusted_newlines(self):
        self.prepare()
        projects.propose(self.store, self.fence(), plan(constraints=[]), reason="preview")
        offer = authority.offer(self.store, self.project(), self.runtime)
        tabs = dict(panels(offer))
        self.assertIn("公開 API を保つ", tabs["前回との差分"])
        self.assertIn("制約", tabs["実行の確認"])
        self.assertIn("test.py", tabs["実行の確認"])
        self.assertNotIn("\n", quoted("text\nnext"))
        self.assertNotIn("\u202e", quoted("spoof\u202e"))

    def test_refresh_is_possible_only_after_material_input_drift(self):
        self.prepare()
        def refresh():
            return projects.propose(self.store, self.fence(), plan(), reason="現物に追従",
                                    refresh=True, runtime=self.runtime)
        with self.assertRaisesRegex(Problem, "unchanged"):
            refresh()
        self.runtime.version = "new"
        self.assertEqual(refresh()["revision"], 2)
        with self.assertRaises(Problem):
            self.dispatch()
        self.authorize()
        (self.repo / "external").write_text("new")
        self.assertFalse(self.brief()["fresh"])
        self.assertEqual(refresh()["revision"], 3)
        self.assertIsNone(self.project()["grant"])

    def test_controlled_assumptions_and_advisory_corrections(self):
        self.prepare()
        with self.assertRaises(Problem):
            projects.record(self.store, self.fence(), note(kind="assumption", source="assumption"))
        old = projects.record(self.store, self.fence(), note(kind="assumption", source="assumption",
                                                              revisit="対照が失敗したら撤回"))["seq"]
        projects.record(self.store, self.fence(), note("誤り", kind="correction", supersedes=old))
        self.assertTrue(self.project()["grant"])
        with self.assertRaises(Problem):
            self.dispatch(notes=[old])

    def test_cancelling_cannot_clear_an_unexpected_agent_fault(self):
        from solharness.runner import UnexpectedAgent
        self.prepare()
        self.dispatch()

        def wrong_agent(*args):
            raise UnexpectedAgent("unexpected agent topology")

        self.runtime.session = wrong_agent
        self.assertEqual(self.run_job()["reason"], "unexpected_agent")
        projects.intervene(self.store, self.fence(), "stop", {"reason": "通信を止める"})
        assess(self.store, self.fence(), {"verdict": "abandon", "reason": "調査が必要"}, self.runtime)
        self.assertIsNone(self.project()["grant"])
        with self.assertRaises(Problem):
            self.dispatch()

    def test_do_not_prompt_for_execution_if_every_step_waits_on_a_choice(self):
        projects.propose(self.store, self.fence(), plan())
        projects.ask(self.store, self.fence(), [choice()])
        self.assertEqual(self.brief()["next"], "resolve_decision")
        self.assertEqual(self.brief()["approval_event"], None)

    def test_operator_hold_survives_parent_handoff_and_pending_work(self):
        self.prepare()
        self.dispatch()
        def stop():
            authority.operator_stop(self.store, "demo", self.fence().at, lambda _: "hold")
        job = self.run_job(started=stop)
        self.assertEqual(job["state"], "paused")
        ledger.take(self.store, ledger.Fence("demo", "backup", self.fence().at))
        self.assertEqual(self.brief()["next"], "await_operator_resume")
        with self.assertRaises(Problem):
            self.run_job(resume=True)
        with self.assertRaises(Problem):
            projects.intervene(self.store, self.fence(), "proceed", {"reason": "restart"})
        authority.operator_stop(self.store, "demo", self.fence().at, lambda _: "proceed")
        self.assertEqual(self.brief()["next"], "resume")
        self.assertEqual(self.run_job(resume=True)["state"], "complete")

    def test_pause_the_project_between_milestones(self):
        self.prepare()
        projects.intervene(self.store, self.fence(), "hold", {"reason": "次の指示を待つ"})
        self.assertEqual(self.brief()["next"], "on_hold")
        self.assertEqual(self.brief()["ready"], [])
        with self.assertRaises(Problem):
            self.dispatch()
        projects.intervene(self.store, self.fence(), "proceed", {"reason": "作業を再開"})
        self.dispatch()

    def test_operator_sees_critical_facts_before_long_untrusted_text(self):
        projects.intervene(self.store, self.fence(), "amend", {"request": "長" * 18000, "reason": "詳細追加"})
        projects.propose(self.store, self.fence(), plan())
        offer = authority.offer(self.store, self.project(), self.runtime)
        summary = panels(offer)[0][1]
        self.assertLess(summary.index("OpenAI"), summary.index("長" * 80))
        self.assertLess(summary.index("fixed.txt"), summary.index("長" * 80))
        self.assertIn("親による原依頼の読み取り", summary)

    def test_check_only_interruptions_also_consume_an_execution_allowance(self):
        self.prepare()
        self.dispatch()
        def interrupt(_, phase):
            if phase == "unit":
                projects.intervene(self.store, self.fence(), "pause", {"reason": "検査中の中断"})
        self.runtime.mutate = interrupt
        self.assertEqual(self.run_job()["state"], "paused")
        self.assertEqual(self.run_job(resume=True)["state"], "paused")
        self.assertEqual(self.run_job(resume=True)["reason"], "budget")
        self.assertEqual(len(self.runtime.checked), 2)

    def test_admission_reconstructs_the_contract_even_if_child_digest_is_consistent(self):
        from solharness.common import digest
        self.prepare()
        job_id = self.dispatch()
        # Simulate a buggy materializer producing a consistent child with an extra check.
        with self.store.edit(job_id) as (_, job):
            job["spec"]["checks"].append(dict(job["spec"]["checks"][0], id="extra"))
            job["managed"]["spec_digest"] = digest(job["spec"])
        with self.assertRaises(Problem):
            self.run_job()
        self.assertFalse(self.runtime.prompts)

    def test_authority_record_reconstructs_exact_reviewed_data_after_withdrawal(self):
        from solharness.common import digest
        self.prepare()
        approved = self.project()["grant"]
        projects.intervene(self.store, self.fence(), "withdraw", {"reason": "依頼終了"})
        history = ledger.detail(self.store, "demo", approved["event"])
        self.assertEqual(history["channel"], "operator")
        self.assertEqual(digest(history["data"]["reviewed"]), approved["digest"])
        self.assertEqual(history["data"]["reviewed"]["destination"]["workspace"], str(self.repo))
        self.assertEqual(history["data"]["reviewed"]["scope"]["request"], self.original)
        self.assertEqual(self.brief()["authorization"], "withdrawn")

    def test_origin_tags_challenge_assumptions_without_leaking_the_prior_conclusion(self):
        self.prepare(plan(requirements={"R1": {"criterion": "負数も保存", "source": "assumption",
                                              "ref": "writer rationale belongs outside independent review"}}))
        self.dispatch()
        self.run_job()
        writer, verifier = [prompt for _, prompt in self.runtime.prompts]
        for current in writer, verifier:
            self.assertIn('"source":"assumption"', current)
        self.assertIn("writer rationale", writer)
        self.assertNotIn("writer rationale", verifier)

    def test_choice_delegation_does_not_float_to_another_approved_plan(self):
        self.prepare()
        projects.ask(self.store, self.fence(), [choice(decision=facts(impacts=["reserved"]))])
        authority.operator_decision(self.store, "demo", self.fence().at, "empty", lambda _: "delegate")
        projects.propose(self.store, self.fence(), plan(constraints=["新しい表示規約"]), reason="表示規約の変更")
        self.authorize()
        with self.assertRaises(Problem):
            projects.resolve(self.store, self.fence(), "choose",
                             {"id": "empty", "index": 0, "reason": "以前の権限"})
        self.assertEqual(self.brief()["next"], "resolve_decision")

    def test_a_review_can_deliver_defects_without_declaring_the_software_correct(self):
        from solharness.control import summary
        from test_spec import answer
        self.prepare(plan(steps=[{"id": "audit", "strategy": "review", "goal": "レビュー限定"}],
                          checks=[], protected=[]))
        self.dispatch("audit")
        self.runtime.reports["review"] = [answer(outcome="changes_requested", summary="保存時に符号が消失")]
        current = self.run_job()
        self.assertEqual(current["state"], "complete")
        aid = current["done"]["review"]
        result = summary(self.store, current["id"], runtime_id=self.runtime.identity(self.repo))
        self.assertFalse(result["verified"])
        self.assertEqual(result["problems"][0]["outcome"], "changes_requested")
        self.assertTrue(result["reports"][0]["current"])
        self.assertEqual(self.store.attempt(current["id"], aid)["result"]["outcome"], "changes_requested")
        with self.assertRaises(Problem):
            self.assess(risks=[])
        self.assess(risks=["保存時の符号消失が残る"])
        self.assertTrue(self.brief()["completed"])
        self.assertEqual(self.brief()["disposition"], "report")
        self.assertEqual(self.brief()["review_findings"], 1)
        self.assertFalse(self.brief()["ready_to_release"])

    def test_review_finding_blocks_change_delivery(self):
        from test_spec import answer
        steps = [dict(plan()["steps"][0], strategy="refactor")]
        self.prepare(plan(steps=steps))
        self.dispatch()
        self.runtime.reports["review"] = [answer(outcome="changes_requested")]
        self.assertEqual(self.run_job()["state"], "blocked")
        self.assertFalse(self.brief()["completed"])
