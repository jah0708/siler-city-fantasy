"""Reproduce score, fallback, and season-boundary failures with synthetic records."""
import copy
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import manual_fallback as backup
import update_from_yahoo as sync


def scoreboard():
    def team(i):
        return {"team": {"team_key": f"t{i}", "name": f"Team {i}",
                         "team_points": {"total": str(i)}, "team_projected_points": {"total": "225.72"}}}
    return {"matchups": [{"matchup": {"status": "postevent", "teams": [team(i), team(i+1)]}}
                         for i in range(0, 10, 2)]}


def previous_season():
    matches = {str(w): [[f"Team {i}", i, f"Team {i+1}", i+1] for i in range(0, 10, 2)]
               for w in range(1, 15)}
    game = {"status": "postevent", "playoffs": "1",
            "teams": [{"key": "t1", "points": 100}, {"key": "t2", "points": 99}]}
    return {
        "currentSeason": "2026", "seasons": {"2025": [{"name": "Historical"}]},
        "matchups": matches, "currentStandings": backup.compute_standings(matches, {f"Team {i}" for i in range(10)}),
        "playoffs": {"2025": {"champion": "Historical"}}, "draftOrder": [{"name": "Team 0"}],
        "manualFallback": {"weeks": [4, 5]}, "currentTeams": [f"Team {i}" for i in range(10)],
        "yahoo": {"source": "live", "week": 14, "regularSeasonEnd": 14, "finalizedThrough": 14,
                  "standingsAvailable": True, "lastUpdated": "2027-01-06T12:00:00Z"},
        "hub": {"leagueKey": "old.l.1", "week": 17, "sections": {"playoffs": {"status": "ok"}},
                "playoffs": {"enabled": True, "startWeek": 15, "endWeek": 17,
                             "weeks": {str(w): [copy.deepcopy(game)] for w in range(15, 18)}}},
    }


class SeasonIntegrity(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"YAHOO_CLIENT_SECRET": "test-only-credential-2026"}, clear=True))

    def test_january_uses_football_season_for_both_providers(self):
        with patch.object(sync, "datetime") as clock, patch.object(sync, "api") as api:
            clock.now.return_value = datetime(2027, 1, 1, 0, 23, tzinfo=timezone.utc)
            api.return_value = {"game": {"game_key": "old", "season": "2026"}}
            _, year = sync.find_league("test")
            self.assertEqual(year, 2026)
            api.assert_called_once_with("games;game_codes=nfl;seasons=2026", "test")
            api.return_value = scoreboard()
            with patch.object(sync, "nfl_week_complete", return_value=True) as nfl:
                sync.standings_and_scores("test", "example", 1, 14)
                nfl.assert_called_once_with(2026, 1)

    def test_reject_mismatched_metadata(self):
        for year, key in [("2027", "old.l.1"), ("2026", "wrong.l.1")]:
            league = {"current_week": 12, "end_week": 17, "season": year, "league_key": key}
            with patch.object(sync, "api", return_value={"league": [league]}), self.assertRaises(RuntimeError):
                sync.league_metadata("test", "old.l.1")

    def test_missing_actual_total_cannot_be_replaced_by_projection(self):
        for bad in ({}, {"total": None}, {"total": "NaN"}, {"total": False}):
            data = scoreboard()
            data["matchups"][0]["matchup"]["teams"][0]["team"]["team_points"] = bad
            with patch.object(sync, "api", return_value=data), patch.object(sync, "nfl_week_complete") as nfl:
                with self.assertRaises(sync.FinalResultsUnavailable):
                    sync.standings_and_scores("test", "example", 1, 14)
                nfl.assert_not_called()

    def test_wrong_week_scoreboard_does_not_advance(self):
        data = scoreboard()
        data["matchups"][0]["matchup"]["week"] = "2"
        with patch.object(sync, "api", return_value=data):
            self.assertEqual(sync.week_matchups("test", "example", 1), [])

    def test_verified_zero_and_rename_keep_the_same_team_key(self):
        renamed = scoreboard()
        renamed["matchups"][0]["matchup"]["teams"][0]["team"]["name"] = "Changed"
        with patch.object(sync, "api", side_effect=[scoreboard(), renamed]), \
                patch.object(sync, "nfl_week_complete", return_value=True):
            _, rows, games = sync.standings_and_scores("test", "example", 2, 14)
        team = next(row for row in rows if row["teamKey"] == "t0")
        self.assertEqual((team["name"], team["points"], team["adjustedLosses"]), ("Changed", 0, 4))
        self.assertEqual(games["1"][0], ["Team 0", 0, "Team 1", 1])

    def test_obsolete_backups_do_not_check_new_names_or_block_recovery(self):
        db = previous_season()
        db["currentStandings"][0]["name"] = "Renamed"
        with patch.object(backup, "MANUAL_SOURCES", [(Mock(), {"8", "9"})]), \
                patch.object(backup, "load_records", return_value=db), patch.object(backup, "validate_private_key") as key:
            for year, recorded in [("2026", 14), ("2026", 0), ("2027", 1)]:
                db["currentSeason"] = year
                db["yahoo"]["week"] = recorded
                if year == "2027":
                    db["matchups"] = {}
                self.assertFalse(backup.apply_manual_fallback("test"))
            key.assert_not_called()

    def configure(self, db, switch=False):
        if switch:
            os.environ.update(YAHOO_SEASON="2027", YAHOO_LEAGUE_ID="2", SCFL_ROLLOVER_FROM_SEASON="2026")
        key = "next.l.2" if switch else "old.l.1"
        self.enterContext(patch.object(sync, "load_records", side_effect=lambda _: copy.deepcopy(db)))
        self.enterContext(patch.object(sync, "apply_manual_fallback", return_value=False))
        self.enterContext(patch.object(sync, "refresh_access_token", return_value="test"))
        self.enterContext(patch.object(sync, "find_league", return_value=(key, 2027 if switch else 2026)))
        self.enterContext(patch.object(sync, "league_metadata", return_value=(1 if switch else 17, 17, "Synthetic")))
        self.enterContext(patch.object(sync, "api", return_value=scoreboard()))
        self.enterContext(patch.object(sync, "nfl_week_complete", return_value=True))
        os.environ["SCFL_REGULAR_SEASON_END_WEEK"] = "14"
        hub = ({"leagueKey": key, "teams": [{"key": f"t{i}"} for i in range(10)]} if switch else db["hub"])
        self.collect = self.enterContext(patch.object(sync, "collect_hub", return_value=hub))
        self.store = self.enterContext(patch.object(sync, "store_records"))

    def test_invalid_override_preserves_verified_snapshot_and_recovers(self):
        db = previous_season()
        self.configure(db)
        os.environ["SCFL_REGULAR_SEASON_END_WEEK"] = "invalid"
        sync.main()
        retained = self.store.call_args.args[0]
        self.assertEqual(retained["yahoo"], {**db["yahoo"], "stale": True})
        self.assertEqual(retained["currentStandings"], db["currentStandings"])
        db.update(retained)
        os.environ["SCFL_REGULAR_SEASON_END_WEEK"] = "14"
        sync.main()
        result = self.store.call_args.args[0]
        self.assertEqual(result["yahoo"]["finalizedThrough"], 14)
        self.assertFalse(result["yahoo"].get("stale"))
        self.assertEqual(self.store.call_count, 2)

    def test_rollover_requires_opt_in_complete_results_and_no_conflicts(self):
        db = previous_season()
        self.configure(db, switch=True)
        with patch.dict(os.environ, SCFL_ROLLOVER_FROM_SEASON=""), self.assertRaises(RuntimeError):
            sync.main()
        with patch.dict(db["seasons"], {"2026": [{}]}), self.assertRaises(RuntimeError):
            sync.main()
        with patch.dict(db["yahoo"], finalizedThrough=13), self.assertRaises(RuntimeError):
            sync.main()
        final = db["hub"]["playoffs"]["weeks"]["17"][0]
        with patch.dict(final, status="midevent"), self.assertRaises(RuntimeError):
            sync.main()
        self.store.assert_not_called()
        self.collect.assert_not_called()

    def test_no_mixed_snapshot_when_new_results_or_hub_missing(self):
        self.configure(previous_season(), switch=True)
        with patch.object(sync, "standings_and_scores", side_effect=sync.FinalResultsUnavailable()):
            self.assertEqual(sync.main(), 0)
        self.collect.assert_not_called()
        with patch.dict(self.collect.return_value["teams"][0], key="another-league"), self.assertRaises(RuntimeError):
            sync.main()
        self.collect.return_value["errors"] = {"schedule": "unavailable"}
        with self.assertRaises(RuntimeError):
            sync.main()
        self.store.assert_not_called()

    def test_explicit_rollover_preserves_original_records_once(self):
        old = previous_season()
        self.configure(old, switch=True)
        self.assertEqual(sync.main(), 0)
        self.store.assert_called_once()
        current = self.store.call_args.args[0]
        self.assertEqual(self.collect.call_args.args[4], {})
        self.assertEqual(current["currentSeason"], "2027")
        self.assertEqual(current["hub"]["leagueKey"], "next.l.2")
        self.assertEqual(list(current["matchups"]), ["1"])
        self.assertEqual(current["seasons"]["2025"], old["seasons"]["2025"])
        self.assertEqual(current["playoffs"]["2025"], old["playoffs"]["2025"])
        self.assertEqual(current["seasons"]["2026"], old["currentStandings"])
        self.assertEqual(current["playoffs"]["2026"]["yahooPostseason"], old["hub"]["playoffs"])
        for field in ("matchups", "hub", "yahoo", "draftOrder", "manualFallback", "currentTeams"):
            self.assertEqual(current["seasonArchives"]["2026"][field], old[field])
        self.assertEqual(current["draftOrder"], [])
        self.assertNotIn("manualFallback", current)
