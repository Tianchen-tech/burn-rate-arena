"""Resumable multi-model tournament controller for BURN RATE · CEO Arena.

Features:
  - Mixed roster: subscription CLIs (Codex / Claude Code / Antigravity / Grok Build),
    OpenAI-compatible APIs (DeepSeek direct + OpenRouter), and local rule bots.
  - Strict parity: every contestant sees ONLY its own private turn packet and obeys
    the exact same 10-query / 50-row read-only SQL gateway + decision validator.
  - Turn-level checkpoint & resume: state.json is written after EVERY studio-turn.
    If Grok Plus hits its weekly quota or a network hiccup occurs, re-running the
    same command resumes seamlessly with zero wasted tokens.
  - Live replay updates: replay.html & summary.md regenerate after every settled month.
"""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import asdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from typing import Any

from engine import validate
from gateway import SQLGateway
from packet import export_packet
from providers import (
    PROJECT_ROOT,
    QuotaPausedError,
    run_cli_turn,
    run_mock_turn,
    run_openai_api_turn,
)
from scenarios import DEFAULT_SCENARIO, Scenario, load_scenario
from season import briefs, policy, run as run_season, save as save_season


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _load_dotenv():
    """Load optional arena/.env (and repo .env) into os.environ without overriding existing vars."""
    here = Path(__file__).resolve().parent
    for env_path in (here / '.env', here.parent / '.env'):
        if not env_path.is_file():
            continue
        for raw in env_path.read_text(encoding='utf-8').splitlines():
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('export '):
                line = line[7:].strip()
            if '=' not in line:
                continue
            k, v = line.split('=', 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def _resolve(p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else (PROJECT_ROOT / q)


def load_roster(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding='utf-8'))


def roster_maps(roster_cfg: dict[str, Any]) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    style_map: dict[str, str] = {}
    meta_map: dict[str, dict[str, Any]] = {}
    for c in roster_cfg['contestants']:
        name = c['name']
        style_map[name] = c.get('bot_style', 'baseline')
        meta_map[name] = {
            'color': c.get('color'),
            'model_label': c.get('model_label', name),
            'effort': c.get('effort', c.get('reasoning_effort', '')),
            'provider': c.get('provider', 'local_bot'),
        }
    return style_map, meta_map


def preflight(roster_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    results = []
    for c in roster_cfg['contestants']:
        prov = c['provider']
        item = {
            'name': c['name'],
            'model_label': c.get('model_label', ''),
            'effort': c.get('effort', ''),
            'provider': prov,
            'ready': False,
            'detail': '',
        }
        if prov == 'local_bot':
            item['ready'] = True
            item['detail'] = f"local rule bot ({c.get('bot_style', 'baseline')})"
        elif prov == 'openai_api':
            env_name = c['api_key_env']
            present = bool(os.environ.get(env_name, '').strip())
            item['ready'] = present
            item['detail'] = (
                f"{c.get('api_vendor', 'api')} model={c['model']} ({env_name} set)"
                if present else f"MISSING env {env_name} (export {env_name}=...)"
            )
        elif prov in ('codex_cli', 'claude_cli', 'antigravity_cli', 'grok_cli'):
            binary = _resolve(c['binary'])
            baseline = _resolve(c['profile_baseline'])
            auth_map = {
                'codex_cli': baseline / 'auth.json',
                'claude_cli': baseline / 'oauth_token',
                'antigravity_cli': baseline / '.gemini' / 'antigravity-cli' / 'antigravity-oauth-token',
                'grok_cli': baseline / 'auth.json',
            }
            auth_file = auth_map[prov]
            if not binary.exists():
                item['detail'] = f'MISSING binary: {binary}'
            elif not auth_file.is_file():
                item['detail'] = f'MISSING baseline auth: {auth_file}'
            else:
                try:
                    ver = subprocess.run([str(binary), '--version'], capture_output=True, text=True, timeout=8).stdout.strip().splitlines()[0]
                except Exception as exc:
                    ver = f'version check failed: {exc}'
                item['ready'] = True
                item['detail'] = f'{ver} | model={c["model"]} | effort={c["reasoning_effort"]}'
        else:
            item['detail'] = f'Unknown provider {prov!r}'
        results.append(item)
    return results


def _load_state(out_dir: Path, scenario: Scenario, roster_cfg: dict[str, Any], mock: bool) -> dict[str, Any]:
    state_path = out_dir / 'state.json'
    binding = hashlib.sha256(json.dumps([asdict(scenario), roster_cfg], sort_keys=True,
                                        ensure_ascii=False).encode()).hexdigest()
    if state_path.is_file():
        previous = json.loads(state_path.read_text(encoding='utf-8'))
        if (previous.get('season_id'), previous.get('seed'), previous.get('roster_id'), previous.get('mock'),
                previous.get('market_mode','shared')) != (
                scenario.season_id, scenario.seed, roster_cfg['roster_id'], mock, scenario.market_mode):
            raise ValueError('Season, mode, seed, roster or mock flag differs from existing checkpoint')
        if previous.get('input_hash',binding) != binding:
            raise ValueError('Scenario or roster changed since start')
        return previous
    return {
        'market_mode': scenario.market_mode,
        'input_hash': binding,
        'created_at': _now(),
        'updated_at': _now(),
        'season_id': scenario.season_id,
        'seed': scenario.seed,
        'roster_id': roster_cfg['roster_id'],
        'mock': mock,
        'completed_months': 0,
        'paused_at': None,
        'decisions': {},      # str(month) -> {name: decision}
        'telemetry': {},      # str(month) -> {name: telemetry}
    }


def _save_state(out_dir: Path, state: dict[str, Any]):
    state['updated_at'] = _now()
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / 'state.json.tmp'
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(out_dir / 'state.json')


def _overrides_from_state(state: dict[str, Any]) -> dict[tuple[int, str], dict[str, Any]]:
    out = {}
    for m_str, teams in state.get('decisions', {}).items():
        m = int(m_str)
        for name, dec in teams.items():
            out[m, name] = dec
    return out


def _telemetry_from_state(state: dict[str, Any]) -> dict[tuple[int, str], dict[str, Any]]:
    out = {}
    for m_str, teams in state.get('telemetry', {}).items():
        m = int(m_str)
        for name, tel in teams.items():
            # Keep replay telemetry compact (store SQL strings & summary, not giant raw API dumps)
            compact_q = [
                {
                    'i': q.get('query_index'),
                    'sql': (q.get('sql') or '')[:500],
                    'ok': q.get('ok'),
                    'rows': q.get('row_count', 0),
                    'err': (q.get('error') or '')[:160] if not q.get('ok') else '',
                }
                for q in tel.get('queries', [])
            ]
            out[m, name] = {
                'provider': tel.get('provider', ''),
                'model': tel.get('model', ''),
                'effort': tel.get('effort', ''),
                'elapsed_s': tel.get('elapsed_s', 0),
                'queries_used': tel.get('queries_used', 0),
                'fallback_used': tel.get('fallback_used', False),
                'cost_usd': (tel.get('usage') or {}).get('cost_usd', 0.0),
                'input_tokens': (tel.get('usage') or {}).get('input_tokens', 0),
                'output_tokens': (tel.get('usage') or {}).get('output_tokens', 0),
                'queries': compact_q,
            }
    return out


def _write_summary(out_dir: Path, game: dict[str, Any], state: dict[str, Any]):
    rounds = game.get('rounds', [])
    if not rounds:
        return
    last = rounds[-1]
    m = last['month']
    totals: dict[str, dict[str, Any]] = {}
    for m_str, teams in state.get('telemetry', {}).items():
        for name, tel in teams.items():
            acc = totals.setdefault(name, {'queries': 0, 'elapsed_s': 0.0, 'cost_usd': 0.0, 'fallbacks': 0, 'turns': 0})
            acc['turns'] += 1
            acc['queries'] += int(tel.get('queries_used') or 0)
            acc['elapsed_s'] += float(tel.get('elapsed_s') or 0.0)
            acc['cost_usd'] += float((tel.get('usage') or {}).get('cost_usd') or 0.0)
            acc['fallbacks'] += int(bool(tel.get('fallback_used')))

    meta = {t['name']: t for t in game['teams']}
    lines = [
        f"# {game.get('title', 'BURN RATE')} · Summary (through M{m:02d}/12)",
        '',
        f"- Season: `{game.get('season_id')}` | Seed: `{game.get('seed')}` | Mode: `{'MOCK REHEARSAL' if state.get('mock') else 'LIVE TOURNAMENT'}`",
        f"- Total API USD logged: `${sum(v['cost_usd'] for v in totals.values()):.4f}`",
        '',
        '| Rank | Studio | Model / Effort | Status | Valuation | Cash | Queries | Time (s) | API Cost | Fallbacks |',
        '|---:|---|---|---|---|---|---:|---:|---:|---:|',
    ]
    for rank_idx, row in enumerate(last['rows'], 1):
        n = row['name']
        tm = meta.get(n, {})
        st = totals.get(n, {'queries': 0, 'elapsed_s': 0.0, 'cost_usd': 0.0, 'fallbacks': 0})
        status = f"BANKRUPT M{row['bankrupt']:02d}" if row['bankrupt'] else 'ALIVE'
        val_str = f"${row['value']/100:,.0f}"
        cash_str = f"${row['cash']/100:,.0f}"
        model_desc = f"{tm.get('model_label', n)} ({tm.get('effort', '-')})"
        lines.append(
            f"| {row.get('place',rank_idx)} | **{n}** | {model_desc} | {status} | {val_str} | {cash_str} | "
            f"{st['queries']} | {st['elapsed_s']:.1f} | ${st['cost_usd']:.4f} | {st['fallbacks']} |"
        )
    (out_dir / 'summary.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def run_tournament(
    scenario: Scenario,
    roster_cfg: dict[str, Any],
    out_dir: Path,
    *,
    mock: bool = False,
    max_month: int = 12,
    workers: int = 5,
    verbose: bool = True,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    style_map, meta_map = roster_maps(roster_cfg)
    defaults = roster_cfg.get('defaults', {})
    max_queries = int(defaults.get('max_queries', 10))
    max_rows = int(defaults.get('max_rows', 50))
    timeout_s = int(defaults.get('turn_timeout_s', 720))
    max_val_retries = int(defaults.get('max_validation_retries', 2))

    state = _load_state(out_dir, scenario, roster_cfg, mock)
    state['paused_at'] = None
    _save_state(out_dir, state)
    state_lock = threading.Lock()
    print_lock = threading.Lock()

    def log_line(msg: str):
        if verbose:
            with print_lock:
                print(msg, flush=True)

    contestants = roster_cfg['contestants']
    game: dict[str, Any] | None = None

    for month in range(1, max_month + 1):
        overrides = _overrides_from_state(state)
        # Determine which studios are alive entering this month
        if month == 1:
            alive_names = [c['name'] for c in contestants]
            prior_game = None
        else:
            prior_game = run_season(
                scenario.seed,
                stop=month - 1,
                overrides=overrides,
                roster=style_map,
                scenario=scenario,
                team_meta=meta_map,
                turn_telemetry=_telemetry_from_state(state),
            )
            last_rows = {r['name']: r for r in prior_game['rounds'][-1]['rows']}
            alive_names = [c['name'] for c in contestants if not last_rows[c['name']]['bankrupt']]

        if not alive_names:
            log_line(f'[M{month:02d}] All studios bankrupt. Ending season early.')
            break

        m_key = str(month)
        state['decisions'].setdefault(m_key, {})
        state['telemetry'].setdefault(m_key, {})

        log_line(f'\n=== Month M{month:02d}/12 · Alive: {len(alive_names)}/{len(contestants)} (workers={workers}) ===')

        # Prepare isolated packets sequentially (fast, ~0.08s each) for every uncached alive studio
        pending_jobs: list[tuple[dict[str, Any], Path, Path, dict[str, Any]]] = []
        for c in contestants:
            name = c['name']
            if name not in alive_names:
                continue
            if name in state['decisions'][m_key]:
                log_line(f'  [CACHED] M{month:02d} {name}')
                continue
            turn_dir = out_dir / 'turns' / f'M{month:02d}' / name
            packet_dir = turn_dir / 'packet'
            if packet_dir.exists():
                shutil.rmtree(packet_dir)
            ctx = export_packet(
                name,
                month,
                packet_dir,
                seed=scenario.seed,
                overrides=overrides,
                scenario=scenario,
                roster=style_map,
            )
            pending_jobs.append((c, turn_dir, packet_dir, ctx))

        paused_info: dict[str, Any] | None = None
        fatal_exc: Exception | None = None

        def run_one(job: tuple[dict[str, Any], Path, Path, dict[str, Any]]):
            c, turn_dir, packet_dir, ctx = job
            name = c['name']
            cash = ctx['opening_cash_cents']
            exp_present = ctx['trial'] is not None
            pitch_obj = scenario.pitches.get(month)
            prov = c['provider']
            label = 'MOCK' if (mock and prov != 'local_bot') else prov
            log_line(f'  [RUN]    M{month:02d} {name:<10} ({label} · cash=${cash/100:,.0f})')

            if prov == 'local_bot':
                prior_state = {}
                prior_prices = scenario.floor_arr.copy()
                trial_gaps = [[0, 0, 0, 0], [0, 0, 0, 0]] if exp_present else None
                dec = policy(name, c.get('bot_style', 'baseline'), month, cash, prior_state, prior_prices, trial_gaps, pitch_obj, scenario=scenario)
                validate(dec, cash, 0 if exp_present else None, pitch_obj, scenario=scenario)
                tel = {
                    'provider': 'local_bot',
                    'model': c.get('model_label', 'Baseline'),
                    'effort': 'fixed',
                    'elapsed_s': 0.0,
                    'queries_used': 0,
                    'queries': [],
                    'fallback_used': False,
                    'usage': {'cost_usd': 0.0},
                }
            elif mock:
                gw = SQLGateway(packet_dir / 'game.duckdb', max_queries=max_queries, max_rows=max_rows, log_path=turn_dir / 'queries.jsonl')
                try:
                    dec, tel = run_mock_turn(c, month, ctx, gw, scenario, turn_dir)
                finally:
                    gw.close()
            elif prov == 'openai_api':
                task_md = (packet_dir / 'task.md').read_text(encoding='utf-8')
                gw = SQLGateway(packet_dir / 'game.duckdb', max_queries=max_queries, max_rows=max_rows, log_path=turn_dir / 'queries.jsonl')
                try:
                    dec, tel = run_openai_api_turn(
                        c, task_md, gw, cash, exp_present, pitch_obj, scenario, turn_dir,
                        timeout_s=timeout_s, max_validation_retries=max_val_retries,
                    )
                finally:
                    gw.close()
            elif prov in ('codex_cli', 'claude_cli', 'antigravity_cli', 'grok_cli'):
                dec, tel = run_cli_turn(
                    c, packet_dir, cash, exp_present, pitch_obj, scenario, turn_dir,
                    max_queries=max_queries, max_rows=max_rows, timeout_s=timeout_s,
                )
            else:
                raise ValueError(f'Unknown provider {prov!r}')

            (turn_dir / 'decision.json').write_text(json.dumps(dec, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            (turn_dir / 'telemetry.json').write_text(json.dumps(tel, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            with state_lock:
                state['decisions'][m_key][name] = dec
                state['telemetry'][m_key][name] = tel
                _save_state(out_dir, state)

            spend_ads = sum(dec['bids'].values()) / 100
            flag = ' [FALLBACK]' if tel.get('fallback_used') else ''
            log_line(
                f'  [DONE]   M{month:02d} {name:<10} -> ads=${spend_ads:,.0f} repairs={dec["repairs"]} '
                f'exp={dec["experiment"]} approve={dec["approve"]} | q={tel["queries_used"]}/{max_queries} {tel["elapsed_s"]}s{flag}'
            )

        if workers <= 1 or len(pending_jobs) <= 1:
            for job in pending_jobs:
                try:
                    run_one(job)
                except QuotaPausedError as qp:
                    paused_info = {'month': month, 'team': job[0]['name'], 'reason': str(qp), 'time': _now()}
                    break
        else:
            with ThreadPoolExecutor(max_workers=min(workers, len(pending_jobs))) as pool:
                fut_map = {pool.submit(run_one, job): job for job in pending_jobs}
                for fut in as_completed(fut_map):
                    job = fut_map[fut]
                    try:
                        fut.result()
                    except QuotaPausedError as qp:
                        if paused_info is None:
                            paused_info = {'month': month, 'team': job[0]['name'], 'reason': str(qp), 'time': _now()}
                        log_line(f'  [PAUSED] M{month:02d} {job[0]["name"]} hit quota/auth pause: {qp}')
                    except Exception as exc:
                        if fatal_exc is None:
                            fatal_exc = exc
                        log_line(f'  [ERROR]  M{month:02d} {job[0]["name"]}: {exc}')

        if paused_info is not None:
            with state_lock:
                state['paused_at'] = paused_info
                _save_state(out_dir, state)
            log_line(f'\n[PAUSED] Checkpoint saved to {out_dir / "state.json"}. Re-run the exact same command later to resume.')
            return {'status': 'paused', 'paused_at': paused_info, 'out': str(out_dir)}
        if fatal_exc is not None:
            raise fatal_exc

        # All surviving studios submitted for month `month`: settle & refresh live replay!
        overrides = _overrides_from_state(state)
        game = run_season(
            scenario.seed,
            stop=month,
            overrides=overrides,
            roster=style_map,
            scenario=scenario,
            team_meta=meta_map,
            turn_telemetry=_telemetry_from_state(state),
        )
        state['completed_months'] = month
        _save_state(out_dir, state)
        game['mock'] = mock
        save_season(game, out_dir)
        _write_summary(out_dir, game, state)

        top = game['rounds'][-1]['rows'][0]
        outs = [r['name'] for r in game['rounds'][-1]['rows'] if r['bankrupt'] == month]
        extra = f' | BANKRUPT: {", ".join(outs)}' if outs else ''
        log_line(f'  [SETTLED M{month:02d}] Leader: {top["name"]} (${top["value"]/100:,.0f}){extra}')

    return {'status': 'completed', 'completed_months': state['completed_months'], 'out': str(out_dir), 'game': game}


def _merit(row: dict[str, Any]) -> tuple[int, int]:
    """Higher is better. Survivors compare by value; bankrupt studios by how late they fell."""
    return (0, row['bankrupt']) if row['bankrupt'] else (1, row['value'])


def series_table(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank studios by their median run. The rule is fixed before any live play."""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for g in runs:
        for r in g['rounds'][-1]['rows']:
            by_name.setdefault(r['name'], []).append(r)
    table = []
    for name, rows in by_name.items():
        ordered = sorted(rows, key=_merit)
        table.append({
            'name': name,
            'median': _merit(ordered[(len(ordered) - 1) // 2]),
            'results': [{'value': r['value'], 'cash': r['cash'], 'bankrupt': r['bankrupt'], 'place': r.get('place')} for r in rows],
            'bankruptcies': sum(bool(r['bankrupt']) for r in rows),
        })
    table.sort(key=lambda t: t['name'])
    table.sort(key=lambda t: t['median'], reverse=True)
    for i, t in enumerate(table, 1):
        t['place'] = table[i - 2]['place'] if i > 1 and table[i - 2]['median'] == t['median'] else i
    return table


def _write_series(out_dir: Path, scenario: Scenario, games: list[dict[str, Any]], states: list[dict[str, Any]], planned: int):
    table = series_table(games)
    fallbacks: dict[str, int] = {}
    for st in states:
        for teams in st['telemetry'].values():
            for name, tel in teams.items():
                fallbacks[name] = fallbacks.get(name, 0) + int(bool(tel.get('fallback_used')))
    for t in table:
        t['fallbacks'] = fallbacks.get(t['name'], 0)
    mock = any(st.get('mock') for st in states)
    show = lambda merit: f"${merit[1]/100:,.0f}" if merit[0] else f'BANKRUPT M{merit[1]:02d}'
    one = lambda r: show(_merit(r))
    status = 'FINAL' if len(games) == planned else f'INTERIM, {len(games)} of {planned} runs'
    lines = [
        f'# {scenario.title} · series result ({status})', '',
        f"- Season: `{scenario.season_id}` | Seed: `{scenario.seed}` | Mode: `{'MOCK REHEARSAL' if mock else 'LIVE TOURNAMENT'}`",
        '- Every run uses the same hidden scenario and starts fresh. No run sees another.',
        '- Final place = median run. Survivors rank by value, above all bankruptcies; later bankruptcies rank above earlier ones.', '',
        '| Place | Studio | Median | ' + ' | '.join(f'Run {i}' for i in range(1, len(games) + 1)) + ' | Bankruptcies | Fallback turns |',
        '|---:|---|---:|' + '---:|' * len(games) + '---:|---:|',
    ]
    for t in table:
        lines.append(f"| {t['place']} | **{t['name']}** | {show(t['median'])} | " + ' | '.join(one(r) for r in t['results'])
                     + f" | {t['bankruptcies']} | {t['fallbacks']} |")
    (out_dir / 'series.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (out_dir / 'series.json').write_text(json.dumps({
        'season_id': scenario.season_id, 'seed': scenario.seed, 'mock': mock, 'planned_runs': planned,
        'completed_runs': len(games), 'table': table}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def run_series(scenario: Scenario, roster_cfg: dict[str, Any], out_dir: Path, repeats: int, **kw) -> dict[str, Any]:
    """Run the same season several times, one checkpointed directory per run (r1, r2, ...)."""
    if repeats < 1:
        raise ValueError('repeats must be at least 1')
    if (out_dir / 'state.json').exists():
        raise ValueError(f'{out_dir} already holds a single run. Use a new directory for a series.')
    out_dir.mkdir(parents=True, exist_ok=True)
    plan_path = out_dir / 'plan.json'
    plan = {'repeats': repeats, 'season_id': scenario.season_id, 'ranking': 'median run', 'mock': bool(kw.get('mock'))}
    if plan_path.is_file():
        if json.loads(plan_path.read_text(encoding='utf-8')) != plan:
            raise ValueError('The number of runs, season or mode differs from the plan fixed when this series started')
    else:
        plan_path.write_text(json.dumps(plan, indent=2) + '\n', encoding='utf-8')
    games, states = [], []
    for i in range(1, repeats + 1):
        if kw.get('verbose', True):
            print(f'\n##### Run {i} of {repeats} #####', flush=True)
        res = run_tournament(scenario, roster_cfg, out_dir / f'r{i}', **kw)
        if res['status'] != 'completed':
            return {**res, 'run': i}
        games.append(json.loads((out_dir / f'r{i}' / 'season.json').read_text(encoding='utf-8')))
        states.append(json.loads((out_dir / f'r{i}' / 'state.json').read_text(encoding='utf-8')))
        _write_series(out_dir, scenario, games, states, repeats)
    return {'status': 'completed', 'out': str(out_dir), 'table': series_table(games)}


def main() -> int:
    _load_dotenv()
    ap = argparse.ArgumentParser(description='BURN RATE · Multi-Model CEO Arena Controller')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_pre = sub.add_parser('preflight', help='Verify CLI binaries, auth profiles, and API keys')
    p_pre.add_argument('--roster', type=Path, required=True)

    p_run = sub.add_parser('run', help='Run or resume a 12-month tournament')
    p_run.add_argument('--season', type=Path, required=True)
    p_run.add_argument('--roster', type=Path, required=True)
    p_run.add_argument('--out', type=Path, required=True)
    p_run.add_argument('--mock', action='store_true', help='Offline rehearsal using real SQLGateway ($0 cost)')
    p_run.add_argument('--max-month', type=int, default=12)
    p_run.add_argument('--workers', type=int, default=5, help='Parallel studios per month (sealed within each month)')

    p_run.add_argument('--repeats', type=int, default=1, help='Play the same season N times from scratch; final place = median run')

    p_st = sub.add_parser('status', help='Show checkpoint progress and current standings')
    p_st.add_argument('--out', type=Path, required=True)

    args = ap.parse_args()
    if args.cmd == 'preflight':
        cfg = load_roster(args.roster)
        res = preflight(cfg)
        ready_n = sum(r['ready'] for r in res)
        print(f"Preflight for {cfg['roster_id']}: {ready_n}/{len(res)} seats ready\n")
        for r in res:
            mark = 'OK  ' if r['ready'] else 'MISS'
            print(f"  [{mark}] {r['name']:<10} {r['model_label']:<26} ({r['effort']:<6}) -> {r['detail']}")
        return 0 if ready_n == len(res) else 1

    if args.cmd == 'status':
        if (args.out / 'plan.json').is_file():
            for d in sorted(args.out.glob('r[0-9]*')):
                st = json.loads((d / 'state.json').read_text(encoding='utf-8'))
                print(d.name, f"months settled {st['completed_months']}/12", f"paused: {st['paused_at']}" if st['paused_at'] else '')
            if (args.out / 'series.md').is_file():
                print('\n' + (args.out / 'series.md').read_text(encoding='utf-8'))
            return 0
        st_path = args.out / 'state.json'
        if not st_path.is_file():
            print(f'No state.json found at {st_path}')
            return 1
        st = json.loads(st_path.read_text(encoding='utf-8'))
        turns = sum(len(v) for v in st.get('decisions', {}).values())
        print(json.dumps({
            'season_id': st.get('season_id'),
            'roster_id': st.get('roster_id'),
            'mock': st.get('mock'),
            'completed_months': st.get('completed_months'),
            'completed_studio_turns': turns,
            'paused_at': st.get('paused_at'),
            'updated_at': st.get('updated_at'),
        }, ensure_ascii=False, indent=2))
        if (args.out / 'summary.md').is_file():
            print('\n' + (args.out / 'summary.md').read_text(encoding='utf-8'))
        return 0

    if args.cmd == 'run':
        sc = load_scenario(args.season)
        rcfg = load_roster(args.roster)
        if args.repeats > 1:
            if args.max_month != 12:
                ap.error('a series always plays full seasons; drop --max-month')
            res = run_series(sc, rcfg, args.out, args.repeats, mock=args.mock, workers=args.workers)
            if res['status'] == 'paused':
                return 2
            print(f"\nSeries done: {args.out / 'series.md'}")
            return 0
        res = run_tournament(sc, rcfg, args.out, mock=args.mock, max_month=args.max_month, workers=args.workers)
        if res['status'] == 'paused':
            return 2
        print(f"\nDone! Replay ready at: {args.out / 'replay.html'}")
        return 0

    return 0


if __name__ == '__main__':
    sys.exit(main())
