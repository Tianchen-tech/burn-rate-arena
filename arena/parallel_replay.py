"""Offline order replay. Does not load credentials or invoke providers."""
from pathlib import Path
from hashlib import sha256
from dataclasses import replace
import json
from scenarios import load_scenario
from season import run,save
from parallel import run_parallel

ROOT=Path(__file__).resolve().parent

def replay(out):
    source=ROOT/'runs/s01_live/season.json'
    original=json.loads(source.read_text())
    sc=load_scenario(ROOT/'seasons/s01_private.json')
    if len(original['rounds'])!=12 or sc.seed!=original['seed']:
        raise ValueError('Expected complete S01')
    teams={t['name']:t for t in original['teams']}
    roster={n:t['style'] for n,t in teams.items()}
    orders={(r['month'],p['name']):p['decision'] for r in original['rounds'] for p in r['rows']}
    reproduced=run(scenario=sc,overrides=orders,roster=roster)
    for live,rebuild in zip(original['rounds'],reproduced['rounds'],strict=True):
        for a,b in zip(live['rows'],rebuild['rows'],strict=True):
            for k in ('name','gross','cash','profit','spend','mau','forecast','value','installs','bankrupt'):
                if a[k]!=b[k]:
                    raise ValueError(f"Shared replay mismatch M{live['month']} {a['name']} {k}")
    parallel=replace(sc,market_mode='parallel',season_id='S01 × P',title='S01 · 原订单平行重放')
    game=run_parallel(sc.seed,12,None,orders,roster,parallel,teams,None,historical=True,paired=False)
    # Keep archived random-number mechanics in the headline comparison. Recompute with
    # stable per-player draws as a separate robustness check for the future tournament.
    sensitivity=run_parallel(sc.seed,12,None,orders,roster,parallel,teams,None,historical=True,paired=True)
    for live,alt in zip(original['rounds'],game['rounds'],strict=True):
        index={r['name']:(i,r) for i,r in enumerate(live['rows'],1)}
        for r in alt['rows']:
            i,old=index[r['name']]
            r.update(shared_value=old['value'],shared_rank=i)
    last=game['rounds'][-1]['rows']
    robust={r['name']:r for r in sensitivity['rounds'][-1]['rows']}
    # One additional comparison retains the shared-market clearing rule exactly
    # and removes only the rival orders. Still an open-loop historical replay.
    solo={}
    for n in teams:
        z=run(scenario=sc,overrides=orders,roster={n:roster[n]})
        solo[n]=z['rounds'][-1]['rows'][0]['value']
    text=['# S01 orders in separate markets','',
          'No agents were called. These are simulations of the same saved actions, including the recorded MiniMax fallback in M01. Each studio gets the same independent price schedule. Orders are held fixed even when the resulting business history changes. Press and memo text belongs to the shared match.','',
          'All 120 original closes reproduced. Values include the same 90-day forecast in both modes. Paired draws use the future per-player randomization scheme. Solo S01 keeps the original clearing engine and full market capacity, removing only rival orders. All figures are USD.','',
          '| Studio | S01 rank | Separate rank | S01 value | Separate cash | 90-day profit | Separate value | Change | Paired draw value | Solo S01 |',
          '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for i,r in enumerate(last,1):
        text.append(f"| {r['name']} | {r['shared_rank']} | {i} | {r['shared_value']/100:,.2f} | {r['cash']/100:,.2f} | {r['forecast']/100:,.2f} | {r['value']/100:,.2f} | {(r['value']-r['shared_value'])/100:+,.2f} | {robust[r['name']]['value']/100:,.2f} | {solo[r['name']]/100:,.2f} |")
    text.extend(['','The comparison combines removing peer demand with changing inventory and pricing. It cannot isolate a pure competitive effect or predict fresh model decisions. The paired sensitivity also changes the random draws.','',
                 'Source SHA-256 '+sha256(source.read_bytes()).hexdigest()])
    save(game,out)
    (out/'summary.md').write_text('\n'.join(text)+'\n')

if __name__=='__main__':
    replay(ROOT/'runs/s01_parallel_replay')
