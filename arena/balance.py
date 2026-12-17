"""Development diagnostics only. Results are conditional on this roster and economy."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import statistics

from engine import CELLS, empty
from scenarios import DEFAULT_SCENARIO, Scenario, load_scenario
from season import run


def check(first: int | None = None, count: int = 32, scenario: Scenario = DEFAULT_SCENARIO):
    base_seed = scenario.seed if first is None else first
    wins = Counter()
    survivors = []
    idle = []
    outs = []
    paths = []
    baseline = []
    shutdown = []
    for seed in range(base_seed, base_seed + count):
        g = run(seed, scenario=scenario)
        assert len(g['rounds']) == 12
        last = g['rounds'][-1]['rows']
        wins[last[0]['name']] += 1
        survivors.append(sum(not r['bankrupt'] for r in last))
        outs.extend(r['bankrupt'] for r in last if r['bankrupt'])
        paths.append(len({x['rows'][0]['name'] for x in g['rounds']}))
        baseline.append(next(i for i, r in enumerate(last, 1) if r['name'] == 'Auto'))
        order = {}
        for m in (11, 12):
            original = next(r for r in g['rounds'][m - 1]['rows'] if r['name'] == 'Orbit')
            order[m, 'Orbit'] = {**original['decision'], 'bids': dict.fromkeys(CELLS, 0)}
        alt = run(seed, overrides=order, scenario=scenario)['rounds'][-1]['rows']
        def find(rows):
            return next(r for r in rows if r['name'] == 'Orbit')
        shutdown.append({k: find(alt)[k] - find(last)[k] for k in ('cash', 'value')})
        z = run(seed, overrides={(m, 'Moss'): empty(scenario.language) for m in range(1, 13)}, scenario=scenario)
        idle.append(next(i for i, r in enumerate(z['rounds'][-1]['rows'], 1) if r['name'] == 'Moss'))
    return dict(
        season_id=scenario.season_id,
        first_seed=base_seed,
        seasons=count,
        wins=dict(wins),
        survivors=survivors,
        first_exit=min(outs, default=None),
        exit_months=dict(Counter(outs)),
        mean_distinct_leaders=statistics.mean(paths),
        median_baseline_rank=statistics.median(baseline),
        stop_Orbit_ads_M11_M12=dict(
            value_improved=sum(r['value'] > 0 for r in shutdown),
            cash_improved=sum(r['cash'] > 0 for r in shutdown),
            median_value_delta_cents=statistics.median(r['value'] for r in shutdown),
            deltas=shutdown,
        ),
        idle_in_place_of_Moss=dict(wins=idle.count(1), median_rank=statistics.median(idle), ranks=idle),
    )


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--season', type=Path)
    ap.add_argument('--count', type=int, default=32)
    ap.add_argument('--out', type=Path)
    args = ap.parse_args()
    sc = load_scenario(args.season) if args.season else DEFAULT_SCENARIO
    stats = check(count=args.count, scenario=sc)
    print(json.dumps({k: v for k, v in stats.items() if k != 'stop_Orbit_ads_M11_M12'}, indent=2, ensure_ascii=False))
    print('stop_Orbit_ads_M11_M12:', {k: v for k, v in stats['stop_Orbit_ads_M11_M12'].items() if k != 'deltas'})
    out = args.out or (Path(__file__).parent / 'demo' / f'balance_{sc.season_id.lower()}.json')
    out.parent.mkdir(exist_ok=True, parents=True)
    out.write_text(json.dumps(stats, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
