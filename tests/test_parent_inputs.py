"""Every public object must be validated or rejected with a safe error."""
from copy import deepcopy
import itertools
from pathlib import Path
import unittest

from solharness.common import Problem, decode, encode
from solharness.parent.contract import compile_plan
from solharness.parent.policy import APPROVAL, DENIED, decide, question
from test_parent_contract import choice, facts

ROOT = Path(__file__).resolve().parents[1]


def paths(node):
    if isinstance(node, (dict, list)):
        for key in node if isinstance(node, dict) else range(len(node)):
            yield (key,)
            for path in paths(node[key]):
                yield (key, *path)


class ParentInput(unittest.TestCase):
    def test_invalid_types_at_each_depth(self):
        examples = sorted(ROOT.glob("parent/examples/*.json"))
        self.assertTrue(examples)
        targets = [(question, choice()), (decide, facts())]
        targets += [(compile_plan, decode(p.read_bytes())) for p in examples]
        values = [None, {}, [], False, 5, "", ["bad"], {"approved": True}, "\ud800"]
        rejected = accepted = 0
        for call, original in targets:
            call(original)
            for route, replacement in itertools.product(paths(original), values):
                value = deepcopy(original)
                here = value
                for key in route[:-1]:
                    here = here[key]
                here[route[-1]] = replacement
                try:
                    result = call(value)
                except Problem:
                    rejected += 1
                else:
                    self.assertTrue(encode(result).encode("utf-8"))
                    accepted += 1
        self.assertGreater(rejected, 1000)
        self.assertGreater(accepted, 0)

    def test_prohibition_and_approval_have_priority_over_every_advisory_setting(self):
        for actions, label in ((APPROVAL, "approval"), (DENIED, "deny")):
            for action in actions:
                for uncertainty in ("discoverable", "uncertain", "known", "preference"):
                    route = decide(facts(action=action, knowledge=uncertainty, attention="high",
                                         delay="high", impacts=["local"], verifiable=True))
                    self.assertEqual(route["route"], label)
                    self.assertFalse(route["authorizes_execution"])
        self.assertFalse(DENIED & APPROVAL)
