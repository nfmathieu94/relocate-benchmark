# tests/test_caller_mode.py
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.caller_mode import adapter_dir, adapter_key, caller_mode  # noqa: E402


class CallerModeTest(unittest.TestCase):
    """Same adapter rule as pipeline/config_env.py (_adapter_key, _adapter)."""

    def test_adapter_key(self):
        cases = [({"adapter": "callers/relocate3"}, "x", "relocate3"),
                 ({"adapter": "./callers/frozen/"}, "x", "frozen"),
                 ({"adapter_type": "frozen", "adapter": "callers/frozen-v2"}, "x", "frozen"),
                 ({}, "frozen", "frozen"),           # default adapter dir callers/<caller>
                 ({"adapter": ""}, "relocate2", "relocate2")]
        for block, caller, key in cases:
            with self.subTest(block=block, caller=caller):
                self.assertEqual(adapter_key(block, caller), key)

    def test_modes(self):
        cases = [({"adapter": "callers/relocate3"}, "rt3", "run"),
                 ({"adapter": "callers/frozen-like"}, "rt3", "run"),
                 ({"adapter": "callers/frozen"}, "rt2-frozen", "frozen"),
                 ({"adapter_type": "frozen", "adapter": "callers/frozen-v2"}, "f2", "frozen"),
                 ({}, "frozen", "frozen"),
                 ({"adapter": "callers/relocate3-replay", "replay_manifest": ""}, "r", "replay"),
                 ({"adapter": "callers/frozen", "replay_manifest": "m.json"}, "r", "replay")]
        for block, caller, mode in cases:
            with self.subTest(block=block, caller=caller):
                self.assertEqual(caller_mode(block, caller), mode)

    def test_adapter_dir(self):
        cases = [({"adapter": "callers/relocate3-checkpoint-213a0df", "adapter_type": "relocate3"},
                  "x", "callers/relocate3-checkpoint-213a0df"),
                 ({}, "relocate2", "callers/relocate2"),
                 ({"adapter": ""}, "relocate2", "callers/relocate2")]
        for block, caller, path in cases:
            with self.subTest(block=block, caller=caller):
                self.assertEqual(adapter_dir(block, caller), path)


if __name__ == "__main__":
    unittest.main()
