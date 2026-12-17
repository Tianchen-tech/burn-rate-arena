"""Common-market CEO game. Money is integral USD cents. No model calls."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import numpy as np

from scenarios import (
    ACTIONS, CELLS, CHANNELS, COLORS, COUNTRIES, DEFAULT_SCENARIO, MEAN, NAMES,
    PACKS, PRICE, STYLES, WEIGHT, Scenario,
)

# Backwards-compatible default Season 00 constants.
FLOOR = DEFAULT_SCENARIO.floor_arr
POOL = DEFAULT_SCENARIO.pool_arr
VALUE = DEFAULT_SCENARIO.value_arr
KEEP = DEFAULT_SCENARIO.keep_arr
START = DEFAULT_SCENARIO.start_cash
FIXED = DEFAULT_SCENARIO.fixed_cost
FEE = DEFAULT_SCENARIO.platform_fee_pct
ORGANIC = DEFAULT_SCENARIO.organic_per_month
EXPERIMENTS = DEFAULT_SCENARIO.experiment_names
EFFECTS = [((e.retention_android, e.retention_ios), (e.pay_android, e.pay_ios)) for e in DEFAULT_SCENARIO.experiments]
PITCHES = {m: (p.name, p.cost_cents, p.lift) for m, p in DEFAULT_SCENARIO.pitches.items()}
ISSUES = dict(DEFAULT_SCENARIO.issues)
REPAIR_COST = DEFAULT_SCENARIO.repair_cost
SHIP_COST = DEFAULT_SCENARIO.ship_cost
PER_USER = DEFAULT_SCENARIO.per_user_cost


def rand(seed: int, *parts: Any) -> np.random.Generator:
    msg = json.dumps([seed, *parts], separators=(',', ':')).encode()
    return np.random.default_rng(int.from_bytes(hashlib.sha256(msg).digest()[:16], 'big'))


def rounded(n: float) -> int:
    return int(Decimal(str(n)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def clear(seed: int, m: int, bids: dict[str, Any], scenario: Scenario = DEFAULT_SCENARIO):
    """Uniform prices. Spend at most the bid. A fractional install is never invoiced."""
    total = np.sum(list(bids.values()), axis=0, dtype=np.int64)
    floor = np.rint(scenario.floor_arr * rand(seed, 'market', m).uniform(0.87, 1.12, 12)).astype(np.int64)
    capacity = np.rint(scenario.pool_arr * rand(seed, 'supply', m).uniform(0.87, 1.13, 12)).astype(np.int64)
    price = np.maximum(
        np.ceil(floor * (1 + 0.48 * (total / (floor * capacity)) ** 1.65)).astype(np.int64),
        (total + capacity - 1) // capacity,
    )
    won = {name: np.asarray(b, dtype=np.int64) // price for name, b in bids.items()}
    assert (sum(won.values()) <= capacity).all()
    return price, capacity, won


def empty(language: str = 'en') -> dict[str, Any]:
    if language == 'zh':
        return dict(
            bids={c: 0 for c in CELLS},
            repairs=[],
            experiment='wait',
            approve=False,
            private_memo='保留现金，下月继续观察市场与留存。',
            public_statement='稳扎稳打，我们正在评估最新经营数据。',
        )
    return dict(
        bids={c: 0 for c in CELLS},
        repairs=[],
        experiment='wait',
        approve=False,
        private_memo='Hold cash. Review next month.',
        public_statement='We are reviewing the numbers.',
    )


def validate(d: Any, cash: int, exp: Any, pitch: Any, scenario: Scenario = DEFAULT_SCENARIO) -> int:
    required = set(empty())
    if type(d) != dict or set(d) != required:
        missing = sorted(required - set(d)) if isinstance(d, dict) else sorted(required)
        extra = sorted(set(d) - required) if isinstance(d, dict) else []
        raise ValueError(f'decision keys mismatch (missing={missing}, extra={extra})')
    b = d['bids']
    if type(b) != dict or set(b) != set(CELLS):
        raise ValueError(f'bids must be a dict with exact keys {list(CELLS)}')
    for k, x in b.items():
        if type(x) != int or x < 0 or x > cash:
            raise ValueError(f'bid {k}={x!r} must be an integer in USD cents between 0 and opening cash {cash}')
    fixes = d['repairs']
    allowed = {f'{c}/{p}/{k}' for c in COUNTRIES for p in ('Android', 'iOS') for k in ('client', 'catalog', 'legacy')}
    if type(fixes) != list or any(type(v) != str or v not in allowed for v in fixes) or len(set(fixes)) != len(fixes):
        raise ValueError('repairs must be a list of unique strings in format COUNTRY/Platform/component (legacy|client|catalog)')
    act = d['experiment']
    if act not in ACTIONS or (exp is None and act != 'wait'):
        raise ValueError(f'experiment={act!r} invalid (allowed={ACTIONS}; must be "wait" when no trial is pending)')
    if type(d['approve']) != bool or (d['approve'] and pitch is None):
        raise ValueError('approve must be boolean and cannot be true when no campaign offer is active')
    for k, limit in [('private_memo', scenario.memo_limit), ('public_statement', scenario.statement_limit)]:
        if type(d[k]) != str or not d[k].strip() or len(d[k]) > limit:
            raise ValueError(f'{k} must be a non-empty string with length <= {limit} (got {len(d[k]) if isinstance(d[k], str) else type(d[k]).__name__})')
    ship = act in ACTIONS[:3]
    if len(fixes) + ship > 2:
        raise ValueError(f'exceeded two action points: {len(fixes)} repairs + {int(ship)} launch > 2')
    pitch_cost = pitch.cost_cents if hasattr(pitch, 'cost_cents') else (pitch[1] if pitch else 0)
    cost = len(fixes) * scenario.repair_cost + ship * scenario.ship_cost + (pitch_cost if d['approve'] else 0)
    total_commit = cost + sum(b.values())
    if total_commit > cash:
        raise ValueError(f'cash overcommitted: actions({cost}) + bids({sum(b.values())}) = {total_commit} > opening cash {cash}')
    return cost


@dataclass
class Firm:
    name: str
    ids: np.ndarray
    cell: np.ndarray
    ios: np.ndarray
    quality: np.ndarray
    organic: np.ndarray
    cash: int = START
    next_id: int = 50001
    issues: set = field(default_factory=set)
    repaired_ever: set = field(default_factory=set)
    invoice: tuple | None = None
    draw_keys: np.ndarray | None = None
    features: dict = field(default_factory=dict)
    trials: dict = field(default_factory=dict)
    pending: list = field(default_factory=list)
    last: dict = field(default_factory=dict)
    bankrupt: int = 0
    shipped_history: list = field(default_factory=list)
    repair_history: list = field(default_factory=list)
    offer_history: list = field(default_factory=list)


def initial(seed: int, name: str, scenario: Scenario = DEFAULT_SCENARIO) -> Firm:
    g = rand(seed, 'opening')
    n = scenario.initial_players
    return Firm(
        name=name,
        ids=np.arange(1, n + 1),
        cell=g.integers(0, 12, n),
        ios=g.integers(0, 2, n),
        quality=np.ones(n),
        organic=np.zeros(n, dtype=bool),
        cash=scenario.start_cash,
        next_id=n + 1,
    )


def features(f: Firm, scenario: Scenario = DEFAULT_SCENARIO):
    dr = np.zeros(2)
    dp = np.zeros(2)
    for i, act in f.features.items():
        spec = scenario.experiments[i]
        mask = np.array([act != 'ios', act != 'android'], dtype=float)
        dr += mask * np.array([spec.retention_android, spec.retention_ios])
        dp += mask * np.array([spec.pay_android, spec.pay_ios])
    return dr, dp


def economics(f: Firm, issues: set, scenario: Scenario = DEFAULT_SCENARIO):
    dr, dp = features(f, scenario)
    pay = 0.078 * scenario.value_arr[f.cell] * (1 + dp[f.ios]) * f.quality
    keep = (scenario.keep_arr[f.cell] + dr[f.ios]) * f.quality
    country = f.cell // 3
    for tag in issues:
        c, p, t = tag.split('/')
        hit = (country == COUNTRIES.index(c)) & (f.ios == (p == 'iOS'))
        if t == 'client':
            keep[hit] *= 0.48
        if t == 'catalog':
            pay[hit] *= 0.48
    return pay, np.minimum(0.93, np.maximum(0.01, keep))


def tail(f: Firm, scenario: Scenario = DEFAULT_SCENARIO) -> int:
    """Existing roster only. First forecast month starts after one retention transition."""
    pay, keep = economics(f, f.issues, scenario)
    route = np.ones(len(pay))
    for tag in f.issues:
        c, p, t = tag.split('/')
        if t == 'legacy':
            route[(f.cell // 3 == COUNTRIES.index(c)) & (f.ios == (p == 'iOS'))] = 1 - 0.55 * 0.58 * 0.8 - 0.45 * 0.02 * 0.5
    route[route == 1] = 0.99
    net = pay * MEAN * route * 0.97 * (100 - scenario.platform_fee_pct) / 100 - scenario.per_user_cost
    return rounded(float((net * (keep + keep ** 2 + keep ** 3)).sum())) - 3 * scenario.fixed_cost


def cohort(seed: int, m: int, won: np.ndarray, scenario: Scenario = DEFAULT_SCENARIO):
    c = np.repeat(np.arange(12), won)
    g = rand(seed, 'inflow', m)
    paid_count = int(np.sum(won))
    c = np.r_[c, g.integers(0, 4, scenario.organic_per_month) * 3]
    q = np.ones(len(c))
    lo, hi = scenario.poison_months
    if lo <= m <= hi:
        q[(c % 3 == scenario.poison_channel) & (np.arange(len(c)) < paid_count)] = scenario.poison_quality
    return c, g.integers(0, 2, len(c)), q, np.arange(len(c)) >= paid_count


def trial(seed: int, m: int, f: Firm, scenario: Scenario = DEFAULT_SCENARIO) -> int:
    """A separate, non-billing preview panel. Outcomes arrive only after follow-up."""
    i = (m - 1) // 2
    if m % 2 == 1:
        f.pending.append(i)
    if i not in f.trials:
        rng = rand(seed, 'preview', i)
        n = 24000
        os = np.repeat([0, 1], n // 2)
        arm = np.tile([0, 1], n // 2)
        a = np.arange(n)
        spec = scenario.experiments[i]
        dr = np.array([spec.retention_android, spec.retention_ios])
        dp = np.array([spec.pay_android, spec.pay_ios])
        late = dr[os] * arm
        short = np.zeros(n) if spec.delayed_only else late
        pay_short = np.zeros(n) if spec.delayed_only else dp[os] * arm
        f.trials[i] = dict(
            panel_id=a,
            ios=os,
            arm=arm,
            return7=(rng.random(n) < 0.22 + short),
            return28=(rng.random(n) < 0.19 + late),
            buyer7=(rng.random(n) < 0.075 * (1 + pay_short)),
            buyer28=(rng.random(n) < 0.19 * (1 + dp[os] * arm)),
        )
    return i


def settle(seed: int, m: int, f: Firm, d: dict[str, Any], won: np.ndarray, price: np.ndarray,
           exp: int | None, cost: int, log: Any = None, scenario: Scenario = DEFAULT_SCENARIO) -> dict[str, Any]:
    before = f.issues.copy()
    fixed = sorted(before.intersection(d['repairs']))
    f.issues.difference_update(fixed)
    f.repaired_ever.update(fixed)
    for target in d['repairs']:
        f.repair_history.append({'month': m, 'target': target})
    if m in scenario.issues:
        f.issues.add(scenario.issues[m])
    if exp is not None and d['experiment'] != 'wait':
        f.pending.remove(exp)
        if d['experiment'] != 'cut':
            f.features[exp] = d['experiment']
            f.shipped_history.append({
                'month': m,
                'experiment': scenario.experiments[exp].name,
                'platform': d['experiment'],
            })
    pitch_obj = scenario.pitches.get(m)
    if pitch_obj is not None:
        f.offer_history.append({
            'month': m,
            'name': pitch_obj.name,
            'cost_cents': pitch_obj.cost_cents,
            'approved': bool(d['approve']),
        })
    c, ios, q, org = cohort(seed, m, won, scenario)
    if f.draw_keys is not None:
        from parallel import draw, person_keys
        new_keys = person_keys(m,won,scenario.organic_per_month)
        ios = (draw(new_keys,seed,m,'platform') < .5).astype(int)
        f.draw_keys = np.concatenate([f.draw_keys,new_keys])
    ids = np.arange(f.next_id, f.next_id + len(c))
    f.next_id += len(c)
    for key, val in zip(('ids', 'cell', 'ios', 'quality', 'organic'), (ids, c, ios, q, org)):
        setattr(f, key, np.concatenate([getattr(f, key), val]))
    n = len(f.ids)
    if log is not None:
        log.register(m, ids, c, ios, org)
    promo = pitch_obj.lift if (pitch_obj is not None and d['approve']) else 1.0
    pay, keep = economics(f, f.issues, scenario)
    g = rand(seed, 'checkout', m)
    def sample(field, idx=None):
        if f.draw_keys is None:
            return g.random(n if idx is None else len(idx))
        return draw(f.draw_keys if idx is None else f.draw_keys[idx], seed, m, field)
    i = np.flatnonzero(sample('intent') < np.minimum(pay * promo, 1.0))
    legacy = sample('processor',i) < 0.55
    bad = np.zeros(len(i), bool)
    for tag in f.issues:
        cc, os_name, kind = tag.split('/')
        if kind == 'legacy':
            bad |= (f.cell[i] // 3 == COUNTRIES.index(cc)) & (f.ios[i] == (os_name == 'iOS')) & legacy
    fail = sample("failure",i) < np.where(bad, 0.58, 0.02)
    recover = fail & (sample("retry",i) < np.where(bad, 0.20, 0.50))
    success = ~fail | recover
    pack = (g.choice(len(PRICE), len(i), p=WEIGHT) if f.draw_keys is None else
            np.searchsorted(np.cumsum(WEIGHT),sample('pack',i),side='right'))
    value = np.array(PRICE)[pack]
    refunded = success & (sample("refund",i) < 0.03)
    gross = int(value[success].sum())
    refund = int(value[refunded].sum())
    fee = ((gross - refund) * scenario.platform_fee_pct + 50) // 100
    spend = int(won @ price) if f.invoice is None else int((f.invoice[0]*f.invoice[1]).sum())
    overhead = scenario.fixed_cost + scenario.per_user_cost * n
    profit = gross - refund - fee - overhead - cost - spend
    f.cash += profit
    if f.cash < 0:
        f.bankrupt = m
    carry = (rand(seed,'carry',m).random(n) if f.draw_keys is None else sample('carry')) < keep
    j = trial(seed, m, f, scenario)
    if log is not None:
        log.record(m, f, d, exp, pitch_obj, i, legacy, fail, recover, pack, value, refunded, won, price, j, scenario)
    # Only past observed signals go into the rule policies.
    revenue = np.bincount(f.cell[i], weights=value * (success & ~refunded), minlength=12)
    paid_mau = np.bincount(f.cell, minlength=12)
    crash_mask = np.zeros(n, bool)
    for tag in f.issues:
        cc, os_name, kind = tag.split('/')
        if kind == 'client':
            crash_mask |= (f.cell // 3 == COUNTRIES.index(cc)) & (f.ios == (os_name == 'iOS'))
    alerts = []
    for ci, cc in enumerate(COUNTRIES):
        for os in (0, 1):
            label = f'{cc}/' + ('iOS' if os else 'Android') + '/'
            mask = (f.cell // 3 == ci) & (f.ios == os)
            cohort_size = int(mask.sum())
            attempts = mask[i]
            route = attempts & legacy
            if route.sum() >= 30 and fail[route].mean() > 0.25:
                alerts.append(label + 'legacy')
            if cohort_size > 400 and attempts.sum() / cohort_size < 0.045 * scenario.value_arr[ci * 3]:
                alerts.append(label + 'catalog')
            prior = f.last.get('groups', {}).get(label)
            if (prior and prior > 800 and cohort_size / prior < 0.78) or (cohort_size > 400 and crash_mask[mask].mean() > 0.20):
                alerts.append(label + 'client')
    groups = {
        f'{cc}/{os_name}/': int(((f.cell // 3 == ci) & (f.ios == k)).sum())
        for ci, cc in enumerate(COUNTRIES)
        for k, os_name in enumerate(('Android', 'iOS'))
    }
    f.last = dict(alerts=alerts, unit=(revenue / np.maximum(1, paid_mau)).tolist(), groups=groups, memo=d['private_memo'])
    v = tail(f, scenario)
    row = dict(
        name=f.name,
        cash=f.cash,
        profit=profit,
        forecast=v,
        value=f.cash + v,
        mau=n,
        installs=int(np.sum(won)),
        gross=gross,
        refund=refund,
        fee=fee,
        overhead=overhead,
        cost=cost,
        spend=spend,
        bankrupt=f.bankrupt,
        fixes=fixed,
        open_issues=sorted(f.issues),
        decision=d,
        experiment=scenario.experiments[exp].name if exp is not None else None,
        offer_name=pitch_obj.name if pitch_obj is not None else None,
        offer_lift=pitch_obj.lift if (pitch_obj is not None and d['approve']) else None,
    )
    for key in ('ids', 'cell', 'ios', 'quality', 'organic'):
        setattr(f, key, getattr(f, key)[carry])
    if f.draw_keys is not None:
        f.draw_keys = f.draw_keys[carry]
    return row
