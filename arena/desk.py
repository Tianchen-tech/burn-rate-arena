"""Offline interactive CEO seat. The caller owns this local terminal."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile

import duckdb

from engine import NAMES, empty, validate
from packet import export_packet
from scenarios import DEFAULT_SCENARIO, load_scenario
from season import run, save


def query(con, sql: str):
    statements = con.extract_statements(sql)
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise ValueError('Supply one SELECT or WITH query.')
    result = con.execute(sql)
    return [d[0] for d in result.description], result.fetchmany(51)


def main():
    p = argparse.ArgumentParser(description='Play one seat against nine rule bots.')
    p.add_argument('--seat', default='Orbit', choices=NAMES)
    p.add_argument('--seed', type=int)
    p.add_argument('--season', type=Path)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    sc = load_scenario(args.season) if args.season else DEFAULT_SCENARIO
    use_seed = sc.seed if args.seed is None else args.seed
    args.out.mkdir(parents=True, exist_ok=False)
    overrides = {}
    for month in range(1, 13):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / 'turn'
            ctx = export_packet(args.seat, month, pack, use_seed, overrides, scenario=sc)
            print((pack / 'task.md').read_text(encoding='utf-8'))
            print('Up to ten single-line queries. A blank line ends analysis. Edit your order in', args.out / 'decision.json')
            print('Tables: players logins payments refunds ua_spend ab_assignments ledger past_campaigns company_actions')
            order = args.out / 'decision.json'
            order.write_text(json.dumps(empty(sc.language), ensure_ascii=False, indent=2), encoding='utf-8')
            with duckdb.connect(
                str(pack / 'game.duckdb'),
                read_only=True,
                config={'enable_external_access': 'false', 'threads': '2', 'memory_limit': '512MB'},
            ) as con:
                for n in range(10):
                    sql = input(f'SQL {n+1}/10 > ').strip()
                    if not sql:
                        break
                    try:
                        names, rows = query(con, sql)
                        print(names)
                        for row in rows[:50]:
                            print(row)
                        if len(rows) > 50:
                            print('First 50 rows shown.')
                    except Exception as err:
                        print(str(err)[:600])
            while True:
                input('Save decision.json, then press Enter to submit > ')
                try:
                    d = json.loads(order.read_text(encoding='utf-8'))
                    validate(d, ctx['opening_cash_cents'], ctx['trial'], sc.pitches.get(month), scenario=sc)
                    break
                except (ValueError, TypeError) as err:
                    print(err)
            overrides[month, args.seat] = d
            grouped: dict[str, dict] = {}
            for (m_, name_), v_ in overrides.items():
                grouped.setdefault(str(m_), {})[name_] = v_
            (args.out / 'orders.json').write_text(json.dumps(grouped, ensure_ascii=False, indent=2), encoding='utf-8')
            current = run(use_seed, stop=month, overrides=overrides, scenario=sc)['rounds'][-1]
            own = next(r for r in current['rows'] if r['name'] == args.seat)
            print(f"Closing cash ${own['cash']/100:,.2f}, operating result ${own['profit']/100:,.2f}")
            if own['bankrupt']:
                print('BANKRUPT. Remaining studios will finish the season.')
                break
    save(run(use_seed, overrides=overrides, scenario=sc), args.out)
    print('Replay:', args.out / 'replay.html')


if __name__ == '__main__':
    main()
