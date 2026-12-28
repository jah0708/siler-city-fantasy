"""Synthetic, independent Yahoo responses. Never call a live account."""
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from league_hub import collect


KEYS = [f'private-key-{i}' for i in range(10)]


def team(i):
    return {'team_key': KEYS[i], 'name': f'Private team {i}', 'team_points': {'total': str(138.75 - i)}}


def game(week, i, j):
    return {'week': str(week), 'status': 'postevent', 'is_playoffs': '1',
            'is_consolation': '1' if i >= 6 else '0', 'winner_team_key': KEYS[i],
            'teams': [{'team': team(i)}, {'team': team(j)}]}


def wrap(rows, tag):
    return {'count': len(rows), **{str(i): {tag: row} for i, row in enumerate(rows)}}


class PostseasonTests(unittest.TestCase):
    def setUp(self):
        self.board = {15: [game(15, 2, 5), game(15, 3, 4), game(15, 6, 9), game(15, 7, 8)],
                      16: [game(16, 0, 3), game(16, 1, 2), game(16, 4, 5), game(16, 6, 7), game(16, 8, 9)]}
        self.feeds = {key: [] for key in KEYS}
        for games in self.board.values():
            for matchup in games:
                for side in matchup['teams']:
                    mirror = deepcopy(matchup)
                    mirror['teams'].reverse()
                    self.feeds[side['team']['team_key']].append(mirror)
        for i in (0, 1):
            self.feeds[KEYS[i]].append({'week': '15', 'is_bye': '1', 'teams': [{'team': team(i)}]})
        self.standings = [[{'team_key': key}, {'team_standings': {'rank': str(10 - i),
                                                                  'playoff_seed': str(i + 1)}}]
                          for i, key in enumerate(KEYS)]
        self.requests = []

    def api(self, path, token):
        self.requests.append(path)
        self.assertEqual(token, 'test-only')
        if path.endswith('/teams'):
            return {'teams': wrap([team(i) for i in range(10)], 'team')}
        if path.endswith('/settings'):
            return {'uses_playoff': '1', 'playoff_start_week': '15', 'num_playoff_teams': '6'}
        if path.endswith('/standings') and self.standings is not None:
            return {'standings': [{'teams': wrap(self.standings, 'team')}]}
        if '/matchups;' in path:
            return {'matchups': wrap(self.feeds[path.split('/')[1]], 'matchup')}
        if '/scoreboard;week=' in path:
            return {'scoreboard': {'matchups': wrap(self.board[int(path.split('=')[-1])], 'matchup')}}
        raise RuntimeError('Private provider detail')

    def run_import(self, previous=None, current=16):
        with redirect_stdout(io.StringIO()) as out:
            hub = collect('test-only', 'private-league', current, 17, previous or {}, self.api)
        logs = out.getvalue()
        for forbidden in ('Private', 'private-', 'test-only', '138.75'):
            self.assertNotIn(forbidden, logs)
        prefix = 'Yahoo postseason comparison '
        reports = [json.loads(line[len(prefix):]) for line in logs.splitlines() if line.startswith(prefix)]
        self.assertEqual(len(reports), 1)
        return hub, reports[0]

    def test_every_game_and_both_sides_even_during_byes(self):
        hub, report = self.run_import(current=15)
        self.assertEqual(report['status'], 'verified')
        self.assertEqual(report['explicitByes'], 2)
        self.assertEqual(report['seedsMatched'], 10)
        self.assertEqual(hub['playoffs']['seeds'][KEYS[0]], 1)
        self.assertEqual(hub['playoffs']['seedSources'][KEYS[0]], 'standings')
        self.assertEqual(sum('/standings' in p for p in self.requests), 1)
        self.assertEqual(sum('/matchups;' in p for p in self.requests), 10)
        hub, report = self.run_import(hub)
        self.assertEqual(report['status'], 'verified')
        self.assertEqual(report['weeks']['15']['pairsMatched'], 4)
        self.assertEqual(report['weeks']['16']['pairsMatched'], 5)
        self.assertEqual(report['scoresMatched'], 18)
        self.assertEqual(report['winnersMatched'], 9)
        self.assertEqual(report['flagsMatched'], 18)
        self.assertEqual(report['consolationGames'], 4)

    def test_missing_and_conflicting_seeds_cannot_pass(self):
        old, _ = self.run_import()
        self.standings = None
        hub, report = self.run_import(old)
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual(report['seedsUnconfirmed'], 10)
        self.assertEqual(hub['playoffs']['seedSources'][KEYS[1]], 'saved')
        self.setUp()
        self.standings[1][1]['team_standings']['playoff_seed'] = '1'
        hub, report = self.run_import()
        self.assertEqual(report['status'], 'mismatch')
        self.assertNotIn(KEYS[1], hub['playoffs']['seeds'])
        self.assertNotIn(KEYS[0], hub['playoffs']['seeds'])

    def test_team_labels_fill_missing_fields_without_faking_a_second_source(self):
        del self.board[15][2]['is_consolation']
        hub, report = self.run_import()
        self.assertTrue(hub['playoffs']['weeks']['15'][2]['isConsolation'])
        self.assertEqual(report['labelsFromTeams'], 1)
        self.assertEqual(report['status'], 'incomplete')

    def test_detect_single_mirror_differences_and_absent_pairings(self):
        self.feeds[KEYS[9]][0]['teams'][0]['team']['team_points']['total'] = '1'
        self.feeds[KEYS[9]][0]['is_consolation'] = '0'
        self.feeds[KEYS[9]][0]['winner_team_key'] = KEYS[9]
        self.feeds[KEYS[3]].pop(0)
        _, report = self.run_import()
        self.assertEqual(report['status'], 'mismatch')
        for k in ('scoreDifferences', 'flagDifferences', 'winnerDifferences', 'missingTeamViews'):
            self.assertEqual(report['weeks']['15'][k], 1)

    def test_live_changes_count_separately_from_final_mismatch(self):
        for row in [self.board[16][0], self.feeds[KEYS[0]][0], self.feeds[KEYS[3]][1]]:
            row['status'] = 'midevent'
            del row['winner_team_key']
        self.board[16][0]['teams'][0]['team']['team_points']['total'] = '1'
        old, report = self.run_import()
        self.assertEqual(report['status'], 'live')
        self.assertEqual(report['liveScoresMoved'], 1)
        del self.board[15][0]['teams'][1]['team']['team_points']
        hub, report = self.run_import(old)
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual(hub['sections']['playoffs']['status'], 'stale')
        self.assertEqual(hub['playoffs']['verification']['status'], 'incomplete')

    def test_unpaired_is_not_an_assumed_bye(self):
        self.feeds[KEYS[1]].pop()
        _, report = self.run_import()
        self.assertEqual(report['explicitByes'], 1)
        self.assertEqual(report['unpairedTeams'], 2)
        self.assertEqual(report['status'], 'incomplete')
