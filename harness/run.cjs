'use strict';
// Development-only. Keep project decisions, tests and release authority in this repository.
const fs = require('node:fs');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const target = 'main';
const root = path.resolve(__dirname, '..');
const [mode = 'check', topic, ...paths] = process.argv.slice(2);
function requireThat(ok, why) { if (!ok) throw new Error(why); }
function git(cwd, ...args) {
  const r = spawnSync('git', args, {cwd, encoding: 'utf8', windowsHide: true,
    env: {...process.env, GIT_TERMINAL_PROMPT: '0'}, timeout: 30000, maxBuffer: 8388608});
  requireThat(!r.error && r.status === 0, 'Git ' + args[0] + ' failed. Check the checkout, history and access.');
  return r.stdout.trimEnd();
}
const here = (...args) => git(root, ...args);
const state = (dir, name) => path.join(git(dir, 'rev-parse', '--absolute-git-dir'), 'harness-' + name + '.json');
const read = name => JSON.parse(fs.readFileSync(state(root, name), 'utf8'));
const save = (dir, name, data) => fs.writeFileSync(state(dir, name), JSON.stringify(data, null, 2) + '\n');
function check() {
  // A process can exit successfully without running any examples.
  const env = {...process.env};
  delete env.NODE_TEST_CONTEXT;
  const r = spawnSync(process.execPath, ['--test-reporter=tap', path.join(__dirname, 'checks.cjs')],
    {cwd: root, env, windowsHide: true, timeout: 120000, encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'inherit'], maxBuffer: 8388608});
  if (r.stdout) process.stdout.write(r.stdout);
  requireThat(!r.error && r.status === 0, 'Project examples failed or timed out. Fix the cause before retrying.');
  const lines = r.stdout.split(/\r?\n/);
  for (const [suite, minimum] of [['test_postseason', 6], ['test_harness', 3]]) {
    const counts = lines.filter(line => line.startsWith(suite + ' passed '));
    requireThat(counts.length === 1 && Number(counts[0].split(' ')[2]) >= minimum,
      'Missing completed examples in ' + suite + '. Expected at least ' + minimum + '.');
  }
}
function upstream() {
  const ref = 'refs/heads/' + target;
  const sha = here('ls-remote', '--exit-code', 'origin', ref).split(/\s+/)[0];
  requireThat(/^[a-f0-9]{40,64}$/.test(sha), 'Cannot confirm the target revision.');
  requireThat(here('rev-parse', '--verify', 'refs/remotes/origin/' + target) === sha,
    'Target changed. Fetch origin, reconcile in a fresh worktree and recheck.');
  return sha;
}
function start() {
  requireThat(/^[a-z0-9][a-z0-9-]{0,48}$/.test(topic || ''), 'Use a short lowercase topic with letters, digits or hyphens.');
  requireThat(paths.length && paths.every(p => /^[A-Za-z0-9_.@+/()\[\] -]+$/.test(p) &&
    !p.startsWith('/') && !p.replace(/\/$/, '').split('/').some(s => !s || ['.', '..', '.git'].includes(s))),
    'List specific relative files or folders. Use forward slashes and end folders with /.');
  const base = upstream();
  const branch = 'work/' + topic;
  const dir = path.join(path.dirname(root), path.basename(root) + '-' + topic);
  requireThat(!fs.existsSync(dir), 'The proposed folder already exists. Pick another topic.');
  here('worktree', 'add', '-b', branch, dir, base);
  save(dir, 'scope', {target, base, branch, paths});
  console.log('Work only in ' + dir + '. File list for local review: ' + paths.join(', '));
}
function inspect() {
  const s = read('scope');
  requireThat(s.target === target && here('branch', '--show-current') === s.branch,
    'Wrong worktree or branch. Return to the folder created by start.');
  requireThat(!here('status', '--porcelain', '-z', '--untracked-files=all'),
    'Uncommitted files remain. Review and commit only the intended work.');
  const head = here('rev-parse', 'HEAD');
  requireThat(s.base !== head, 'There is no new commit to check.');
  here('merge-base', '--is-ancestor', s.base, head);
  const changed = here('diff', '--no-renames', '--name-only', '-z', s.base, head).split('\0').filter(Boolean);
  requireThat(changed.length, 'No net changes to check.');
  const history = here('log', '--format=', '--name-only', '--no-renames', '--diff-merges=first-parent',
    '-z', s.base + '..' + head).split('\0').filter(Boolean);
  for (const file of new Set([...changed, ...history])) {
    requireThat(s.paths.some(p => p.endsWith('/') ? file.startsWith(p) : p === file),
      'A changed file falls outside the assigned scope. Split the work or review a new scope.');
    requireThat(!/(^|\/)(\.env(?!\.example$)(?:\.|$)|id_rsa$|credentials\.json$)|\.(pem|key|pfx|p12|dpapi)$/i.test(file),
      'A sensitive filename needs a separate review. Keep private files out of commits.');
  }
  here('diff', '--check', s.base, head);
  requireThat(upstream() === s.base, 'The proposed change is based on an older target. Reconcile and rerun.');
  return {...s, head, changed};
}
function run() {
  if (mode === 'start') return start();
  requireThat(!topic && ['check', 'review', 'gate'].includes(mode), 'Usage: node harness/run.cjs [check|start topic paths...|review|gate]');
  if (mode === 'check') {
    if (fs.existsSync(path.join(root, '.git'))) fs.rmSync(state(root, 'pass'), {force:true});
    return check();
  }
  const receipt = state(root, 'pass');
  if (mode === 'review') fs.rmSync(receipt, {force:true});
  const current = inspect();
  if (mode === 'review') {
    check();
    requireThat(JSON.stringify(inspect()) === JSON.stringify(current), 'Files or target moved during the run. Recheck.');
    save(root, 'pass', {current, checkedAt: new Date().toISOString()});
  }
  const result = read('pass');
  requireThat(JSON.stringify(result.current) === JSON.stringify(current), 'Stale test result. Run review again.');
  console.log('Local examples passed at ' + result.checkedAt + ' for ' + current.head + ' against ' + current.base);
  console.log('Check the full project tests, independent review and release authority separately. Nothing was merged or published.');
}
try { run(); } catch (err) {
  console.error('STOP: ' + (err.code === 'ENOENT' ? 'Missing file or local record. Start in an isolated worktree and run review before gate.' : err.message));
  process.exitCode = 1;
}
