"""Exercise the two VS Code profiles using only synthetic files."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from changes import commit, encode, receipt
from formats import Problem
from profiles import destinations
from setup_service import HISTORY, RECORD, profile_plan, undo


class SharedSkillTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve()
        self.root = folder / "service"
        self.root.mkdir()
        self.targets = destinations(self.root, folder / "profile")
        self.skill = self.targets["copilot"].skill
        self.assertEqual(self.skill, self.targets["vscode"].skill)
        self.v1 = {"SKILL.md": b"first", "references/guide.md": b"old"}
        self.v2 = {"SKILL.md": b"second", "references/guide.md": b"new"}

    def plan(self, host, payload, history):
        return profile_plan(self.targets[host], self.root / "MCP", payload, history)

    def publish(self, host, payload, history):
        edits = self.plan(host, payload, history)
        rows = [receipt(change, host, key) for key, change in edits.items()]
        commit(edits.values())
        return rows

    def test_both_profiles_can_upgrade_the_same_files_and_undo_once(self):
        # A combined install records each shared file under the first host only.
        first = self.publish("copilot", self.v1, [])
        first += self.publish("vscode", self.v1, [first])
        self.assertEqual(len(first), len(self.v1) + 2)
        configs = {self.targets[k].config: self.targets[k].config.read_bytes()
                   for k in ("copilot", "vscode")}
        plan = self.plan("vscode", self.v2, [first])
        self.assertEqual(set(plan), set(self.v2))
        self.assertEqual(plan, self.plan("copilot", self.v2, [first]))
        second = self.publish("vscode", self.v2, [first])
        history = [first, second]
        for host in ("copilot", "vscode"):
            self.assertEqual(self.plan(host, self.v2, history), {})
            self.assertEqual(set(self.plan(host, self.v1, history)), set(self.v1))
        raw = encode(history)
        (self.root / RECORD).write_bytes(b"{}")
        (self.root / HISTORY).write_bytes(raw)
        result = undo(self.root, self.targets, history, raw, self.v2, [], lambda _: None)
        self.assertEqual(result["changed"], len(self.v2))
        self.assertEqual((self.root / HISTORY).read_bytes(), encode([first]))
        for name, original in self.v1.items():
            self.assertEqual((self.skill / name).read_bytes(), original)
        for path, original in configs.items():
            self.assertEqual(path.read_bytes(), original)

    def test_adding_other_profile_and_protecting_manual_edits(self):
        first = self.publish("vscode", self.v1, [])
        original = self.targets["vscode"].config.read_bytes()
        second = self.publish("copilot", self.v2, [first])
        self.assertEqual(self.targets["vscode"].config.read_bytes(), original)
        self.assertTrue(self.targets["copilot"].config.is_file())
        # Even bytes seen in an old receipt are a local change after a newer write.
        edited = self.skill / "SKILL.md"
        edited.write_bytes(self.v1["SKILL.md"])
        for host in ("copilot", "vscode"):
            with self.assertRaises(Problem):
                self.plan(host, self.v2, [first, second])
        self.assertEqual(edited.read_bytes(), self.v1["SKILL.md"])

    def test_only_matching_shared_skill_receipts_count(self):
        rows = self.publish("vscode", self.v1, [])
        for change in ({"host": "cursor"}, {"key": "config"}, {"key": "references/guide.md"},
                       {"path": str(self.root / "other/SKILL.md")}):
            altered = [dict(r, **change) if r["key"] == "SKILL.md" else r for r in rows]
            with self.subTest(change=change), self.assertRaises(Problem):
                self.plan("copilot", self.v2, [altered])


if __name__ == "__main__":
    unittest.main()
