'use strict';
const {execFileSync} = require('node:child_process');
const python = process.platform === 'win32' ? 'python' : 'python3';
for (const suite of ['test_postseason', 'test_harness']) {
  execFileSync(python, ['-B', '-c', [
    'import sys, unittest',
    'sys.path.insert(0, "tests")',
    'suite = unittest.defaultTestLoader.loadTestsFromName("' + suite + '")',
    'if not suite.countTestCases(): sys.exit("No tests found")',
    'result = unittest.TextTestRunner(verbosity=2).run(suite)',
    'if not result.wasSuccessful() or result.skipped or result.expectedFailures: sys.exit(1)',
    'print("' + suite + ' passed", result.testsRun)',
  ].join('\n')], {stdio: 'inherit', timeout: 45000, windowsHide: true});
}
