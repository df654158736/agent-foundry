"""Exercise the real Git reader and delivery command on a disposable checkout."""
import argparse
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from foundry import quality
from foundry.evaluation import run


class DeliveryHistoryTests(unittest.TestCase):
    def test_delivery_detects_disappearing_multiturn_case(self):
        source = Path(__file__).resolve().parents[1]
        if not (source / ".git").exists():
            self.skipTest("requires the release Git history")
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
        with TemporaryDirectory() as tmp:
            clone = Path(tmp) / "repo"
            subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", source, clone], check=True)
            root = clone / "examples/dispatch"
            assets = root / "evals"
            parser = argparse.ArgumentParser()
            quality.configure(parser)

            def verify(folder, *flags):
                args = parser.parse_args(["verify", str(folder), "--mode", "fixture", *flags])
                output = io.StringIO()
                with redirect_stdout(output):
                    code = quality.execute(root, args)
                return code, json.loads(output.getvalue())

            with patch.dict(os.environ, FOUNDRY_BASELINE_COMMIT=revision):
                probes = json.loads((assets / "probes.json").read_text())
                (assets / "probes.json").write_text(json.dumps(probes[::-1]))
                folder, ok = run(root, True)
                self.assertTrue(ok)
                code, result = verify(folder)
                self.assertEqual((code, result["history"]), (0, "aligned"))
                self.assertEqual(result["pytest"]["state"], "disabled")
                self.assertEqual(verify(folder, "--baseline-commit", "0"*40)[0], 1)

                spec = json.loads((assets / "quality.json").read_text())
                cap, = spec["capabilities"]
                cap.update(id="single", normal="today")
                cases = json.loads((assets / "cases.json").read_text())
                one = next(c for c in cases if c["id"] == "paraphrase")
                cases = [c for c in cases if c["id"] != "shift"] + [one | {"id": "today"}]
                for probe in probes:
                    probe["capability"] = "single"
                for name, data in (("quality", spec), ("cases", cases), ("probes", probes)):
                    (assets / f"{name}.json").write_text(json.dumps(data))
                folder, ok = run(root, True)
                self.assertTrue(ok)
                code, result = verify(folder)
                self.assertEqual((code, result["history"]), (1, "changed"))
                self.assertEqual(result["differences"]["removed_cases"], ["shift"])
                self.assertEqual(result["differences"]["removed_capabilities"], ["window"])
                del os.environ["FOUNDRY_BASELINE_COMMIT"]
                code, result = verify(folder)
                self.assertEqual((code, result["history"]), (0, "disabled"))
