import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class EntryTests(unittest.TestCase):
    def test_defaults_are_real_full_v2(self):
        from src.research.cli_parser import parse_cli_argv
        args = parse_cli_argv([])
        self.assertEqual((args.engine, args.mode, args.data_identity), ('v2', 'both', 'real'))

    def test_legacy_is_rejected(self):
        from src.research.cli_parser import parse_cli_argv, CliValidationError
        with self.assertRaises((SystemExit, CliValidationError)):
            parse_cli_argv(['--engine', 'legacy'])

    def test_import_does_not_load_legacy_analysis(self):
        proc = subprocess.run([sys.executable, '-c',
            "import main,sys; assert not any(x.startswith(('src.factors','src.agents.portfolio_manager','src.agents.risk_manager','agents.portfolio_manager')) for x in sys.modules)"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
