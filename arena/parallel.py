"""Separate universes with identical posted marginal prices and finite inventory."""
from __future__ import annotations

import numpy as np
from engine import CELLS, rand

# One studio can access 3/10 of the original market. Each of three blocks
# contains a tenth, with no crossover between firms or between cells.
MULTIPLIERS = (100, 135, 185)


def offers(seed, month, scenario):
    base = np.rint(scenario.floor_arr * rand(seed, 'market', month).uniform(.87, 1.12, 12)).astype(np.int64)
    supply = np.rint(scenario.pool_arr * rand(seed, 'supply', month).uniform(.87, 1.13, 12)).astype(np.int64)
    return (base * np.array(MULTIPLIERS)[:, None] + 99) // 100, supply // 10


def fill(bids, prices, block):
    budget = np.array(bids, dtype=np.int64)
    units = []
    for price in prices:
        n = np.minimum(budget // price, block)
        units.append(n)
        budget -= n * price
    return np.stack(units)


def person_keys(month, won, organic):
    # Stable identity within a universe, even when other segments change size.
    sizes = np.r_[won, organic]
    if max(sizes) >= 2**32:
        raise ValueError('player key space exhausted')
    return np.concatenate([np.arange(n, dtype=np.uint64) + np.uint64((month << 40) + (j << 32))
                           for j,n in enumerate(sizes)])


def draw(keys, seed, month, field):
    # Counter-based mixing. No studio name, controller order or roster size in the key.
    shift = rand(seed, 'parallel-v1', month, field).bit_generator.random_raw()
    z = keys + np.uint64(shift)
    z = (z ^ (z >> 30)) * np.uint64(0xbf58476d1ce4e5b9)
    z = (z ^ (z >> 27)) * np.uint64(0x94d049bb133111eb)
    return ((z ^ (z >> 31)) >> 11).astype(float) * (2.0 ** -53)


def run_parallel(seed, stop, watch, overrides, roster, scenario, meta, telemetry,
                 *, historical=False, paired=True):
    from engine import initial, validate, settle, STYLES, COLORS
    from season import policy, briefs, rank
    firms = {n: initial(seed,n,scenario) for n in roster}
    if paired:
        for f in firms.values():
            f.draw_keys = f.ids.astype(np.uint64)
    teams = []
    for i,(n,style) in enumerate(roster.items()):
        t = (meta or {}).get(n,{})
        teams.append(dict(name=n,style=style,color=t.get('color') or COLORS[i % len(COLORS)],
                          model_label=t.get('model_label',''),effort=t.get('effort',''),
                          provider=t.get('provider','local_bot')))
    game = dict(season_id=scenario.season_id,title=scenario.title,language=scenario.language,
                seed=seed,cells=CELLS,teams=teams,rounds=[],market_mode='parallel',
                historical=historical,paired=paired)
    dead = {}
    for m in range(1,stop+1):
        if len(dead)==len(firms):
            break
        prices, block = offers(seed,m,scenario)
        pitch = scenario.pitches.get(m)
        rows,news=[],[]
        for name,f in firms.items():
            if f.bankrupt:
                rows.append(dead[name].copy())
                continue
            idx, trial = briefs(f,m)
            d = (overrides or {}).get((m,name))
            scripted = d is None
            if scripted:
                if historical:
                    raise ValueError(f'Missing archived decision {name} M{m}')
                d = policy(name,roster[name],m,f.cash,f.last,prices[0],trial,pitch,scenario=scenario)
            cost = validate(d,f.cash,idx,pitch,scenario)
            bids = [d['bids'][cell] for cell in CELLS]
            units = fill(bids,prices,block)
            won = units.sum(axis=0)
            charges = (prices*units).sum(axis=0)
            f.invoice = (prices,units)
            row = settle(seed,m,f,d,won,prices[0],idx,cost,
                         watch if watch and watch.name==name else None,scenario=scenario)
            row.update(scripted=scripted,by_market=won.tolist(),charges=charges.tolist(),
                       tier_installs=units.sum(axis=1).tolist())
            if telemetry and (m,name) in telemetry:
                row['telemetry']=telemetry[m,name]
            if f.bankrupt:
                dead[name]=row
                news.append([name,'out','Closed below zero',f.cash])
            if row['fixes']:
                news.append([name,'fix','Repaired '+', '.join(row['fixes']),None])
            if d['approve']:
                news.append([name,'bet','Funded '+pitch.name,-pitch.cost_cents])
            if d['experiment'] in ('both','android','ios'):
                news.append([name,'ship','Shipped '+row['experiment']+' · '+d['experiment'],None])
            rows.append(row)
        rows.sort(key=rank)
        previous=None
        for pos,r in enumerate(rows,1):
            merit=(r['bankrupt'],r['value'] if not r['bankrupt'] else 0)
            if merit != previous:
                place=pos
            r['place']=place
            previous=merit
        active=[r for r in rows if not r['bankrupt'] or r['bankrupt']==m]
        best=max(active,key=lambda r:r['profit'])
        news.insert(0,[best['name'],'gain','Best monthly result',best['profit']])
        game['rounds'].append(dict(month=m,prices=prices[0].tolist(),tiers=prices.tolist(),
                                   capacity=(block*3).tolist(),rows=rows,news=news,
                                   pitch=pitch.name if pitch else None))
    return game
