"""Read-only synthetic regressions for incomplete provider and export responses."""
import base64
from contextlib import redirect_stdout
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import export_login_snapshot as exporter
from league_hub import collect


def team(i):
    return {'team_key': f't{i}', 'name': f'Team {i}', 'team_points': {'total': str(100 - i)}}


def game(i):
    return {'matchup': {'week': '15', 'status': 'postevent', 'is_playoffs': '1',
                        'winner_team_key': f't{i}', 'is_consolation': '0',
                        'teams': [{'team': team(i)}, {'team': team(i + 1)}]}}


def transaction(status):
    meta = {'transaction_key': 'move-' + status, 'type': 'trade', 'timestamp': '1', 'status': status}
    return {'transaction': [meta, {'players': [{'player': {'name': {'full': 'Sample'},
                                                          'status': 'successful'}}]}]}


class ImportIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.schedule = {'matchups': [game(i) for i in range(0, 10, 2)]}
        self.playoffs = {'matchups': [game(0), game(2)]}  # byes are allowed
        self.transactions = {'transactions': [transaction(s) for s in
                                               ('successful', 'completed', 'pending', 'failed', '')]}
        self.seeds = {'teams': [{'team': dict(team(0), playoff_seed='3')},
                                {'team': dict(team(1), rank='1')}]}
        self.old = self.run_import({})
        for s in self.old['sections'].values():
            s['updatedAt'] = 'old'

    def api(self, path, token):
        if path.endswith('/teams'):
            return {'teams': [{'team': team(i)} for i in range(10)]}
        if path.endswith('/settings'):
            return {'settings': {'uses_playoff': '1', 'playoff_start_week': '15', 'num_playoff_teams': '6'}}
        if '/matchups' in path:
            return self.schedule
        if '/scoreboard;' in path:
            return self.playoffs
        if '/transactions;' in path:
            return self.transactions
        if path.endswith('/standings') and self.seeds is not None:
            return self.seeds
        if '/stat_categories' in path:
            return {'stats': [{'stat': {'stat_id': '1', 'display_name': 'Yards'}}]}
        raise RuntimeError('Unavailable')

    def run_import(self, old):
        with redirect_stdout(io.StringIO()):
            return collect('dummy', 'test', 15, 17, old, self.api)

    def test_partial_success_preserves_saved_sections_and_retry_recovers(self):
        good = copy.deepcopy((self.schedule, self.playoffs, self.transactions))
        self.schedule['matchups'] = [game(0)]
        matchup = self.playoffs['matchups'][0]['matchup']
        del matchup['teams'][0]['team']['team_points']
        del matchup['winner_team_key']
        self.transactions = {}
        unchanged = copy.deepcopy(self.old)
        result = self.run_import(self.old)
        self.assertEqual(self.old, unchanged)
        for section in ('schedule', 'playoffs', 'transactions'):
            self.assertEqual(result[section], self.old[section])
            self.assertEqual(result['sections'][section], {'status': 'stale', 'updatedAt': 'old'})
        self.schedule, self.playoffs, self.transactions = good
        self.playoffs['matchups'][0]['matchup']['teams'][0]['team']['team_points']['total'] = '105.55'
        self.seeds = None
        retry = self.run_import(result)
        for section in ('schedule', 'playoffs', 'transactions'):
            self.assertEqual(retry['sections'][section]['status'], 'ok')
            self.assertNotEqual(retry['sections'][section]['updatedAt'], 'old')
        teams = retry['playoffs']['weeks']['15'][0]['teams']
        self.assertEqual(teams[0]['points'], 105.55)
        self.assertEqual([t['seed'] for t in teams], [3, None])

    def test_reject_duplicate_teams_and_displaced_finals(self):
        for other in (1, 4):
            self.playoffs['matchups'] = [game(0), game(other)]
            result = self.run_import(self.old)
            self.assertEqual(result['sections']['playoffs']['status'], 'stale')
            self.assertEqual(result['playoffs'], self.old['playoffs'])

    def test_pending_transaction_does_not_displace_latest_success(self):
        def page(path, token):
            if '/transactions;' not in path:
                return self.api(path, token)
            start = int(path.split('start=')[1].split(';')[0])
            entries = []
            for i in range(start, start + 25):
                item = transaction('pending' if i == 0 else 'successful')
                item['transaction'][0]['transaction_key'] = str(i)
                entries.append(item)
            return {'transactions': entries}
        prior = copy.deepcopy(self.old)
        prior['transactions'] = [dict(prior['transactions'][0], key=str(i)) for i in range(2,102)]
        with redirect_stdout(io.StringIO()):
            updated = collect('test', 'test', 15, 17, prior, page)
        self.assertEqual(updated['sections']['transactions']['status'], 'ok')
        self.assertEqual([t['key'] for t in updated['transactions']], [str(i) for i in range(1,101)])

    def test_transactions_require_confirmation_even_on_cache_and_export(self):
        self.assertEqual([t['status'] for t in self.old['transactions']], ['successful', 'completed'])
        self.old['transactions'].extend([{'type': 'trade', 'status': 'pending'}, {'type': 'add'}])
        self.transactions = {'transactions': {'count': 0}}
        result = self.run_import(self.old)
        self.assertEqual(result['sections']['transactions']['status'], 'stale')
        self.assertEqual(result['transactions'], self.old['transactions'][:2])
        archive = {'seasons': {'2024': []}, 'playoffs': {'2024': []}, 'seasonArchives': {'2024': {}},
                   'hub': self.old}
        view = exporter.member_records(archive)
        self.assertEqual(view['hub']['transactions'], result['transactions'])
        self.assertNotIn('seasonArchives', view)
        self.assertEqual(view['seasons'], archive['seasons'])
        self.assertEqual(view['playoffs'], archive['playoffs'])
        self.assertEqual(len(archive['hub']['transactions']), 4)

    def test_missing_stat_categories_and_truncated_pages_do_not_reset_data(self):
        self.transactions['transactions'] = {'count': 2, '0': transaction('successful')}
        original = self.api
        self.api = lambda path, token: {} if '/stat_categories' in path else original(path, token)
        updated = self.run_import(self.old)
        for section in ('transactions', 'statCategories'):
            self.assertEqual(updated[section], self.old[section])
            self.assertEqual(updated['sections'][section]['status'], 'stale')

    def test_game_seed_overrides_cached_seed_and_fallback_rank(self):
        self.playoffs['matchups'][0]['matchup']['teams'][0]['team']['playoff_seed'] = '4'
        game_data = self.run_import(self.old)['playoffs']['weeks']['15'][0]
        self.assertEqual([t['seed'] for t in game_data['teams']], [4, None])

    def test_labels_survive_partial_updates_but_explicit_corrections_win(self):
        game_data = self.playoffs['matchups'][0]['matchup']
        del game_data['is_consolation'], game_data['is_playoffs']
        game_data['teams'][0]['team']['team_points']['total'] = '110'
        updated = self.run_import(self.old)
        matchup = updated['playoffs']['weeks']['15'][0]
        self.assertFalse(matchup['isConsolation'])
        self.assertEqual(matchup['playoffs'], '1')
        self.assertEqual(matchup['teams'][0]['points'], 110)
        game_data.update(is_consolation='1', is_playoffs='0')
        corrected = self.run_import(updated)['playoffs']['weeks']['15'][0]
        self.assertTrue(corrected['isConsolation'])
        self.assertEqual(corrected['playoffs'], '0')

    def test_player_score_regression_then_zero_and_roster_change(self):
        original = self.api
        player = {'player_key': 'p1', 'name': {'full': 'Sample'}, 'player_points': {'total': '7'}}

        def api(path, token):
            if '/roster;' in path or '/players;' in path:
                return {'players': {'count': 1, '0': {'player': player}}}
            return original(path, token)

        self.api = api
        initial = self.run_import({})
        self.assertEqual(initial['playerStats']['p1']['points'], 7)
        del player['player_points']
        saved = self.run_import(initial)
        for name in ('rosters', 'playerStats', 'available'):
            self.assertEqual(saved['sections'][name]['status'], 'stale')
            self.assertEqual(saved[name], initial[name])
        player['player_points'] = {'total': '0'}
        corrected = self.run_import(saved)
        self.assertEqual(corrected['playerStats']['p1']['points'], 0)
        player['player_key'] = 'p2'
        del player['player_points']
        replacement = self.run_import(corrected)
        self.assertEqual(replacement['sections']['rosters']['status'], 'ok')
        self.assertIsNone(replacement['playerStats']['p2']['points'])
        self.assertNotIn('p1', replacement['playerStats'])


class SnapshotReceiptTests(unittest.TestCase):
    def publish(self, mode):
        def respond(request, timeout):
            if request.get_method() == 'GET':
                return io.BytesIO(b'{"sha":"old"}')
            self.assertEqual(request.get_method(), 'PUT')
            if mode == 'missing':
                raise HTTPError('https://example.invalid', 404, 'Not found', {}, None)
            body = json.loads(request.data)
            self.assertEqual(body['sha'], 'old')
            raw = base64.b64decode(body['content'])
            sha = hashlib.sha1(b'blob %d\x00' % len(raw) + raw, usedforsecurity=False).hexdigest()
            response = {'commit': {'sha': 'confirmed'}, 'content': {'sha': sha if mode == 'ok' else 'wrong'}}
            return io.BytesIO(json.dumps(response).encode())

        root = MagicMock()
        (root / 'key').read_text.return_value = '{}'
        with patch.dict(os.environ, {'YAHOO_CLIENT_SECRET': 'dummy', 'GH_EXPORT_TOKEN': 'test',
                                     'GITHUB_REPOSITORY': 'jah0708/siler-city-fantasy'}), \
             patch.object(exporter, 'ROOT', root), patch.object(exporter, 'load_records', return_value={}), \
             patch.object(exporter, 'encrypt_snapshot', return_value={'ciphertext': 'synthetic'}), \
             patch.object(exporter, 'urlopen', side_effect=respond):
            exporter.main()

    def test_never_log_success_for_failed_or_mismatched_writes(self):
        for mode in ('missing', 'mismatch'):
            with self.subTest(mode=mode), redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(RuntimeError):
                    self.publish(mode)
                self.assertNotIn('Published', out.getvalue())

    def test_verified_write_receipt(self):
        with redirect_stdout(io.StringIO()) as out:
            self.publish('ok')
        self.assertIn('Published', out.getvalue())
