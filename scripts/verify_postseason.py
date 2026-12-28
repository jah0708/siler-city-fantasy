"""Compare Yahoo's independent postseason views in memory. Log counts only."""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import json


def _nodes(data, name):
    if isinstance(data, list):
        for item in data:
            yield from _nodes(item, name)
    elif isinstance(data, dict):
        if name in data:
            yield data[name]
        else:
            for item in data.values():
                yield from _nodes(item, name)


def _get(data, name):
    return next(_nodes(data, name), None)


def _flag(raw):
    return {'1': True, 'true': True, '0': False, 'false': False}.get(str(raw).lower())


def _points(raw):
    try:
        score = Decimal(str(raw))
        return score if score.is_finite() else None
    except InvalidOperation:
        return None


def _seed(raw, size):
    s = str(_get(raw, 'playoff_seed') or '')
    return int(s) if s.isdecimal() and len(s) <= 2 and 1 <= int(s) <= size else None


def _read_game(raw):
    # Read the provider payload independently of the UI serializer. Never
    # substitute another nested total (e.g. a projection) for team_points.
    teams = list(_nodes(raw, 'team'))
    scores = {_get(t, 'team_key'): _points(_get(_get(t, 'team_points'), 'total')) for t in teams}
    return {'scores': scores, 'status': _get(raw, 'status'), 'winner': _get(raw, 'winner_team_key'),
            'playoffs': _flag(_get(raw, 'is_playoffs')), 'isConsolation': _flag(_get(raw, 'is_consolation')),
            'teams': teams, 'bye': _flag(_get(raw, 'is_bye')) is True}


def _index(raw_games, week, keys, owner, counts, byes, seeds):
    result = {}
    for raw in raw_games:
        observed = _get(raw, 'week')
        if owner is not None and str(observed) != week:
            continue
        if observed is not None and str(observed) != week:
            counts['invalidRows'] += 1
            continue
        row = _read_game(raw)
        pair = frozenset(row['scores'])
        if owner is not None and owner not in pair:
            continue
        if not pair <= keys:
            counts['invalidRows'] += 1
            continue
        for t in row['teams']:
            seed = _seed(t, len(keys))
            if seed:
                seeds[_get(t, 'team_key')].add(seed)
        if len(pair) == 1 and row['bye']:
            byes.update(pair)
            continue
        if len(pair) != 2 or len(row['teams']) != 2 or pair in result:
            counts['invalidRows'] += 1
            continue
        result[pair] = row
    return result


def _compare(game, board, mirrors, counts):
    views = [board] + mirrors
    status = game.get('status')
    live = status == 'midevent'
    if status not in ('preevent', 'midevent', 'postevent') or any(not v['status'] for v in views):
        counts['statusesMissing'] += 1
    elif any(v['status'] != status for v in views):
        counts['statusDifferences'] += 1
    if status == 'postevent':
        counts['finalGames'] += 1
        winner = game.get('winnerKey')
        if not winner or any(not v['winner'] for v in views):
            counts['winnersMissing'] += 1
        elif any(v['winner'] != winner for v in views):
            counts['winnerDifferences'] += 1
        elif winner not in board['scores'] or any(
                score is not None and board['scores'][winner] is not None and score > board['scores'][winner]
                for score in board['scores'].values()):
            counts['winnerDifferences'] += 1
        elif len(mirrors) == 2:
            counts['winnersMatched'] += 1
    elif live:
        counts['liveGames'] += 1
    else:
        counts['scheduledGames'] += 1
    for label in ('playoffs', 'isConsolation'):
        facts = {v[label] for v in views if v[label] is not None}
        if board[label] is None and len(facts) == 1:
            observed = next(iter(facts))
            game[label] = str(int(observed)) if label == 'playoffs' else observed
            counts['labelsFromTeams'] += 1
        if len(facts) > 1 or (facts and _flag(game.get(label)) not in facts):
            counts['flagDifferences'] += 1
        elif len(mirrors) != 2 or any(v[label] is None for v in views):
            counts['flagsMissing'] += 1
        else:
            counts['flagsMatched'] += 1
    if game.get('isConsolation') is True:
        counts['consolationGames'] += 1
    for t in game['teams']:
        key, score = t['key'], _points(t.get('points'))
        if score is None or any(v['scores'][key] is None for v in views):
            counts['scoresMissing'] += 1
        elif score != board['scores'][key]:
            counts['scoreDifferences'] += 1
        elif any(v['scores'][key] != score for v in mirrors):
            counts['liveScoresMoved' if live else 'scoreDifferences'] += 1
        elif len(mirrors) == 2:
            counts['scoresMatched'] += 1


def _seeds(info, keys, standings, sources, saved, counts):
    seen = set()
    for t in standings:
        key = _get(t, 'team_key')
        if key not in keys or key in seen:
            counts['invalidRows'] += 1
            continue
        seen.add(key)
        seed = _seed(t, len(keys))
        if seed:
            sources['standings'][key].add(seed)
    counts['standingsTeams'] = len(seen)
    candidates = {}
    for key in keys:
        facts = set().union(*(values.get(key, set()) for values in sources.values()))
        if len(facts) > 1:
            counts['seedDifferences'] += 1
        for source, values in sources.items():
            if len(values.get(key, ())) == 1:
                candidates[key] = (next(iter(values[key])), source)
                break
        if not facts and type(saved.get(key)) is int and 1 <= saved[key] <= len(keys):
            candidates[key] = (saved[key], 'saved')
    active = Counter(seed for seed, origin in candidates.values() if origin != 'saved')
    cached = Counter(seed for seed, origin in candidates.values() if origin == 'saved')
    seeds, origins = {}, {}
    for key, (seed, source) in candidates.items():
        if source == 'saved' and (active[seed] or cached[seed] > 1):
            continue
        if active[seed] > 1:
            counts['seedDifferences'] += 1
            continue
        seeds[key], origins[key] = seed, source
        if source == 'saved':
            counts['savedSeeds'] += 1
        if sources['standings'].get(key) == {seed} and all(
                not values.get(key) or values[key] == {seed} for values in sources.values()):
            counts['seedsMatched'] += 1
    counts['standingSeeds'] = len(sources['standings'])
    counts['teams'] = len(keys)
    counts['seedsUnconfirmed'] = len(keys) - counts['seedsMatched']
    for games in info['weeks'].values():
        for game in games:
            for team in game['teams']:
                team['seed'] = seeds.get(team['key'])
    info.update(seeds=seeds, seedSources=origins)


def verify_postseason(info, keys, current, boards, team_feeds, standings, saved):
    """Consume only this import's raw observations; cached data cannot prove freshness."""
    keys = set(keys)
    sources = {name: defaultdict(set) for name in ('scoreboard', 'standings', 'teamMatchups')}
    weeks, total = {}, Counter()
    for number in range(info['startWeek'], min(current, info['endWeek']) + 1):
        w = str(number)
        stats = Counter()
        board_byes, team_byes = set(), set()
        board = _index(boards.get(w, []), w, keys, None, stats, board_byes, sources['scoreboard'])
        team_games = defaultdict(list)
        for key in keys:
            matches = _index(team_feeds.get(key, []), w, keys, key, stats, team_byes, sources['teamMatchups'])
            for pair, game in matches.items():
                team_games[pair].append(game)
        imported = {frozenset(t['key'] for t in g['teams']): g for g in info['weeks'].get(w, [])}
        stats['games'] = len(imported)
        stats['scoreboardGames'] = len(board)
        stats['teamGames'] = len(team_games)
        stats['missingTeamViews'] = sum(2 - len(team_games.get(p, ())) for p in set(imported) | set(board))
        stats['extraTeamPairs'] = len(set(team_games) - set(board))
        stats['importDifferences'] = len(set(imported) ^ set(board))
        if not board:
            stats['emptyWeeks'] += 1
        paired = set().union(*board)
        stats['unpairedTeams'] = len(keys - paired)
        stats['explicitByes'] = len((board_byes | team_byes) - paired)
        if paired & (board_byes | team_byes):
            stats['invalidRows'] += 1
        for pair in set(imported) & set(board):
            mirrors = team_games.get(pair, [])
            stats['pairsMatched'] += int(len(mirrors) == 2)
            _compare(imported[pair], board[pair], mirrors, stats)
        weeks[w] = dict(stats)
        total.update(stats)
    if not weeks:
        return {'status': 'upcoming', 'weeks': {}}
    _seeds(info, keys, standings, sources, saved, total)
    total['teamFeeds'] = len(set(team_feeds) & keys)
    if any(total[k] for k in ('seedDifferences', 'extraTeamPairs', 'importDifferences', 'scoreDifferences',
                              'flagDifferences', 'winnerDifferences', 'statusDifferences')):
        status = 'mismatch'
    elif (total['teamFeeds'] != len(keys) or total['unpairedTeams'] != total['explicitByes']
          or any(total[k] for k in ('invalidRows', 'emptyWeeks', 'missingTeamViews', 'scoresMissing',
                                    'flagsMissing', 'statusesMissing', 'winnersMissing', 'seedsUnconfirmed'))):
        status = 'incomplete'
    elif total['liveGames'] or total['scheduledGames']:
        status = 'live'
    else:
        status = 'verified'
    return {'status': status, **total, 'weeks': weeks}


def report_postseason(result):
    # Never log the underlying API payload, exception, team keys, names or points.
    print('Yahoo postseason comparison ' + json.dumps(result, separators=(',', ':'), sort_keys=True))
