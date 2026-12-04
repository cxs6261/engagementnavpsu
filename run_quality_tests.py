"""Run quality regressions plus earlier answer/retrieval regressions without pytest."""
import importlib
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
MODULES = ['test_quality_answers', 'test_quality_routing', 'test_quality_evaluation',
           'test_quality_refresh', 'test_audience', 'test_light_search', 'test_light_http',
           'test_light_chroma', 'test_speed_feedback', 'test_record_pipeline']


def main():
    suite = unittest.TestSuite()
    loader = unittest.TestLoader()
    for name in MODULES:
        suite.addTests(loader.loadTestsFromName(name))
    for name in ('test_answer', 'test_hybrid_search'):
        module = importlib.import_module(name)
        for key, value in vars(module).items():
            if key.startswith('test_') and callable(value):
                suite.addTest(unittest.FunctionTestCase(value))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    passed = result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped)
    print(f'Result: {passed} passed; {len(result.skipped)} skipped; {len(result.failures) + len(result.errors)} failed.')
    print('Skipped integration tests need the installed scraper/Chroma dependencies. This is not a live model quality or latency benchmark.')
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
