#!/usr/bin/env python3
"""Fetch Yahoo Fantasy results and publish only encrypted league records.

Yahoo's pending provisioning response causes a safe no-op. Incomplete scoreboards,
bad credentials and malformed data never replace the last good snapshot.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from secure_site import ENCRYPTED, load_records, store_records
from yahoo_token import select_refresh_token, persist_refresh_token
from manual_fallback import TopHalfCutoffTie, apply_manual_fallback
from league_hub import collect as collect_hub

API_ROOT = "https://fantasysports.yahooapis.com/fantasy/v2"
REDIRECT_URI = "https://jah0708.github.io/siler-city-fantasy/"


class FinalResultsUnavailable(RuntimeError):
    """No completed week can currently be verified from both sources."""


class RegularSeasonBoundaryUnavailable(RuntimeError):
    """A regular-season cutoff cannot safely be inferred from the feed."""


class YahooError(RuntimeError):
    def __init__(self, code: int, description: str):
        self.code = code
        self.description = description
        super().__init__(f"Yahoo returned HTTP {code}: {description}")


def request_json(url: str, *, data: dict[str, str] | None = None, token: str | None = None) -> dict:
    body = urlencode(data).encode("utf-8") if data else None
    headers = {"Accept": "application/json", "User-Agent": "SCFL-private-league/1.0"}
    if body:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, data=body, headers=headers, method="POST" if body else "GET")
    try:
        with urlopen(request, timeout=45) as response:
            return json.load(response)
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            item = json.loads(raw)
            inner = item.get("error", {})
            message = inner.get("description", "") if isinstance(inner, dict) else item.get("error_description", "")
        except (TypeError, AttributeError, ValueError):
            message = ""
        raise YahooError(exc.code, str(message or raw[:180])) from exc
    except URLError as exc:
        raise RuntimeError("Network error contacting Yahoo; last good data retained") from exc


def first_value(node, key: str):
    if isinstance(node, dict):
        if key in node and not isinstance(node[key], (list, tuple)):
            return node[key]
        for value in node.values():
            found = first_value(value, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = first_value(value, key)
            if found is not None:
                return found
    return None


def containers(node, key: str) -> list:
    output = []
    if isinstance(node, dict):
        if key in node:
            output.append(node[key])
        for value in node.values():
            output.extend(containers(value, key))
    elif isinstance(node, list):
        for value in node:
            output.extend(containers(value, key))
    return output


def numeric(value, default=None):
    try:
        result = float(value)
        if not -1_000_000 < result < 1_000_000:
            return default
        return result
    except (TypeError, ValueError):
        return default


def refresh_access_token() -> str:
    values = ("YAHOO_CLIENT_ID", "YAHOO_CLIENT_SECRET", "YAHOO_REFRESH_TOKEN")
    missing = [name for name in values if not os.getenv(name)]
    if missing:
        raise RuntimeError("Missing GitHub Actions secrets: " + ", ".join(missing))
    response = request_json("https://api.login.yahoo.com/oauth2/get_token", data={
        "client_id": os.environ["YAHOO_CLIENT_ID"],
        "client_secret": os.environ["YAHOO_CLIENT_SECRET"],
        "refresh_token": select_refresh_token(os.environ["YAHOO_CLIENT_SECRET"], os.environ["YAHOO_REFRESH_TOKEN"]),
        "redirect_uri": REDIRECT_URI,
        "grant_type": "refresh_token",
    })
    if not response.get("access_token"):
        raise RuntimeError("Yahoo OAuth refresh returned no access token")
    current_token = select_refresh_token(os.environ["YAHOO_CLIENT_SECRET"], os.environ["YAHOO_REFRESH_TOKEN"])
    rotated = response.get("refresh_token") or current_token
    if persist_refresh_token(os.environ["YAHOO_CLIENT_SECRET"], os.environ["YAHOO_REFRESH_TOKEN"], rotated):
        print("Yahoo OAuth refresh-token state safely updated in encrypted form.")
    return response["access_token"]


def api(path: str, token: str) -> dict:
    separator = "&" if "?" in path else "?"
    return request_json(f"{API_ROOT}/{path}{separator}format=json", token=token)


def active_season() -> int:
    # The NFL season and stat corrections extend into the next calendar year.
    season = os.getenv("YAHOO_SEASON", "2026").strip()
    if not season.isdigit() or len(season) != 4:
        raise RuntimeError("Invalid configured Yahoo season")
    return int(season)


def find_league(token: str) -> tuple[str, int]:
    season = active_season()
    league_id = os.getenv("YAHOO_LEAGUE_ID", "844486")
    override = os.getenv("YAHOO_GAME_KEY")
    if override:
        return f"{override}.l.{league_id}", season
    games = api(f"games;game_codes=nfl;seasons={season}", token)
    for entity in containers(games, "game"):
        key = first_value(entity, "game_key")
        actual_season = numeric(first_value(entity, "season"))
        if key and actual_season == season:
            return f"{key}.l.{league_id}", season
    raise RuntimeError(f"Yahoo did not return an NFL game key for {season}; data unchanged")


def league_metadata(token: str, league_key: str) -> tuple[int, int, str]:
    leagues = containers(api(f"league/{league_key}/metadata", token), "league")
    if not leagues:
        raise RuntimeError("Yahoo league metadata missing")
    entity = leagues[0]
    if (str(first_value(entity, "league_key")) != league_key
            or str(first_value(entity, "season")) != str(active_season())):
        raise RuntimeError("Yahoo league or season does not match the configured source")
    week = int(numeric(first_value(entity, "current_week"), 0))
    end = int(numeric(first_value(entity, "end_week"), 18))
    name = str(first_value(entity, "name") or "Siler City Fantasy League")
    if not 1 <= week <= 19 or not 1 <= end <= 19:
        raise RuntimeError("Invalid season weeks from Yahoo")
    return week, end, name


def regular_season_end(token: str, league_key: str, league_end: int, cached: int | None = None) -> tuple[int, bool]:
    """Use an explicit site override or Yahoo's league playoff settings.

    This only bounds regular-season calculations; it does not import Yahoo
    standings or change the league's scoring or playoff rules.
    """
    override = os.getenv("SCFL_REGULAR_SEASON_END_WEEK", "").strip()
    if override:
        try:
            end = int(override)
        except ValueError:
            raise RegularSeasonBoundaryUnavailable("Invalid regular-season override") from None
        if not 1 <= end <= league_end:
            raise RegularSeasonBoundaryUnavailable("Regular-season override is outside the league season")
        print(f"Regular-season boundary: Week {end} (site override).")
        return end, True
    try:
        settings = api(f"league/{league_key}/settings", token)
        raw_uses = first_value(settings, "uses_playoff")
        raw_start = first_value(settings, "playoff_start_week")
        uses = str(raw_uses).lower() if raw_uses is not None else ""
        if uses in ("0", "false"):
            end = league_end
        elif uses in ("1", "true") or (not uses and raw_start is not None):
            start = int(raw_start)
            if not 2 <= start <= league_end + 1:
                raise ValueError("Invalid playoff start")
            end = start - 1
        else:
            raise ValueError("Playoff settings unavailable")
        print(f"Regular-season boundary: Week {end} (Yahoo league settings).")
        return end, True
    except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, OSError):
        if type(cached) is int and 1 <= cached <= league_end:
            print(f"::warning::Yahoo playoff settings unavailable; retaining verified Week {cached} regular-season boundary.")
            return cached, False
        raise RegularSeasonBoundaryUnavailable("Regular-season end could not be verified") from None


def week_matchups(token: str, league_key: str, week: int) -> list:
    data = api(f"league/{league_key}/scoreboard;week={week}", token)
    games, seen_pairs, statuses = [], set(), []
    for matchup in containers(data, "matchup"):
        reported_week = first_value(matchup, "week")
        if reported_week is not None and str(reported_week) != str(week):
            return []
        pair, seen_teams = [], set()
        for entity in containers(matchup, "team"):
            team_key = str(first_value(entity, "team_key") or "")
            name = str(first_value(entity, "name") or "")
            # Other totals (in particular projected points) are never actuals.
            team_points = first_value(entity, "team_points")
            total = team_points.get("total") if isinstance(team_points, dict) else None
            score = numeric(total) if not isinstance(total, bool) else None
            if not team_key or not name or team_key in seen_teams or score is None:
                continue
            pair.append((team_key, name, round(score, 2)))
            seen_teams.add(team_key)
        if len(pair) != 2:
            continue
        keys = frozenset((pair[0][0], pair[1][0]))
        if keys in seen_pairs or len(keys) != 2:
            continue
        games.append(pair)
        statuses.append(str(first_value(matchup, "status") or "").lower())
        seen_pairs.add(keys)
    # A complete lineup or nonzero scores do not mean the fantasy week is over.
    # Unknown and mixed statuses must never be treated as finalized.
    if not statuses or any(status != "postevent" for status in statuses):
        print(f"Week {week}: Yahoo matchup status is not final; excluded from standings.")
        return []
    return games


def nfl_week_complete(season: int, week: int) -> bool:
    """Fail closed unless an independent NFL scoreboard says all games are over.

    A Yahoo fantasy matchup's status alone does not prove a late NFL game with
    no rostered players has finished. Never send Yahoo credentials to this feed.
    """
    url = ("https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?"
           + urlencode({"dates": str(season), "seasontype": "2", "week": str(week), "limit": "100"}))
    try:
        data = request_json(url)
        if int(data.get("season", {}).get("year", 0)) != season or int(data.get("week", {}).get("number", 0)) != week:
            raise ValueError("NFL scoreboard season/week mismatch")
        events = data.get("events")
        # A truncated feed must not certify the week. During standard recent
        # regular seasons at least 13 games are scheduled even with six byes;
        # an unusual smaller slate is deliberately held for manual review.
        if not isinstance(events, list) or len(events) < 13:
            raise ValueError("NFL scoreboard incomplete")
        ids = [str(event.get("id") or "") for event in events]
        if len(set(ids)) != len(events) or not all(ids):
            raise ValueError("NFL scoreboard event identifiers invalid")
        completed = all(event.get("status", {}).get("type", {}).get("completed") is True for event in events)
        print(f"Week {week}: NFL scoreboard reports {'all games complete' if completed else 'games still pending'}.")
        return completed
    except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, OSError):
        print(f"::warning::Week {week}: NFL completion could not be confirmed; standings will not advance.")
        return False


def standings_and_scores(token: str, league_key: str, current: int, end: int, season: int | None = None):
    games_by_week, rows, latest = {}, {}, 0
    for week in range(1, min(current, end) + 1):
        try:
            games = week_matchups(token, league_key, week)
        except YahooError as exc:
            if exc.code not in (429, 500, 502, 503, 504):
                raise
            print(f"::warning::Week {week}: Yahoo scoreboard temporarily unavailable; later weeks excluded.")
            break
        except (RuntimeError, OSError, ValueError, TypeError):
            print(f"::warning::Week {week}: Yahoo scoreboard unavailable or invalid; later weeks excluded.")
            break
        if not games:
            if week != current:
                print(f"::warning::Week {week}: final Yahoo scoreboard unavailable; later weeks excluded.")
            break
        team_keys = {t[0] for game in games for t in game}
        if len(games) != 5 or len(team_keys) != 10 or (rows and team_keys != rows.keys()):
            print(f"::warning::Week {week}: incomplete Yahoo scoreboard; later weeks excluded.")
            break
        if not nfl_week_complete(season or active_season(), week):
            print(f"Week {week}: final NFL game not confirmed; standings remain through Week {latest}.")
            break
        sorted_scores = sorted(
            ((team[2], team[0]) for game in games for team in game),
            key=lambda pair: (-pair[0], pair[1]),
        )
        if sorted_scores[4][0] == sorted_scores[5][0]:
            print(f"::warning::Week {week}: tie at the top-half cutoff; standings remain through Week {latest} until the league rule is confirmed.")
            break
        latest = week
        games_by_week[str(week)] = [[left[1], left[2], right[1], right[2]] for left, right in games]
        print(f"Week {week}: five final Yahoo matchups included in standings.")
        winners = {key for _, key in sorted_scores[:len(sorted_scores) // 2]}
        for left, right in games:
            for team, opponent in ((left, right), (right, left)):
                row = rows.setdefault(team[0], {"name": team[1], "weeks": []})
                row["name"] = team[1]  # Keep the latest confirmed team name.
                result = "W" if team[2] > opponent[2] else ("L" if team[2] < opponent[2] else "T")
                row["weeks"].append({
                    "week": week,
                    "result": result,
                    "pointResult": "P" if team[0] in winners else "X",
                    "points": team[2],
                })
    if latest == 0 or len(rows) != 10:
        raise FinalResultsUnavailable("No completed ten-team week can be independently verified")
    standings = []
    for team_key, row in rows.items():
        weeks = row["weeks"]
        wins = sum(w["result"] == "W" for w in weeks)
        losses = sum(w["result"] == "L" for w in weeks)
        ties = sum(w["result"] == "T" for w in weeks)
        point_wins = sum(w["pointResult"] == "P" for w in weeks)
        points = round(sum(w["points"] for w in weeks), 2)
        standings.append({
            "rank": 0, "teamKey": team_key, "name": row["name"], "points": points,
            "average": round(points / len(weeks), 2),
            "wins": wins, "losses": losses, "ties": ties,
            "adjustedWins": wins + point_wins,
            "adjustedLosses": losses + len(weeks) - point_wins,
            "pointWins": point_wins,
            "pointLosses": len(weeks) - point_wins,
            "weeks": weeks,
        })
    standings.sort(key=lambda row: (-row["adjustedWins"], -row["points"], row["name"].lower()))
    for rank, row in enumerate(standings, 1):
        row["rank"] = rank
    return latest, standings, games_by_week


def check_rollover(db: dict, season: int) -> None:
    """Only advance a completed season, never rewind, skip or clobber history."""
    prior = str(db.get("currentSeason", "2026"))
    if (os.getenv("SCFL_ROLLOVER_FROM_SEASON") != prior
            or os.getenv("YAHOO_SEASON") != str(season)
            or not os.getenv("YAHOO_LEAGUE_ID", "").isdigit()
            or season != int(prior) + 1):
        raise RuntimeError("Season change requires explicit prior season, next season and league ID")
    if (any(year in db.get(section, {}) for year in (prior, str(season))
            for section in ("seasons", "seasonArchives"))
            or "yahooPostseason" in db.get("playoffs", {}).get(prior, {})
            or str(season) in db.get("playoffs", {})):
        raise RuntimeError("Season change would overwrite existing history")

    source = db.get("yahoo", {})
    cutoff = source.get("regularSeasonEnd")
    if (source.get("source") != "live" or source.get("standingsAvailable") is not True
            or source.get("stale") or type(cutoff) is not int or not 1 <= cutoff <= 19
            or source.get("finalizedThrough") != cutoff or source.get("week") != cutoff
            or len(db.get("currentStandings", [])) != 10
            or any(len(db.get("matchups", {}).get(str(w), [])) != 5 for w in range(1, cutoff + 1))):
        raise RuntimeError("Previous regular season is not fully verified")

    hub = db.get("hub", {})
    playoffs = hub.get("playoffs", {})
    end = playoffs.get("endWeek")
    if (hub.get("sections", {}).get("playoffs", {}).get("status") != "ok"
            or type(end) is not int or not cutoff <= end <= 19 or hub.get("week", 0) < end):
        raise RuntimeError("Previous postseason settings or final week are unavailable")
    if playoffs.get("enabled") is False and end == cutoff:
        return
    if (playoffs.get("enabled") is not True or playoffs.get("startWeek") != cutoff + 1
            or end == cutoff):
        raise RuntimeError("Previous playoff dates do not match the regular season")
    for week in range(cutoff + 1, end + 1):
        games = playoffs.get("weeks", {}).get(str(week), [])
        if not games or any(
            game.get("status") != "postevent" or len(game.get("teams", [])) != 2
            or any(numeric(team.get("points")) is None for team in game["teams"])
            for game in games
        ):
            raise RuntimeError("Previous postseason results are incomplete")


def archive_season(db: dict) -> None:
    """Called after both seasons pass verification, in the same write as the new standings."""
    prior = str(db.get("currentSeason", "2026"))
    db["seasons"][prior] = db["currentStandings"]
    db.setdefault("playoffs", {}).setdefault(prior, {})["yahooPostseason"] = db["hub"]["playoffs"]
    db.setdefault("seasonArchives", {})[prior] = {
        field: db[field] for field in ("matchups", "hub", "yahoo", "draftOrder", "manualFallback", "currentTeams")
        if field in db
    }
    db.pop("manualFallback", None)
    db["draftOrder"] = []


def main() -> int:
    credential = os.getenv("YAHOO_CLIENT_SECRET", "")
    if len(credential) < 20:
        raise RuntimeError("YAHOO_CLIENT_SECRET is required for the server archive; no data published")
    # Validate stored history before contacting Yahoo or modifying token state.
    database = load_records(credential)
    season = active_season()
    same_season = str(database.get("currentSeason", "2026")) == str(season)
    if not same_season:
        check_rollover(database, season)
    elif season == 2026:
        try:
            if apply_manual_fallback(credential):
                database = load_records(credential)
        except TopHalfCutoffTie:
            print("::warning::Manual fallback has an unconfigured top-half cutoff tie; skipped without changing standings.")
    try:
        token = refresh_access_token()
        key, found_season = find_league(token)
        saved_key = database.get("hub", {}).get("leagueKey")
        if found_season != season or (saved_key and (saved_key == key) != same_season):
            raise RuntimeError("Unexpected Yahoo league identity for configured season")
        current, end, name = league_metadata(token, key)
        print(f"Yahoo league metadata: current week {current}, end week {end}.")
        try:
            cached_end = database.get("yahoo", {}).get("regularSeasonEnd") if same_season else None
            regular_end, boundary_current = regular_season_end(token, key, end, cached_end)
            if not boundary_current:
                raise FinalResultsUnavailable("Yahoo regular-season boundary could not be reverified")
            week, standings, matchups = standings_and_scores(token, key, current, regular_end, season)
        except (FinalResultsUnavailable, RegularSeasonBoundaryUnavailable) as exc:
            if isinstance(exc, RegularSeasonBoundaryUnavailable):
                regular_end = None
                print("::warning::Regular-season boundary unavailable; standings will not advance.")
            week, standings, matchups = 0, None, None
    except YahooError as exc:
        if exc.code == 403 and "not authorized" in exc.description.lower():
            print("::notice::Yahoo API access is still pending. Protected site is published; next sync will retry.")
            return 0
        if exc.code == 400 and "invalid refresh token" in exc.description.lower():
            print("::warning::Yahoo OAuth refresh token is invalid. Protected historic site will publish, but live Yahoo scores cannot import until YAHOO_REFRESH_TOKEN is renewed.")
            return 0
        raise
    # Only snapshots with an explicit verification marker can be retained as
    # confirmed. Earlier versions could have stored a live provisional week.
    if not same_season and not week:
        print("::warning::Next season has no completed week yet; previous season unchanged.")
        return 0
    previous_yahoo = database.get("yahoo", {}) if same_season else {}
    confirmed_week = int(previous_yahoo.get("finalizedThrough", 0) or 0)
    recorded = int(previous_yahoo.get("week", 0) or 0)
    preserve_manual = previous_yahoo.get("source") == "manual" and week < recorded
    preserve_confirmed = week < confirmed_week
    hub = collect_hub(token, key, current, end, database.get("hub", {}) if same_season else {}, api)
    if not same_season:
        team_keys = {team.get("key") for team in hub.get("teams", [])}
        if (hub.get("leagueKey") != key or len(team_keys) != 10 or hub.get("errors")
                or team_keys != {row["teamKey"] for row in standings}):
            raise RuntimeError("Cannot switch seasons on an incomplete Yahoo snapshot")
        archive_season(database)
    database["hub"] = hub
    if preserve_manual or preserve_confirmed:
        if regular_end is not None and regular_end >= max(confirmed_week, recorded):
            database["yahoo"]["regularSeasonEnd"] = regular_end
        database["yahoo"]["stale"] = True
        print("::warning::Unable to reverify all weeks; retained previously confirmed standings and refreshed the live matchup feed.")
        store_records(database, credential)
        return 0
    if week == 0:
        # Keep the encrypted historical data intact, but explicitly mark the old
        # unverified standings unavailable so the frontend cannot display them.
        database["yahoo"] = {**previous_yahoo, "standingsAvailable": False, "finalizedThrough": 0, "week": 0}
        print("::warning::No completed week could be verified; standings unavailable while the live matchup feed continues.")
        store_records(database, credential)
        return 0
    same = (
        database.get("currentSeason") == str(season)
        and database.get("currentStandings") == standings
        and database.get("matchups") == matchups
        and database.get("yahoo", {}).get("leagueName") == name
    )
    if same and not database.get("hub") and ENCRYPTED.exists():
        print(f"Yahoo results unchanged through Week {week}; no new commit.")
        return 0
    database.update({
        "currentSeason": str(season),
        "currentTeams": [r["name"] for r in standings],
        "currentStandings": standings,
        "matchups": matchups,
        "yahoo": {
            "source": "live",
            "standingsAvailable": True,
            "finalizedThrough": week,
            "regularSeasonEnd": regular_end,
            "leagueName": name,
            "lastUpdated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "week": week,
        },
    })
    store_records(database, credential)
    print(f"Updated encrypted results through Week {week} for {len(standings)} teams.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Update failed safely; no new plaintext Yahoo records committed: {exc}", file=sys.stderr)
        raise
