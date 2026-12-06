"""Candidate load refusals."""
from uuid import uuid4
import unittest
from pathlib import Path

from reference import RuleSet


class CandidateTests(unittest.TestCase):
    def test_unknown_step_refused_at_load(self):
        folder = Path(__file__).resolve().parent / "candidates"
        module = folder / f"unknown-{uuid4().hex}.py"
        try:
            module.write_text('STEPS = {"unknown-step": lambda: None}\n')
            with self.assertRaisesRegex(ValueError, r"^UNKNOWN_CANDIDATE_STEP: unknown-step$"):
                RuleSet(module.stem)
        finally:
            module.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
