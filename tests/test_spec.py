import copy
import unittest
from solharness.common import Problem, decode
from solharness.spec import normalize, ready_batch, ancestors, is_writer, response, schema


def change():
    return {"intent": "負数の計算を直す", "requirements": {"R1": "負数も保存する"},
            "workflow": "fix", "constraints": ["公開 API を保つ"],
            "checks": [{"id": "unit", "argv": ["python3", "-B", "test.py"], "covers": ["R1"]}]}


def answer(**kwargs):
    return {"outcome": "done", "summary": "checked", "records": [], "artifacts": [],
            "evidence": [{"requirement": "R1", "observation": "境界を比較", "source": "test.py:3"}],
            **kwargs}


class SpecTest(unittest.TestCase):
    def test_presets(self):
        original = change()
        spec = normalize(original)
        self.assertEqual(original, change())
        self.assertEqual([s["phase"] for s in spec["stages"]], ["implementation", "verification"])
        self.assertEqual(normalize(spec), spec)
        research = normalize(dict(original, workflow="research", checks=[]))
        self.assertFalse(any(is_writer(s) for s in research["stages"]))
        feature = normalize(dict(original, workflow="feature"))
        self.assertIn("architecture", [s["phase"] for s in feature["stages"]])

    def test_boundaries(self):
        for patch in ({"model": "another"}, {"intent": ""}, {"requirements": {}},
                      {"limits": {"parallel": True}}, {"limits": {"repairs": -1}},
                      {"limits": {"session_seconds": 0}}, {"unknown": None},
                      {"checks": []}, {"constraints": "ab"}, {"workflow": "other"},
                      {"requirements": {"../R": "x"}}, {"intent": "x" * 50000},
                      {"intent": "-----BEGIN " + "PRIVATE KEY-----"}):
            with self.subTest(patch=list(patch)), self.assertRaises(Problem):
                normalize(dict(change(), **patch))
        for patch in ({"argv": "echo $a"}, {"covers": ["R2"]}, {"argv": [""]},
                      {"argv": []}, {"sandbox": "danger-full-access"}, {"timeout": 0}):
            spec = change()
            spec["checks"][0].update(patch)
            with self.assertRaises(Problem):
                normalize(spec)
        for raw in ('{"a":2,"a":1}', 'NaN', 'not JSON'):
            with self.assertRaises(Problem):
                decode(raw)

    def test_reject_nonfinite_numbers_credential_like_flags_and_case_collisions(self):
        with self.assertRaises(Problem):
            decode("1e9999")
        for arg in ("--password", "--api-key"):
            spec = change()
            spec["checks"][0]["argv"] = ["tool", arg, "do-not-store"]
            with self.assertRaises(Problem):
                normalize(spec)
        spec = change()
        spec["checks"][0]["id"] = "Verification"
        with self.assertRaises(Problem):
            normalize(spec)
        with self.assertRaises(Problem):
            normalize(dict(change(), requirements={"sk-" + "x" * 32: "criterion"}))

    def test_cycles_unknown_edges_and_unverified_writer(self):
        writer = dict(id="w", phase="implementation", needs=[])
        verify = dict(id="v", phase="verification", needs=["w"])
        for stages in ([writer], [writer, writer, verify], [writer, dict(verify, needs=[])],
                       [writer, dict(verify, needs=["x"])], [dict(writer, needs=["v"]), verify],
                       [dict(writer, phase="run"), verify], [dict(writer, focus=["../a"]), verify],
                       [writer, verify, dict(writer, id="w2", needs=["v"])]):
            spec = change()
            del spec["workflow"]
            with self.subTest(stages=stages), self.assertRaises(Problem):
                normalize(dict(spec, stages=stages))

    def test_dag_only_parallelizes_readers(self):
        x = change()
        del x["workflow"]
        x["stages"] = [dict(id="a", phase="research"), dict(id="b", phase="analysis"),
                       dict(id="c", phase="implementation", needs=["a", "b"]),
                       dict(id="d", phase="debugging"), dict(id="e", phase="verification", needs=["c"])]
        spec = normalize(x)
        self.assertEqual(ancestors(spec, "e"), {"a", "b", "c"})
        self.assertEqual(ready_batch(spec, {}), ["a", "b"])
        self.assertEqual(ready_batch(spec, {"a": 1, "b": 2}), ["c"])
        self.assertEqual(ready_batch(spec, {"a": 1, "b": 2, "c": 3}), ["d", "e"])

    def test_strict_final_response_and_per_criterion_evidence(self):
        spec = normalize(change())
        self.assertFalse(schema()["additionalProperties"])
        self.assertEqual(response(answer(), spec, "verification"), answer())
        self.assertEqual(response(answer(evidence=[]), spec, "research")["outcome"], "done")
        for patch in ({"evidence": []}, {"artifacts": ["../../secrets"]}, {"artifacts": [".git/config"]},
                      {"records": [{"kind": "requirement", "text": "replace it", "source": "x"}]},
                      {"summary": ""}, {"outcome": "pass"}, {"approval": True}):
            with self.subTest(patch=patch), self.assertRaises(Problem):
                response(answer(**patch), spec, "verification")
        bad = copy.deepcopy(answer())
        bad["evidence"][0]["requirement"] = "not-in-spec"
        with self.assertRaises(Problem):
            response(bad, spec, "review")

    def test_tool_selection_is_explicit_and_path_bounded(self):
        source = change()
        del source["workflow"]
        source["checks"] = []
        for patch in ({"web_search": "network"}, {"images": ["/absolute.png"]}, {"images": ["x.py"]},
                      {"images": ["../x.png"]}, {"images": ["x.jpg"] * 5}):
            with self.subTest(patch=patch), self.assertRaises(Problem):
                normalize(dict(source, stages=[dict(id="r", phase="research", **patch)]))
        stage = {"id": "r", "phase": "research", "web_search": "cached", "images": ["UI/demo.png"]}
        actual = normalize(dict(source, stages=[stage]))
        self.assertEqual(actual["stages"][0]["images"], ["UI/demo.png"])
