# Siler City Fantasy | How the playoff checks work

Run `node harness/run.cjs` from this folder's parent. Use Node 22 and Python 3.12 as in the project tests. The command uses invented teams, a scoreboard and each team's view of the same games. The real [import code](../scripts/league_hub.py) and [playoff comparison](../scripts/verify_postseason.py) process those examples. It never signs into Yahoo or changes a league.

| What we try | What must happen |
| --- | --- |
| All three feeds call the lower scorer the winner of a completed consolation game | The comparison reports a disagreement. Matching feeds alone cannot make that result trustworthy. |
| Change a final score from 129.75 to 129.76 on one team's copy | The comparison flags a difference of 0.01 points in week 15. |
| Remove fresh standings, then restore them | The ten old seeds stay unconfirmed until the fresh evidence agrees again. A seed determines bracket position. |
| Run the six existing playoff examples | Check both sides, official byes, missing or conflicting seeds, consolation labels and live scores. A bye means the team was explicitly excused from playing. A missing game alone cannot prove that. |

A passing test of a disagreement means the software **noticed** the invented mistake. It cannot certify today's league or show that the mobile bracket looks right. The check stops a failing test run. It does not change the importer's publication policy.

## When a check fails

Read the named example. Trace the week, seed and both matchup views before adjusting a calculation. Keep the last complete encrypted archive intact. Never paste real names, credentials or decrypted records into this public project. Retest the failing case and the full affected workflow. Never run a live synchronization as a test.

The [existing update job](../.github/workflows/update-yahoo.yml) discovers the new tests in `tests/test_harness.py` when its path filters match. The job runs the short checker after installing Node. It skips the live import on pull requests, including changes limited to this folder. When changing import logic, run `python -m unittest discover -s tests -v` with the pinned dependencies. Follow the [review guide](../docs/engineering/CODE_REVIEW.md) for the synthetic browser tests, member sign-in and build. Keep the data delivery branch separate. Record source review, deployed code, refreshed data and actual member access separately.
