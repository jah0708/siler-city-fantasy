'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawnSync} = require('node:child_process');

test('An incomplete run must not count as a pass', t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'check-runner-'));
  t.after(() => fs.rmSync(dir, {recursive: true, force: true}));
  const folder = path.join(dir, 'harness');
  fs.mkdirSync(folder);
  fs.copyFileSync(path.join(__dirname, 'run.cjs'), path.join(folder, 'run.cjs'));
  function attempt(source, expected) {
    fs.writeFileSync(path.join(folder, 'checks.cjs'), source);
    const p = spawnSync(process.execPath, ['harness/run.cjs'], {
      cwd: dir, encoding: 'utf8', timeout: 15000, windowsHide: true
    });
    assert.ifError(p.error);
    assert.equal(p.status, expected, p.stdout + p.stderr);
    if (expected) assert.match(p.stderr, /STOP:/);
  }
  attempt('// No examples here', 1);
  const first = 'console.log("test_postseason passed 6");';
  attempt(first, 1);
  attempt(first + 'console.log("test_harness passed 2");', 1);
  attempt(first + 'console.log("test_harness passed 3");', 0);
});
