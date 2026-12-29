"""Only synthetic Yahoo examples. Never request player or league data."""
import unittest
import test_postseason as samples


class BracketSafety(unittest.TestCase):
    def setUp(self):
        self.source = samples.PostseasonTests()
        self.source.setUp()
        self.game = self.source.board[15][2]
        self.views = [self.game, self.source.feeds[samples.KEYS[6]][0],
                      self.source.feeds[samples.KEYS[9]][0]]

    def test_lower_scoring_winner_fails_even_when_three_feeds_agree(self):
        for view in self.views:
            view['winner_team_key'] = samples.KEYS[9]
        _, audit = self.source.run_import()
        self.assertEqual(audit['status'], 'mismatch')
        self.assertEqual(audit['weeks']['15']['winnerDifferences'], 1)

    def test_one_cent_on_a_final_consolation_score_is_material(self):
        self.views[2]['teams'][0]['team']['team_points']['total'] = '129.76'
        _, audit = self.source.run_import()
        self.assertEqual(audit['status'], 'mismatch')
        self.assertEqual(audit['weeks']['15']['scoreDifferences'], 1)

    def test_unconfirmed_seeds_remain_unconfirmed_until_fresh_evidence(self):
        good, audit = self.source.run_import()
        self.assertEqual(audit['status'], 'verified')
        standings = self.source.standings
        self.source.standings = None
        stale, audit = self.source.run_import(good)
        self.assertEqual(audit['status'], 'incomplete')
        self.assertEqual(audit['seedsUnconfirmed'], 10)
        self.source.standings = standings
        refreshed, audit = self.source.run_import(stale)
        self.assertEqual(audit['status'], 'verified')
        self.assertEqual(audit['seedsMatched'], 10)
        self.assertEqual(refreshed['playoffs']['seeds'], good['playoffs']['seeds'])
