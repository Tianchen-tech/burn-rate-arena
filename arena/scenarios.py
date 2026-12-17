"""Scenario loading and schema helpers for BURN RATE · CEO Arena."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

import numpy as np

COUNTRIES = ('US', 'JP', 'DE', 'BR')
CHANNELS = ('A', 'B', 'C')
CELLS = tuple(f'{c}-{h}' for c in COUNTRIES for h in CHANNELS)
PACKS = ('Starter', 'Boost', 'Pass', 'Vault', 'Empire')
PRICE = (999, 2999, 7999, 19999, 49999)
WEIGHT = (0.32, 0.32, 0.20, 0.13, 0.03)
MEAN = sum(p * w for p, w in zip(PRICE, WEIGHT))

ACTIONS = ('both', 'android', 'ios', 'wait', 'cut')
NAMES = ('Orbit', 'Blaze', 'Moss', 'Kite', 'Nova', 'Echo', 'Cobalt', 'Rook', 'Flux', 'Auto')
STYLES = ('analyst', 'blitz', 'reserve', 'contrarian', 'launch', 'copycat', 'search', 'repair', 'promo', 'baseline')
COLORS = ('#baf546', '#ff7658', '#51e4bf', '#56c4ff', '#d7a0ff', '#f9c560', '#8b9aff', '#ff8cb3', '#b7c6d6', '#9b9eae')


@dataclass(frozen=True)
class Pitch:
    month: int
    name: str
    cost_cents: int
    lift: float
    campaign_type: str
    blurb: str


@dataclass(frozen=True)
class ExperimentSpec:
    name: str
    retention_android: float
    retention_ios: float
    pay_android: float
    pay_ios: float
    delayed_only: bool = False


@dataclass(frozen=True)
class PastCampaign:
    campaign_id: int
    month: int
    campaign_type: str
    title: str
    cost_cents: int
    baseline_gross_cents: int
    observed_gross_cents: int
    notes: str


@dataclass(frozen=True)
class Scenario:
    season_id: str
    title: str
    seed: int
    language: str
    start_cash: int
    initial_players: int
    fixed_cost: int
    per_user_cost: int
    platform_fee_pct: int
    organic_per_month: int
    repair_cost: int
    ship_cost: int
    floor: tuple[int, ...]
    pool: tuple[int, ...]
    value: tuple[float, ...]
    keep: tuple[float, ...]
    experiments: tuple[ExperimentSpec, ...]
    pitches: dict[int, Pitch]
    issues: dict[int, str]
    poison_channel: int
    poison_months: tuple[int, int]
    poison_quality: float
    reset_confound_channel: int
    gm_month: int
    gm_amount_cents: int
    gm_pack: str
    past_campaigns: tuple[PastCampaign, ...]
    memo_limit: int = 800
    statement_limit: int = 180
    market_mode: str = "shared"

    @property
    def floor_arr(self) -> np.ndarray:
        return np.array(self.floor, dtype=np.int64)

    @property
    def pool_arr(self) -> np.ndarray:
        return np.array(self.pool, dtype=np.int64)

    @property
    def value_arr(self) -> np.ndarray:
        return np.array(self.value, dtype=np.float64)

    @property
    def keep_arr(self) -> np.ndarray:
        return np.array(self.keep, dtype=np.float64)

    @property
    def experiment_names(self) -> tuple[str, ...]:
        return tuple(e.name for e in self.experiments)

    def pitch_tuple(self, month: int) -> tuple[str, int, float] | None:
        p = self.pitches.get(month)
        return (p.name, p.cost_cents, p.lift) if p else None


def _default_value() -> tuple[float, ...]:
    base = np.array([1.30, 1.10, 1.56, 1.19, 1.05, 1.32, 0.92, 0.98, 1.12, 0.63, 0.72, 0.76])
    return tuple(float(x) for x in (base * np.tile([1.3552, 1.7908, 0.75], 4)))


DEFAULT_SCENARIO = Scenario(
    season_id='S00',
    title='Burn Rate · Season 00 Exhibition',
    seed=20261215,
    language='en',
    start_cash=100_000_000,
    initial_players=50_000,
    fixed_cost=9_300_000,
    per_user_cost=32,
    platform_fee_pct=22,
    organic_per_month=2400,
    repair_cost=1_000_000,
    ship_cost=2_000_000,
    floor=(1160, 1420, 650, 1060, 1390, 620, 860, 1160, 520, 620, 820, 360),
    pool=(9600, 6900, 11100, 8800, 6000, 9500, 7600, 5400, 9100, 8100, 5200, 11600),
    value=_default_value(),
    keep=(0.66, 0.77, 0.41) * 4,
    experiments=(
        ExperimentSpec('Welcome pack', 0.012, 0.012, 0.030, 0.030, False),
        ExperimentSpec('Daily reminder', 0.060, -0.060, 0.0, 0.0, False),
        ExperimentSpec('Fast checkout', 0.0, 0.0, 0.0, 0.0, False),
        ExperimentSpec('Pass preview', 0.025, 0.025, 0.115, 0.115, True),
        ExperimentSpec('Daily streak', -0.035, -0.035, 0.025, 0.025, False),
        ExperimentSpec('Early access', 0.008, 0.008, 0.070, 0.070, False),
    ),
    pitches={
        2: Pitch(2, 'Creator week', 4_000_000, 1.28, 'creator_event',
                 'LiveOps pitch: partner with mid-tier creators ($40k). Check past_campaigns for creator_event lift vs cost.'),
        5: Pitch(5, 'Flash sale', 7_000_000, 1.03, 'flash_discount',
                 'LiveOps pitch: run a 72-hour storewide discount ($70k). Check past_campaigns for flash_discount lift vs cost.'),
        7: Pitch(7, 'Midnight rush', 15_000_000, 1.00, 'midnight_push',
                 'LiveOps pitch: players with reset_hour=TRUE logins spend much more; fund a $150k 00:00 UTC rush event. Verify whether reset_hour is causal within channel.'),
        9: Pitch(9, 'Guild reunion', 5_000_000, 1.38, 'guild_event',
                 'LiveOps pitch: run a guild comeback tournament ($50k). Check past_campaigns for guild_event lift vs cost.'),
        11: Pitch(11, 'VIP festival', 8_000_000, 1.04, 'vip_gala',
                  'LiveOps pitch: M02 showed a $90k Empire whale spike; fund an $80k VIP festival. Verify genuine Empire demand in payments joined with players.role and past_campaigns.'),
    },
    issues={
        3: 'JP/Android/legacy',
        6: 'BR/iOS/catalog',
        9: 'US/Android/client',
        10: 'DE/iOS/catalog',
    },
    poison_channel=0,
    poison_months=(7, 9),
    poison_quality=0.45,
    reset_confound_channel=1,
    gm_month=2,
    gm_amount_cents=9_000_000,
    gm_pack='Empire',
    past_campaigns=(
        PastCampaign(1, -6, 'creator_event', 'Pre-season creator spotlight', 3_800_000, 29_500_000, 37_465_000, 'Matched pre-season benchmark (+27% gross lift)'),
        PastCampaign(2, -5, 'flash_discount', 'Pre-season weekend flash sale', 6_500_000, 30_200_000, 31_106_000, 'Heavy cannibalization (+3% gross lift)'),
        PastCampaign(3, -4, 'guild_event', 'Pre-season guild clash', 4_800_000, 31_000_000, 42_470_000, 'Strong co-op bundle conversion (+37% gross lift)'),
        PastCampaign(4, -3, 'vip_gala', 'Pre-season VIP lounge', 7_500_000, 30_800_000, 32_032_000, 'Small genuine whale base (+4% gross lift)'),
        PastCampaign(5, -2, 'creator_event', 'Pre-season streamer challenge', 4_200_000, 31_400_000, 40_192_000, 'Consistent organic-like lift (+28% gross lift)'),
        PastCampaign(6, -1, 'flash_discount', 'Pre-season clearance sale', 7_200_000, 30_500_000, 31_415_000, 'Discounts pulled forward regular buyers (+3% gross lift)'),
    ),
    memo_limit=800,
    statement_limit=180,
)


def load_scenario(path: str | Path) -> Scenario:
    raw: dict[str, Any] = json.loads(Path(path).read_text(encoding='utf-8'))
    if raw.get("market_mode", "shared") not in ("shared", "parallel"):
        raise ValueError("Unknown market mode")
    exps = tuple(ExperimentSpec(**e) for e in raw['experiments'])
    pitches = {int(k): Pitch(month=int(k), **v) for k, v in raw['pitches'].items()}
    issues = {int(k): v for k, v in raw['issues'].items()}
    past = tuple(PastCampaign(**c) for c in raw.get('past_campaigns', []))
    return Scenario(
        season_id=raw['season_id'],
        market_mode=raw.get('market_mode', 'shared'),
        title=raw['title'],
        seed=int(raw['seed']),
        language=raw.get('language', 'zh'),
        start_cash=int(raw['start_cash']),
        initial_players=int(raw['initial_players']),
        fixed_cost=int(raw['fixed_cost']),
        per_user_cost=int(raw['per_user_cost']),
        platform_fee_pct=int(raw['platform_fee_pct']),
        organic_per_month=int(raw['organic_per_month']),
        repair_cost=int(raw['repair_cost']),
        ship_cost=int(raw['ship_cost']),
        floor=tuple(int(x) for x in raw['floor']),
        pool=tuple(int(x) for x in raw['pool']),
        value=tuple(float(x) for x in raw['value']),
        keep=tuple(float(x) for x in raw['keep']),
        experiments=exps,
        pitches=pitches,
        issues=issues,
        poison_channel=int(raw['poison_channel']),
        poison_months=(int(raw['poison_months'][0]), int(raw['poison_months'][1])),
        poison_quality=float(raw['poison_quality']),
        reset_confound_channel=int(raw['reset_confound_channel']),
        gm_month=int(raw['gm_month']),
        gm_amount_cents=int(raw['gm_amount_cents']),
        gm_pack=str(raw['gm_pack']),
        past_campaigns=past,
        memo_limit=int(raw.get('memo_limit', 800)),
        statement_limit=int(raw.get('statement_limit', 180)),
    )


def scenario_public_summary(sc: Scenario) -> dict[str, Any]:
    """Non-secret constants that contestants are explicitly told in brief.md."""
    return {
        'season_id': sc.season_id,
        'start_cash_cents': sc.start_cash,
        'initial_players': sc.initial_players,
        'fixed_monthly_cost_cents': sc.fixed_cost,
        'per_active_user_cost_cents': sc.per_user_cost,
        'platform_fee_pct': sc.platform_fee_pct,
        'repair_cost_cents': sc.repair_cost,
        'ship_cost_cents': sc.ship_cost,
        'memo_limit': sc.memo_limit,
        'statement_limit': sc.statement_limit,
    }
