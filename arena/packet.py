"""Rebuild one private decision packet. Only the requested team's history is exported."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from engine import (
    CELLS, CHANNELS, COUNTRIES, NAMES, PACKS, empty, initial, rand,
)
from scenarios import DEFAULT_SCENARIO, Scenario, load_scenario, scenario_public_summary
from season import run


def words(values, idx):
    return np.asarray(values, dtype='U')[idx]


class Snapshot:
    def __init__(self, name: str, path: Path, seed: int, through: int, scenario: Scenario = DEFAULT_SCENARIO):
        self.name = name
        self.through = through
        self.seed = seed
        self.scenario = scenario
        self.con = duckdb.connect(str(path))
        self.con.execute('BEGIN TRANSACTION')
        self.con.execute('''
            CREATE TABLE players(
                player_id BIGINT, joined_month INT, country VARCHAR,
                platform VARCHAR, channel VARCHAR, role VARCHAR
            );
            CREATE TABLE logins(
                player_id BIGINT, month INT, client_version VARCHAR,
                reset_hour BOOLEAN, crashed BOOLEAN
            );
            CREATE TABLE payments(
                checkout_id BIGINT, attempt_no INT, player_id BIGINT, month INT,
                processor VARCHAR, pack VARCHAR, attempt_cents BIGINT, status VARCHAR
            );
            CREATE TABLE refunds(checkout_id BIGINT, month INT, amount_cents BIGINT);
            CREATE TABLE ua_spend(
                month INT, market VARCHAR, cpi_cents INT, installs INT, cost_cents BIGINT
            );
            CREATE TABLE ab_assignments(
                experiment VARCHAR, panel_id INT, platform VARCHAR, variant VARCHAR,
                return7 BOOLEAN, buyer7 BOOLEAN, return28 BOOLEAN, buyer28 BOOLEAN
            );
            CREATE TABLE ledger(
                month INT, opening_cash BIGINT, gross BIGINT, refund BIGINT, fee BIGINT,
                overhead BIGINT, actions BIGINT, ads BIGINT, closing_cash BIGINT
            );
            CREATE TABLE past_campaigns(
                campaign_id INT, month INT, campaign_type VARCHAR, title VARCHAR,
                cost_cents BIGINT, baseline_gross_cents BIGINT, observed_gross_cents BIGINT,
                notes VARCHAR
            );
            CREATE TABLE company_actions(
                month INT, action_type VARCHAR, target VARCHAR, detail VARCHAR, cost_cents BIGINT
            );
        ''')
        f = initial(seed, name, scenario)
        self.register(0, f.ids, f.cell, f.ios, np.ones(len(f.ids), bool))
        self.con.execute("INSERT INTO players VALUES(0,0,'US','Android','internal','gm')")
        for c in scenario.past_campaigns:
            self.con.execute(
                'INSERT INTO past_campaigns VALUES(?,?,?,?,?,?,?,?)',
                [c.campaign_id, c.month, c.campaign_type, c.title,
                 c.cost_cents, c.baseline_gross_cents, c.observed_gross_cents, c.notes],
            )
        self.pending: list[int] = []
        self.registered: set[int] = set()
        self.shipped_history: list[dict[str, Any]] = []
        self.repair_history: list[dict[str, Any]] = []
        self.offer_history: list[dict[str, Any]] = []

    def add(self, table: str, *arr):
        if not len(arr[0]):
            return
        self.con.register('staged', {f'x{i}': np.asarray(a) for i, a in enumerate(arr)})
        self.con.execute('INSERT INTO ' + table + ' SELECT * FROM staged')
        self.con.unregister('staged')

    def register(self, m: int, ids, c, ios, org):
        self.add(
            'players',
            ids,
            np.full(len(ids), m),
            words(COUNTRIES, c // 3),
            words(['Android', 'iOS'], ios),
            np.where(org, 'organic' if m else 'existing', words(CHANNELS, c % 3)),
            np.full(len(ids), 'player', dtype='U6'),
        )

    def record(self, m: int, f, d: dict[str, Any], exp: int | None, pitch_obj,
               i, legacy, fail, recover, pack, value, refunded, won, price, j: int, scenario: Scenario):
        n = len(f.ids)
        ver = np.full(n, '2.0', dtype='U5')
        crash_prob = np.full(n, 0.015, dtype=float)
        # Client version progression: buggy release bumps to 2.1 when triggered, 2.1.1 once repaired.
        for issue_m, tag in scenario.issues.items():
            cc, os_name, kind = tag.split('/')
            if kind == 'client' and m >= issue_m:
                hit = (f.cell // 3 == COUNTRIES.index(cc)) & (f.ios == (os_name == 'iOS'))
                if tag in f.issues:
                    ver[hit] = '2.1'
                    crash_prob[hit] = 0.45
                elif tag in f.repaired_ever:
                    ver[hit] = '2.1.1'
        def signal(field):
            if f.draw_keys is None:
                return rand(f.next_id, field, m).random(n)
            from parallel import draw
            return draw(f.draw_keys, self.seed, m, field)
        crashed = signal('crash') < crash_prob
        # A propensity marker confounded with channel, never an input to purchase or retention probability.
        reset = signal('reset') < np.where(f.cell % 3 == scenario.reset_confound_channel, 0.43, 0.065)
        self.add('logins', f.ids, np.full(n, m), ver, reset, crashed)

        ck = m * 1_000_000 + np.arange(1, len(i) + 1)
        proc = words(['main', 'legacy'], legacy.astype(int))
        mo = np.full(len(i), m)
        pid = f.ids[i]
        sku = words(PACKS, pack)
        self.add('payments', ck, np.ones(len(i), int), pid, mo, proc, sku, value, words(['succeeded', 'failed'], fail.astype(int)))
        r = np.flatnonzero(fail)
        self.add('payments', ck[r], np.full(len(r), 2), pid[r], mo[r], proc[r], sku[r], value[r], words(['failed', 'succeeded'], recover[r].astype(int)))
        if m == scenario.gm_month:
            self.con.execute(
                "INSERT INTO payments VALUES(?,1,0,?,'main',?,?,'succeeded')",
                [m * 1_000_000, m, scenario.gm_pack, scenario.gm_amount_cents],
            )
        self.add('refunds', ck[refunded], mo[refunded], value[refunded])
        prices, units = f.invoice if f.invoice is not None else ([price], [won])
        for px, installs in zip(prices, units):
            self.add('ua_spend', np.full(12, m), np.array(CELLS, dtype='U'), px, installs, px * installs)

        # Record studio's own submitted historical actions so AI never suffers amnesia.
        for target in d['repairs']:
            self.con.execute('INSERT INTO company_actions VALUES(?,?,?,?,?)', [m, 'repair', target, 'submitted', scenario.repair_cost])
        if exp is not None and d['experiment'] != 'wait':
            exp_name = scenario.experiments[exp].name
            act_cost = scenario.ship_cost if d['experiment'] in ('both', 'android', 'ios') else 0
            self.con.execute('INSERT INTO company_actions VALUES(?,?,?,?,?)', [m, 'experiment', exp_name, d['experiment'], act_cost])
        if pitch_obj is not None and d['approve']:
            self.con.execute('INSERT INTO company_actions VALUES(?,?,?,?,?)', [m, 'campaign', pitch_obj.name, pitch_obj.campaign_type, pitch_obj.cost_cents])

        if j not in self.registered:
            self.registered.add(j)
            t = f.trials[j]
            a = t['panel_id']
            nt = len(a)
            nulls = np.zeros(nt, dtype=bool)
            exp_name = scenario.experiments[j].name
            self.add(
                'ab_assignments',
                np.full(nt, exp_name, dtype=f'U{max(1, len(exp_name))}'),
                a,
                words(['Android', 'iOS'], t['ios']),
                words(['A', 'B'], t['arm']),
                t['return7'],
                t['buyer7'],
                t['return28'] if m < self.through else nulls,
                t['buyer28'] if m < self.through else nulls,
            )
            if m == self.through:
                self.con.execute('UPDATE ab_assignments SET buyer28=NULL,return28=NULL WHERE experiment=?', [exp_name])
        self.pending = list(f.pending)
        self.shipped_history = list(f.shipped_history)
        self.repair_history = list(f.repair_history)
        self.offer_history = list(f.offer_history)


def export_packet(name: str, month: int, out: Path, seed: int | None = None,
                  overrides: dict | None = None, scenario: Scenario = DEFAULT_SCENARIO,
                  roster: dict[str, str] | None = None) -> dict[str, Any]:
    active_roster = roster or dict(zip(NAMES, ['baseline'] * len(NAMES)))
    if name not in active_roster or not 1 <= month <= 12:
        raise ValueError(f'invalid seat {name!r} or month {month}')
    use_seed = scenario.seed if seed is None else seed
    out.mkdir(exist_ok=False, parents=True)
    isolated = scenario.market_mode == 'parallel'
    if isolated:
        roster = {name: active_roster[name]}
        overrides = {k:v for k,v in (overrides or {}).items() if k[1] == name}
    snap = Snapshot(name, out / 'game.duckdb', use_seed, month - 1, scenario=scenario)
    try:
        g = run(use_seed, stop=month - 1, watch=snap, overrides=overrides, roster=roster, scenario=scenario)
        cash = scenario.start_cash
        memo = ''
        board = []
        cpi = {}
        for rnd in g['rounds']:
            row = next(r for r in rnd['rows'] if r['name'] == name)
            if row['bankrupt']:
                raise ValueError('No packet after bankruptcy')
            snap.con.execute(
                'INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?,?)',
                [rnd['month'], cash, row['gross'], row['refund'],
                 row['fee'], row['overhead'], row['cost'], row['spend'], row['cash']],
            )
            cash = row['cash']
            memo = row['decision']['private_memo']
            board = [
                dict(
                    company=r['name'],
                    gross_cents=r['gross'],
                    mau=r['mau'],
                    health='out' if r['bankrupt'] else 'red' if r['cash'] < 25_000_000 else 'amber' if r['cash'] < 60_000_000 else 'green',
                    statement=r['decision']['public_statement'],
                )
                for r in sorted(rnd['rows'], key=lambda r: -r['gross'])
                if not r['bankrupt'] or r['bankrupt'] == rnd['month']
            ]
            cpi = dict(zip(CELLS, rnd['prices']))
    finally:
        try:
            snap.con.execute('COMMIT')
        except Exception:
            pass
        snap.con.close()

    pitch_obj = scenario.pitches.get(month)
    offer = None
    if pitch_obj is not None:
        offer = {
            'name': pitch_obj.name,
            'cost_cents': pitch_obj.cost_cents,
            'campaign_type': pitch_obj.campaign_type,
            'pitch': pitch_obj.blurb,
        }
    context = dict(
        season=scenario.season_id,
        month=month,
        company=name,
        opening_cash_cents=cash,
        action_points=2,
        trial=scenario.experiments[max(snap.pending)].name if snap.pending else None,
        pending_trials=[scenario.experiments[i].name for i in sorted(snap.pending, reverse=True)],
        shipped_features=snap.shipped_history,
        submitted_repairs=snap.repair_history,
        past_offers=snap.offer_history,
        previous_private_memo=memo,
        offer=offer,
        prior_industry_by_gross=board,
        prior_cpi_cents=cpi,
        rules_summary=scenario_public_summary(scenario),
    )
    prompt = (Path(__file__).parent / 'brief.md').read_text(encoding='utf-8')
    lang_note = ''
    if scenario.language == 'zh':
        lang_note = (
            '\n## 语言与发言要求（中文直播赛）\n\n'
            '- 请务必使用**中文**撰写 `public_statement`（≤180字）与 `private_memo`（≤800字）。\n'
            '- `public_statement` 将登上全服行业月报，供所有竞争对手阅读：请像真实手游大厂 CEO 一样总结表现、对外吹牛、释放烟雾弹或辛辣点评对手（禁止泄露你自己的真实机密复盘）。\n'
            '- `private_memo` 仅传给你自己下个月使用（赛后向观众公开）：请如实记录你的数据分析发现、风险预警与下月计划。\n'
        )
    if isolated:
        from parallel import offers
        px, block = offers(use_seed,month,scenario)
        context.pop('prior_industry_by_gross')
        context['company']='Studio'
        context['current_quotes']={c:{'cpi_cents':px[:,j].tolist(),'units_per_tier':int(block[j])}
                                   for j,c in enumerate(CELLS)}
        prompt=(Path(__file__).parent / 'parallel_brief.md').read_text()
        lang_note=''
    (out / 'task.md').write_text(
        prompt
        + lang_note
        + '\n## Decision template\n\n```json\n'
        + json.dumps(empty(scenario.language), ensure_ascii=False, indent=2)
        + '\n```\n\n## Prior close and current offers\n\n```json\n'
        + json.dumps(context, ensure_ascii=False, indent=2)
        + '\n```\n',
        encoding='utf-8',
    )
    return context


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('team')
    p.add_argument('month', type=int)
    p.add_argument('out', type=Path)
    p.add_argument('--seed', type=int)
    p.add_argument('--season', type=Path)
    p.add_argument('--decisions', type=Path)
    a = p.parse_args()
    sc = load_scenario(a.season) if a.season else DEFAULT_SCENARIO
    overrides = (
        {(int(m), n): v for m, teams in json.loads(a.decisions.read_text()).items() for n, v in teams.items()}
        if a.decisions else {}
    )
    export_packet(a.team, a.month, a.out, a.seed, overrides, scenario=sc)
