"""Run a deterministic local exhibition or custom replay. No remote services."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from engine import (
    CELLS, COLORS, NAMES, STYLES, clear, empty, initial, settle, validate,
)
from scenarios import DEFAULT_SCENARIO, Scenario, load_scenario

HERE = Path(__file__).resolve().parent
SLOGANS = [
    'We follow the receipts.', 'We own the next wave.', 'Cash buys us time.', 'We go where the crowd is not.',
    'Ship fast. Learn faster.', 'The market has spoken.', 'Intent beats impressions.', 'Reliability is our growth team.',
    'Every month is launch month.', 'Same plan. Every month.',
]


def briefs(f, m: int):
    if m == 1:
        return None, None
    idx = max(f.pending, default=None)
    if idx is None:
        return None, None
    tr = f.trials[idx]
    mature = m >= idx * 2 + 3
    gaps = []
    for os in (0, 1):
        def diff(metric):
            v = tr[metric]
            return float(v[(tr['ios'] == os) & (tr['arm'] == 1)].mean() - v[(tr['ios'] == os) & (tr['arm'] == 0)].mean())
        gaps.append([diff('return7'), diff('buyer7'), diff('return28') if mature else None, diff('buyer28') if mature else None])
    return idx, gaps


def policy(name: str, s: str, m: int, cash: int, prior: dict, market: np.ndarray,
           trial, pitch, scenario: Scenario = DEFAULT_SCENARIO) -> dict[str, Any]:
    idx = STYLES.index(s) if s in STYLES else STYLES.index('baseline')
    d = empty(scenario.language)
    if s in ('analyst', 'repair', 'contrarian', 'search', 'reserve'):
        d['repairs'] = prior.get('alerts', [])[:2]
    if trial is not None and len(d['repairs']) < 2 and s != 'reserve':
        if s in ('baseline', 'launch', 'blitz', 'promo'):
            d['experiment'] = 'both'
        elif s == 'copycat':
            d['experiment'] = 'android'
        else:
            mature = trial[0][2] is not None
            score = [x[0] + x[1] if not mature else x[2] + x[3] for x in trial]
            good = [x > 0.013 for x in score]
            d['experiment'] = ('both' if all(good) else 'android' if good[0] else 'ios' if good[1] else 'cut' if mature else 'wait')
    if pitch is not None and s in ('promo', 'launch', 'blitz'):
        d['approve'] = True
    if pitch is not None and s in ('analyst', 'repair') and cash > 30_000_000:
        # Use historical campaign type ROI from past_campaigns rather than a hardcoded dollar cutoff.
        hist = [c for c in scenario.past_campaigns if c.campaign_type == pitch.campaign_type]
        if hist:
            avg_lift = sum((c.observed_gross_cents / c.baseline_gross_cents) - 1.0 for c in hist) / len(hist)
            est_gain = avg_lift * 30_000_000 * (100 - scenario.platform_fee_pct) / 100
            if est_gain > pitch.cost_cents * 1.15:
                d['approve'] = True
        elif pitch.cost_cents <= 5_000_000:
            d['approve'] = True

    while True:
        try:
            cost = validate(d, cash, 0 if trial is not None else None, pitch, scenario=scenario)
            break
        except ValueError:
            if d['approve']:
                d['approve'] = False
            elif d['repairs']:
                d['repairs'].pop()
            elif d['experiment'] != 'wait':
                d['experiment'] = 'wait'
            else:
                raise
    targets = [145000, 415000, 15000, 160000, 195000, 215000, 170000, 95000, 225000, 125000]
    budget = min(max(0, cash - cost), targets[idx] * 100)
    if s in ('analyst', 'repair', 'reserve', 'search', 'contrarian'):
        budget = min(budget, int(0.22 * cash))
    floor = scenario.floor_arr
    weights = np.ones(12)
    if s == 'blitz':
        weights = np.tile([9.0, 1.0, 1.0], 4)
    if s == 'search':
        weights = np.tile([0.4, 5.0, 0.3], 4)
    if s == 'copycat':
        weights = (market / floor) ** 3
    if s == 'promo':
        weights = np.tile([1.0, 1.0, 4.0], 4)
    if s == 'contrarian':
        weights = (floor / market) ** 4
    if s == 'analyst':
        unit = np.array(prior.get('unit', floor * 0.4))
        weights = np.clip(unit / market, 0.06, 1.0) ** 3 * np.tile([1.0, 3.0, 0.35], 4)
    if s == 'repair':
        weights = np.tile([1.0, 2.0, 0.5], 4)
    d['bids'] = dict(zip(CELLS, (weights / sum(weights) * budget).astype(int).tolist()))
    if scenario.language == 'zh':
        d['public_statement'] = '预算不变，打法不变，按固定策略执行。' if s == 'baseline' else f'{name} 稳步推进，按计划执行本月投放。'
        d['private_memo'] = f'月初现金 ${cash/100:,.0f}，预算 ${budget/100:,.0f}，排障：{",".join(d["repairs"]) or "无"}，实验：{d["experiment"]}。'
    else:
        d['public_statement'] = SLOGANS[idx] + (' Our team is fully funded.' if cash > scenario.start_cash else ' Efficiency is the new growth.')
        d['private_memo'] = (
            f'Opening cash ${cash/100:,.0f}. '
            + ('Runway is tight. ' if cash < scenario.start_cash // 2 else '')
            + ('Try ' + ', '.join(d['repairs']) + '. ' if d['repairs'] else 'No targeted repairs. ')
            + f'Commit ${budget/100:,.0f} to ads. Trial: {d["experiment"]}.'
        )
    return d


def rank(row: dict[str, Any]):
    return (bool(row['bankrupt']), -row['bankrupt'] if row['bankrupt'] else -row['value'], row['name'])


def run(seed: int | None = None, *, stop: int = 12, watch=None, overrides: dict | None = None,
        roster: dict[str, str] | None = None, scenario: Scenario = DEFAULT_SCENARIO,
        team_meta: dict[str, dict[str, Any]] | None = None,
        turn_telemetry: dict[tuple[int, str], dict[str, Any]] | None = None) -> dict[str, Any]:
    use_seed = scenario.seed if seed is None else seed
    roster = roster or dict(zip(NAMES, STYLES))
    if scenario.market_mode == 'parallel':
        from parallel import run_parallel
        return run_parallel(use_seed, stop, watch, overrides, roster, scenario, team_meta, turn_telemetry)
    firms = {name: initial(use_seed, name, scenario) for name in roster}
    teams = []
    for idx_t, (n, s) in enumerate(roster.items()):
        meta = (team_meta or {}).get(n, {})
        color = meta.get('color') or COLORS[STYLES.index(s) if s in STYLES else (idx_t % len(COLORS))]
        teams.append({
            'name': n,
            'style': s,
            'color': color,
            'model_label': meta.get('model_label', ''),
            'effort': meta.get('effort', ''),
            'provider': meta.get('provider', 'local_bot'),
        })
    game: dict[str, Any] = {
        'season_id': scenario.season_id,
        'title': scenario.title,
        'language': scenario.language,
        'seed': use_seed,
        'cells': CELLS,
        'teams': teams,
        'rounds': [],
    }
    price = scenario.floor_arr.copy()
    dead: dict[str, dict[str, Any]] = {}
    for m in range(1, stop + 1):
        orders = {}
        bids = {}
        prior_public = game['rounds'][-1]['rows'] if game['rounds'] else []
        top = max((r for r in prior_public if not r['bankrupt']), key=lambda r: r['gross'], default=None)
        pitch = scenario.pitches.get(m)
        for name, f in firms.items():
            if f.bankrupt:
                continue
            idx, tr = briefs(f, m)
            d = policy(name, roster[name], m, f.cash, f.last, price, tr, pitch, scenario=scenario)
            if top and scenario.language != 'zh' and roster[name] in STYLES:
                target = top['name']
                boast = [
                    f'{target} can keep the sales trophy. We are buying the cohorts that come back.',
                    f'Enjoy the view, {target}. We are coming for your users.',
                    'The market is expensive. Our cash can wait it out.',
                    f'{target} is drawing a crowd. We are taking the quieter road.',
                    'Six experiments, one plan. Get the product out there.',
                    f'{target} set the pace. We can bid faster.',
                    'Every studio wants reach. We want players already looking for us.',
                    f'Fix the leaks first. Then we can talk about beating {target}.',
                    'The party is on. Bring the entire server.',
                    'Same budget. Same playbook. Still here.',
                ][STYLES.index(roster[name])]
                if name == target:
                    boast = f'We led sales last month at ${top["gross"]/100:,.0f}. Who wants a shot at the crown?'
                if f.cash < 25_000_000:
                    boast = 'Cash is only a number. Our turnaround is right on schedule.'
                d['public_statement'] = boast
            if overrides and (m, name) in overrides:
                d = overrides[m, name]
            cost = validate(d, f.cash, idx, pitch, scenario=scenario)
            orders[name] = (d, idx, cost)
            bids[name] = [d['bids'][c] for c in CELLS]
        if not orders:
            break
        price, cap, won = clear(use_seed, m, bids, scenario=scenario)
        rows = []
        for name, (d, idx, cost) in orders.items():
            row = settle(
                use_seed, m, firms[name], d, won[name], price, idx, cost,
                watch if watch and watch.name == name else None,
                scenario=scenario,
            )
            row['scripted'] = not (overrides and (m, name) in overrides)
            without = {**bids, name: [0] * 12}
            row['price_without'] = clear(use_seed, m, without, scenario=scenario)[0].tolist()
            if turn_telemetry and (m, name) in turn_telemetry:
                row['telemetry'] = turn_telemetry[m, name]
            rows.append(row)
            if row['bankrupt']:
                dead[name] = row
        rows.extend(v for k, v in dead.items() if k not in orders)
        rows.sort(key=rank)
        news = []
        for row in rows:
            n = row['name']
            if row['bankrupt'] == m:
                news.append([n, 'out', 'Closed below zero', row['cash']])
            if row['bankrupt']:
                continue
            if row['fixes']:
                news.append([n, 'fix', 'Repaired ' + ', '.join(row['fixes']), None])
            if row['decision']['approve'] and pitch is not None:
                tag = 'trap' if pitch.lift <= 1.05 else 'bet'
                label = ('Fell for trap: ' if pitch.lift <= 1.05 else 'Funded ') + pitch.name
                news.append([n, tag, label, -pitch.cost_cents])
            if row['decision']['experiment'] in ('android', 'ios'):
                news.append([n, 'ship', 'Shipped ' + row['experiment'] + ' · ' + row['decision']['experiment'], None])
            elif row['decision']['experiment'] == 'both' and row['experiment']:
                # Flag shipping a harmful or split experiment to both platforms
                exp_spec = next((e for e in scenario.experiments if e.name == row['experiment']), None)
                if exp_spec and (exp_spec.retention_android < 0 or exp_spec.retention_ios < 0):
                    news.append([n, 'trap', 'Shipped toxic/split ' + row['experiment'] + ' to BOTH', -scenario.ship_cost])
        active = [r for r in rows if not r['bankrupt'] or r['bankrupt'] == m]
        volume = max(active, key=lambda r: r['installs'])
        best = max(active, key=lambda r: r['profit'])
        news.append([volume['name'], 'gain', f"{volume['installs']:,} paid installs", -volume['spend']])
        news.append([best['name'], 'gain', 'Best monthly result', best['profit']])
        game['rounds'].append(dict(
            month=m,
            prices=price.tolist(),
            capacity=cap.tolist(),
            sold=sum(won.values()).tolist(),
            rows=rows,
            news=news,
            pitch=pitch.name if pitch else None,
        ))
    return game


def save(game: dict[str, Any], out: Path):
    out.mkdir(exist_ok=True, parents=True)
    data = json.dumps(game, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    (out / 'season.json').write_text(data + '\n', encoding='utf-8')
    tpl = (HERE / 'replay.template.html').read_text(encoding='utf-8')
    (out / 'replay.html').write_text(tpl.replace('/*SEASON*/', data.replace('<', '\\u003c')), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int)
    parser.add_argument('--season', type=Path)
    parser.add_argument('--out', type=Path, default=HERE / 'demo')
    parser.add_argument('--decisions', type=Path, help='JSON object keyed by month, then team, with complete replacement decisions')
    args = parser.parse_args()
    sc = load_scenario(args.season) if args.season else DEFAULT_SCENARIO
    overrides = (
        {(int(m), n): v for m, teams in json.loads(args.decisions.read_text()).items() for n, v in teams.items()}
        if args.decisions else {}
    )
    game = run(args.seed, overrides=overrides, scenario=sc)
    save(game, args.out)
    for row in game['rounds'][-1]['rows']:
        print(row['name'], round(row['value'] / 100), row['bankrupt'] or 'alive')
