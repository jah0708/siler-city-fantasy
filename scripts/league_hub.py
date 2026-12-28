"""Read-only league dashboard imports. Never collect private claims or pending trades."""
from __future__ import annotations
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from math import isfinite
from time import sleep
from verify_postseason import verify_postseason, report_postseason


def value(node, key, default=None):
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for v in node.values():
            found = value(v, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for v in node:
            found = value(v, key)
            if found is not None:
                return found
    return default


def entities(node, key):
    """Stop at the entity boundary: don't duplicate nested entities."""
    if isinstance(node, dict):
        if key in node:
            return [node[key]]
        return [v for child in node.values() for v in entities(child, key)]
    if isinstance(node, list):
        return [v for child in node for v in entities(child, key)]
    return []


def num(v):
    try:
        result = float(v)
        return round(result, 2) if isfinite(result) and not isinstance(v, bool) else None
    except (ValueError, TypeError, OverflowError):
        return None


def player(entity):
    name = value(entity, 'name', {})
    name = name.get('full', '') if isinstance(name, dict) else str(name)
    stat_data = value(entity, 'player_stats', {})
    stats = {str(value(s, 'stat_id')): value(s, 'value') for s in entities(stat_data, 'stat')}
    ownership = value(entity, 'ownership', {})
    return {
        'key': str(value(entity, 'player_key') or ''), 'name': name,
        'position': value(entity, 'display_position', ''),
        'eligible': [x for x in entities(value(entity, 'eligible_positions', []), 'position') if isinstance(x, str)],
        'nflTeam': value(entity, 'editorial_team_abbr', ''),
        'status': value(entity, 'status', ''),
        'statusNote': value(entity, 'status_full', ''),
        'slot': value(value(entity, 'selected_position', {}), 'position', ''),
        'bye': value(value(entity, 'bye_weeks', {}), 'week'),
        'image': value(value(entity, 'headshot', {}), 'url', ''),
        'points': num(value(value(entity, 'player_points', {}), 'total')),
        'stats': stats, 'ownership': value(ownership, 'ownership_type', ''),
    }


def checked_items(data, container, item):
    """Distinguish an explicitly empty collection from a missing/truncated response."""
    page = value(data, container)
    if not isinstance(page, (dict, list)) or page == {}:
        raise ValueError('Missing collection')
    items = entities(page, item)
    if isinstance(page, dict) and 'count' in page:
        if int(page['count']) != len(items):
            raise ValueError('Incomplete collection')
    elif page and not items:
        raise ValueError('Malformed collection')
    return items


def player_page(data):
    rows = [player(p) for p in checked_items(data, 'players', 'player')]
    if any(not p['key'] or not p['name'] for p in rows) or len({p['key'] for p in rows}) != len(rows):
        raise ValueError('Invalid player page')
    return rows


def check_player_scores(rows, prior):
    # Compare only matching identities in the same scoring period. Drops,
    # acquisitions, players yet to score, and corrections to zero are valid.
    saved = {p['key'] for p in prior if p.get('points') is not None}
    if any(p['key'] in saved and p['points'] is None for p in rows):
        raise ValueError('Previously saved player points missing')


def completed_move(move):
    return (isinstance(move, dict) and move.get('type') in ('add', 'drop', 'add/drop', 'trade')
            and str(move.get('status', '')).strip().lower() in ('successful', 'completed'))


def confirmed_transactions(hub):
    """Apply the same privacy rule to old snapshots, including when Yahoo is down."""
    if 'transactions' not in hub:
        return hub
    return {**hub, 'transactions': [t for t in hub['transactions'] if completed_move(t)]}


def verify_games(weeks, prior):
    """Validate every previously observed week without assuming a fixed playoff size."""
    for w, old in prior.items():
        if len(weeks.get(w, [])) < len(old):
            raise ValueError('Previously saved games missing')
    for w, games in weeks.items():
        old = {frozenset(t['key'] for t in g['teams']): g for g in prior.get(w, [])}
        pairs = {frozenset(t['key'] for t in g['teams']) for g in games}
        if len({key for pair in pairs for key in pair}) != 2 * len(games):
            raise ValueError('A team appears twice in the same week')
        if any(pair not in pairs for pair, g in old.items() if g.get('status') == 'postevent'):
            raise ValueError('A previously final pairing disappeared')
        for game in games:
            pair = frozenset(t['key'] for t in game['teams'])
            previous = old.get(pair, {})
            if game.get('winnerKey') and game['winnerKey'] not in pair:
                raise ValueError('Unexpected winner')
            if previous.get('status') == 'postevent' and game['status'] != 'postevent':
                raise ValueError('Final status missing')
            if previous.get('winnerKey') and not game.get('winnerKey'):
                raise ValueError('Final winner missing')
            # An omitted classification is not an explicit Yahoo correction.
            # Carry it forward only for the exact same pair and week.
            for label in ('playoffs', 'isConsolation'):
                if game.get(label) is None and previous.get(label) is not None:
                    game[label] = previous[label]
            scores = {t['key']: t.get('points') for t in previous.get('teams', [])}
            if any(t['points'] is None and (game['status'] == 'postevent' or scores.get(t['key']) is not None)
                   for t in game['teams']):
                raise ValueError('Actual score missing')


def playoff_seed(team, size):
    raw = str(value(team, 'playoff_seed', '')).strip()
    return int(raw) if raw.isdecimal() and 1 <= int(raw) <= size else None


def collect(token, league_key, current, end, previous, api):
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    previous = previous if isinstance(previous, dict) and previous.get('leagueKey', league_key) == league_key else {}
    hub = dict(confirmed_transactions(previous))
    hub.update(version=1, leagueKey=league_key, week=current, checkedAt=now, errors={})
    sections = dict(previous.get('sections', {}))
    hub['sections'] = sections

    def section(name, fetch):
        try:
            result = fetch()
            hub[name] = result
            sections[name] = {'updatedAt': now, 'status': 'ok'}
        except Exception as exc:
            # Do not expose exception bodies or account details to public CI logs.
            hub['errors'][name] = 'Latest refresh unavailable; showing the last saved data.'
            sections[name] = {**sections.get(name, {}), 'status': 'stale' if name in hub else 'unavailable'}
            print(f'::warning::League hub {name} refresh unavailable ({type(exc).__name__}, HTTP {getattr(exc, 'code', 'n/a')}).')

    def get(path):
        for attempt in range(3):
            try:
                return api(path, token)
            except Exception as exc:
                if attempt == 2 or getattr(exc, 'code', 0) not in (429, 500, 502, 503, 504):
                    raise
                sleep(2 ** attempt)

    def teams():
        result = []
        for t in entities(get(f'league/{league_key}/teams'), 'team'):
            managers = entities(value(t, 'managers', {}), 'manager')
            result.append({'key': value(t, 'team_key'), 'name': value(t, 'name', ''),
                'logo': value(value(t, 'team_logos', {}), 'url', ''),
                'managers': [value(m, 'nickname', 'Manager') for m in managers],
                'moves': value(t, 'number_of_moves'), 'trades': value(t, 'number_of_trades')})
        if (len(result) != 10 or len({t['key'] for t in result}) != 10
                or any(not t['key'] or not t['name'] for t in result)):
            raise ValueError('Incomplete team list')
        return result
    section('teams', teams)
    def categories():
        data = get(f'game/{league_key.split(".")[0]}/stat_categories')
        result = {str(value(s, 'stat_id')): value(s, 'display_name', value(s, 'name', 'Stat'))
                  for s in entities(data, 'stat') if value(s, 'stat_id') is not None}
        if not result or not set(previous.get('statCategories', {})).issubset(result):
            raise ValueError('Incomplete stat categories')
        return result
    section('statCategories', categories)
    keys = [t['key'] for t in hub.get('teams', [])]
    if not keys:
        return hub

    def rosters():
        history = dict(previous.get('rosters', {}))
        needed = [week for week in range(1, current + 1) if str(week) not in history or week >= current - 1]
        def one(task):
            week, key = task
            data = get(f'team/{key}/roster;week={week}/players/stats;type=week;week={week}')
            players = player_page(data)
            old = history.get(str(week), {}).get(key, [])
            if not players or (week < current and len(players) < len(old)):
                raise ValueError('Incomplete roster')
            check_player_scores(players, old)
            return week, key, players
        with ThreadPoolExecutor(max_workers=4) as pool:
            fetched = list(pool.map(one, [(w, k) for w in needed for k in keys]))
        for week in needed:
            history[str(week)] = {key: ps for w, key, ps in fetched if w == week}
        return history
    section('rosters', rosters)

    def season_players():
        if sections['rosters']['status'] != 'ok':
            raise ValueError('Cannot refresh season players without current rosters')
        unique = sorted({p['key'] for roster in hub.get('rosters', {}).get(str(current), {}).values() for p in roster})
        result = {}
        for start in range(0, len(unique), 25):
            ids = ','.join(unique[start:start+25])
            data = get(f'league/{league_key}/players;player_keys={ids}/stats;type=season')
            result.update({p['key']: p for p in player_page(data)})
        if set(result) != set(unique) or not unique:
            raise ValueError('Incomplete player stats')
        check_player_scores(result.values(), previous.get('playerStats', {}).values())
        return result
    section('playerStats', season_players)

    def available():
        result, seen = [], set()
        # A useful, bounded pool sorted by actual season points; never claim it is the entire universe.
        for start in range(0, 200, 25):
            data = get(f'league/{league_key}/players;status=A;sort=PTS;sort_type=season;start={start};count=25;out=ownership/stats;type=season')
            page = player_page(data)
            for p in page:
                if p['key'] and p['key'] not in seen:
                    seen.add(p['key']); result.append(p)
            if len(page) < 25:
                break
        if not result or len(result) < len(previous.get('available', [])):
            raise ValueError('No available player data')
        check_player_scores(result, previous.get('available', []))
        return result
    section('available', available)

    def transactions():
        result, seen = [], set()
        # Page by raw Yahoo offset. Pending moves must not displace completed ones.
        for start in range(0, 200, 25):
            data = get(f'league/{league_key}/transactions;types=add,drop,trade;start={start};count=25')
            page = checked_items(data, 'transactions', 'transaction')
            for t in page:
                # Do not inherit the type or status of a nested player.
                meta = t if isinstance(t, dict) else {k: v for part in t if isinstance(part, dict)
                                                     for k, v in part.items() if k != 'players'}
                if not completed_move(meta):
                    continue
                key = meta.get('transaction_key')
                if not key or not meta.get('timestamp'):
                    raise ValueError('Incomplete transaction')
                if key in seen:
                    continue
                seen.add(key)
                moves = []
                for p in checked_items(t, 'players', 'player'):
                    details = value(p, 'transaction_data', {})
                    moves.append({'name': player(p)['name'], 'type': value(details, 'type', ''),
                        'from': value(details, 'source_team_name', ''), 'to': value(details, 'destination_team_name', '')})
                if not moves or any(not move['name'] for move in moves):
                    raise ValueError('Missing transaction players')
                result.append({'key': key, 'type': meta['type'], 'status': meta['status'],
                    'timestamp': meta['timestamp'], 'players': moves})
            if len(result) >= 100:
                return result[:100]
            if len(page) < 25:
                break
        if len(result) < len(hub.get('transactions', [])):
            raise ValueError('Truncated transaction history')
        return result
    section('transactions', transactions)

    def draft():
        picks = [{'pick': value(d, 'pick'), 'round': value(d, 'round'),
                  'teamKey': value(d, 'team_key'), 'playerKey': value(d, 'player_key'),
                  'cost': value(d, 'cost')} for d in entities(get(f'league/{league_key}/draftresults'), 'draft_result')]
        if (not picks or len(picks) < len(previous.get('draft', []))
                or len({str(d['pick']) for d in picks}) != len(picks)
                or any(not d['pick'] or not d['playerKey'] or d['teamKey'] not in keys for d in picks)):
            raise ValueError('Draft results unavailable')
        known = dict(hub.get('playerStats', {}))
        unknown = sorted({d['playerKey'] for d in picks} - set(known))
        for start in range(0, len(unknown), 25):
            data = get(f'league/{league_key}/players;player_keys={",".join(unknown[start:start+25])}')
            known.update({p['key']: p for p in player_page(data)})
        if any(k not in known for k in unknown):
            raise ValueError('Draft player details unavailable')
        for d in picks:
            p = known.get(d['playerKey'], {})
            d.update(name=p.get('name', 'Player unavailable'), position=p.get('position', ''))
        return sorted(picks, key=lambda p: int(p['pick'] or 0))
    section('draft', draft)

    # Retain both teams' original views in memory until verification. Neither
    # deduplicated schedule rows nor a prior snapshot are independent evidence.
    team_feeds = {}
    def schedule():
        requested = ','.join(str(w) for w in range(1, end + 1))
        for key in keys:
            data = get(f'team/{key}/matchups;weeks={requested}')
            team_feeds[key] = checked_items(data, 'matchups', 'matchup')
        result, seen = {}, set()
        for page in team_feeds.values():
            for m in page:
                week = str(value(m, 'week', ''))
                pair = []
                for t in entities(m, 'team'):
                    pair.append({'key': value(t, 'team_key'), 'name': value(t, 'name', ''),
                                 'points': num(value(value(t, 'team_points', {}), 'total')),
                                 'projected': num(value(value(t, 'team_projected_points', {}), 'total'))})
                if len(pair) != 2:
                    continue
                if not week.isdecimal() or not 1 <= int(week) <= end or any(
                        t['key'] not in keys or not t['name'] for t in pair) or pair[0]['key'] == pair[1]['key']:
                    raise ValueError('Invalid scheduled game')
                identity = (week, tuple(sorted(p['key'] for p in pair)))
                if identity in seen:
                    continue
                seen.add(identity)
                result.setdefault(week, []).append({'teams': pair, 'status': value(m, 'status', ''),
                                                   'playoffs': value(m, 'is_playoffs')})
        if not result:
            raise ValueError('No schedule')
        verify_games(result, previous.get('schedule', {}))
        return result
    section('schedule', schedule)

    def playoffs():
        # Yahoo controls the actual bracket. Custom adjusted standings can show
        # a qualification picture, but must not invent Yahoo's final seeding.
        settings = get(f'league/{league_key}/settings')
        uses = value(settings, 'uses_playoff')
        start = value(settings, 'playoff_start_week')
        flag = str(uses).lower() if uses is not None else ''
        old_weeks = previous.get('playoffs', {}).get('weeks', {})
        if flag in ('0', 'false'):
            if old_weeks:
                raise ValueError('Playoff settings contradict saved results')
            return {'enabled': False, 'startWeek': None, 'endWeek': end,
                    'teamsCount': 0, 'weeks': {}}
        if flag not in ('1', 'true') and not (not flag and start is not None):
            raise ValueError('Yahoo playoff settings unavailable')
        start = int(start)
        count = int(value(settings, 'num_playoff_teams'))
        if not 1 <= start <= end or not 2 <= count <= len(keys):
            raise ValueError('Invalid Yahoo playoff settings')
        weeks = {}
        cached_seeds = {t['key']: t['seed'] for games in old_weeks.values() for g in games
                        for t in g['teams'] if t.get('seed')}
        cached_seeds.update(previous.get('playoffs', {}).get('seeds', {}))
        boards = {}
        for week in range(start, min(current, end) + 1):
            data = get(f'league/{league_key}/scoreboard;week={week}')
            games, seen = [], set()
            boards[str(week)] = checked_items(data, 'matchups', 'matchup')
            for matchup in boards[str(week)]:
                if str(value(matchup, 'week', week)) != str(week):
                    raise ValueError('Unexpected playoff week')
                raw_playoff = str(value(matchup, 'is_playoffs', '')).lower()
                raw_consolation = str(value(matchup, 'is_consolation', '')).lower()
                pair = []
                for team in entities(matchup, 'team'):
                    pair.append({'key': value(team, 'team_key'), 'name': value(team, 'name', ''),
                                 'points': num(value(value(team, 'team_points', {}), 'total')),
                                 'seed': playoff_seed(team, len(keys))})
                if len(pair) != 2:
                    continue
                if any(t['key'] not in keys or not t['name'] for t in pair):
                    raise ValueError('Invalid playoff team')
                identity = tuple(sorted(t['key'] for t in pair))
                if identity[0] == identity[1] or identity in seen:
                    continue
                seen.add(identity)
                consolation = (True if raw_consolation in ('1', 'true') else
                               False if raw_consolation in ('0', 'false') else None)
                playoff_flag = ('1' if raw_playoff in ('1', 'true') else
                                '0' if raw_playoff in ('0', 'false') else None)
                games.append({'teams': pair, 'status': value(matchup, 'status', ''),
                              'playoffs': playoff_flag,
                              'isConsolation': consolation,
                              'winnerKey': value(matchup, 'winner_team_key')})
            if games:
                weeks[str(week)] = games
        verify_games(weeks, old_weeks)
        # One current standings observation covers even teams on a bye.
        # Never substitute rank or overwrite league-adjusted standings.
        standing_teams = []
        if current >= start:
            try:
                standings = get(f'league/{league_key}/standings')
                standing_teams = checked_items(standings, 'teams', 'team')
            except Exception:
                print('::warning::Optional Yahoo playoff seeds unavailable.')
        info = {'enabled': True, 'startWeek': start, 'endWeek': end,
                'teamsCount': count, 'weeks': weeks, 'seeds': {}, 'seedSources': {}}
        check = verify_postseason(info, keys, current, boards, team_feeds, standing_teams, cached_seeds)
        if check['status'] in ('verified', 'live') and any(
                sections[s]['status'] != 'ok' for s in ('teams', 'schedule')):
            check['status'] = 'incomplete'
        info['verification'] = check
        report_postseason(check)
        return info
    section('playoffs', playoffs)
    if sections['playoffs']['status'] != 'ok':
        check = {'status': 'incomplete', 'refreshFailed': 1, 'weeks': {}}
        if hub.get('playoffs', {}).get('verification', {}).get('status') in ('verified', 'live'):
            hub['playoffs'] = {**hub['playoffs'], 'verification': check,
                               'seedSources': {k: 'saved' for k in hub['playoffs'].get('seeds', {})}}
        report_postseason(check)
    print('League hub imported: ' + ', '.join(f'{k}={len(hub.get(k, []))}' for k in ['teams','rosters','playerStats','available','transactions','draft','schedule']))
    return hub
