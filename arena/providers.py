"""Model turn providers for BURN RATE · CEO Arena:
- openai_api: DeepSeek direct API & OpenRouter (pure stdlib urllib, zero extra deps)
- codex_cli / claude_cli / antigravity_cli / grok_cli: sandboxed local subscription CLIs via Unix SQL gateway
- local_bot: deterministic rule-bot control seat (e.g., Auto baseline)
- mock: offline end-to-end rehearsal driver exercising the real SQLGateway
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any

from engine import CELLS, empty, validate
from gateway import SQLGateway, UnixSQLGatewayServer, write_cli_helper_scripts
from scenarios import Scenario

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPLAY_ENV = PROJECT_ROOT / '.tools' / 'replay-env'
SYSTEM_READS = [
    '/usr/lib', '/usr/share', '/usr/bin', '/bin', '/System', '/Library/Preferences', '/Library/Keychains',
    '/private/etc', '/private/var/db/timezone', '/private/var/db/mds', '/dev', '/usr/sbin', '/sbin',
]


class QuotaPausedError(RuntimeError):
    """Raised when a model hits a subscription/API quota or credit wall so the controller can pause & resume."""


def _resolve(p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else (PROJECT_ROOT / q)


def _extract_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    text = text.strip()
    # Try fenced ```json block first
    m = re.search(r'```(?:json)?\s*(\{.*\})\s*```', text, re.S)
    candidates = [m.group(1)] if m else []
    candidates.append(text)
    # Fallback outermost braces
    first, last = text.find('{'), text.rfind('}')
    if first != -1 and last > first:
        candidates.append(text[first:last + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def _is_quota_message(text: str) -> bool:
    low = (text or '').lower()
    patterns = (
        'rate limit', 'rate_limit', 'usage limit', 'weekly limit', '5-hour', 'five_hour',
        'quota exceeded', 'insufficient balance', 'insufficient_quota', 'insufficient credits',
        'out of credits', 'credit balance', 'too many requests', 'hit your limit',
        'not signed in', 'run `grok login`', 'authentication required', 'unauthorized',
        'token expired', 'login required',
    )
    return any(p in low for p in patterns)


# ---------------------------------------------------------------------------
# 1. OpenAI-compatible API provider (DeepSeek + OpenRouter)
# ---------------------------------------------------------------------------

API_TOOLS = [
    {
        'type': 'function',
        'function': {
            'name': 'run_sql',
            'description': 'Execute one read-only DuckDB SELECT or WITH query against your studio database (max 10 queries per turn, max 50 rows returned).',
            'parameters': {
                'type': 'object',
                'properties': {
                    'sql': {'type': 'string', 'description': 'Single read-only SELECT or WITH SQL statement.'}
                },
                'required': ['sql'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'submit_decision',
            'description': 'Validate and submit your final monthly decision JSON. You MUST call this once you finish analyzing.',
            'parameters': {
                'type': 'object',
                'properties': {
                    'decision': {
                        'type': 'object',
                        'description': 'Complete monthly decision object.',
                        'properties': {
                            'bids': {
                                'type': 'object',
                                'description': 'Integer USD cents budget cap for each of the 12 markets.',
                                'properties': {c: {'type': 'integer', 'minimum': 0} for c in CELLS},
                                'required': list(CELLS),
                            },
                            'repairs': {
                                'type': 'array',
                                'items': {'type': 'string'},
                                'description': '0 to 2 unique repair targets formatted COUNTRY/Platform/component.',
                            },
                            'experiment': {
                                'type': 'string',
                                'enum': ['both', 'android', 'ios', 'wait', 'cut'],
                            },
                            'approve': {'type': 'boolean'},
                            'private_memo': {'type': 'string'},
                            'public_statement': {'type': 'string'},
                        },
                        'required': ['bids', 'repairs', 'experiment', 'approve', 'private_memo', 'public_statement'],
                    }
                },
                'required': ['decision'],
            },
        },
    },
]


def _coerce_tool_decision(cand: Any) -> Any:
    """Normalize stringified integers/booleans occasionally emitted by OpenRouter tool-call wrappers."""
    if not isinstance(cand, dict):
        return cand
    out = dict(cand)
    if isinstance(out.get('bids'), dict):
        nb = {}
        for k, v in out['bids'].items():
            if isinstance(v, str) and re.fullmatch(r'\s*\d+\s*', v):
                nb[k] = int(v.strip())
            else:
                nb[k] = v
        out['bids'] = nb
    if isinstance(out.get('approve'), str):
        low = out['approve'].strip().lower()
        if low == 'true':
            out['approve'] = True
        elif low == 'false':
            out['approve'] = False
    return out


def _http_post_json(url: str, headers: dict[str, str], payload: dict[str, Any], timeout_s: int = 240) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    last_err: Exception | None = None
    for attempt in range(4):
        req = urllib.request.Request(url, data=body, headers=headers, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            err_body = ''
            try:
                err_body = e.read().decode('utf-8', errors='replace')[:1000]
            except Exception:
                pass
            if e.code == 402 or (e.code == 429 and _is_quota_message(err_body)):
                raise QuotaPausedError(f'HTTP {e.code} quota/credits: {err_body}') from e
            if e.code in (408, 429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(3.0 * (2 ** attempt))
                last_err = RuntimeError(f'HTTP {e.code}: {err_body}')
                continue
            raise RuntimeError(f'HTTP {e.code} from {url}: {err_body}') from e
        except (urllib.error.URLError, http.client.HTTPException, json.JSONDecodeError, TimeoutError, OSError) as e:
            last_err = e
            if attempt < 3:
                time.sleep(3.0 * (2 ** attempt))
                continue
            raise RuntimeError(f'Network/stream error calling {url}: {e}') from e
    raise RuntimeError(f'Failed calling {url}: {last_err}')


def run_openai_api_turn(
    contestant: dict[str, Any],
    task_md: str,
    gateway: SQLGateway,
    cash: int,
    exp_present: bool,
    pitch_obj: Any,
    scenario: Scenario,
    out_dir: Path,
    timeout_s: int = 420,
    max_validation_retries: int = 2,
) -> tuple[dict[str, Any], dict[str, Any]]:
    api_key = os.environ.get(contestant['api_key_env'], '').strip()
    if not api_key:
        raise QuotaPausedError(f"Missing environment variable {contestant['api_key_env']}")

    vendor = contestant.get('api_vendor', 'openrouter')
    url = contestant['base_url'].rstrip('/') + '/chat/completions'
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
    }
    if vendor == 'openrouter':
        headers['HTTP-Referer'] = 'https://github.com/analyst-bench/burn-rate'
        headers['X-Title'] = 'BURN RATE CEO Arena'

    sys_msg = (
        'You are the CEO of a competing mobile game studio in BURN RATE · CEO Arena. '
        'Use the run_sql tool to inspect your studio database (up to 10 queries, 50 rows/query), '
        'then call submit_decision with a strictly valid JSON decision object. '
        'All currency values MUST be integer US cents. Never invent data—verify everything with SQL.'
    )
    messages: list[dict[str, Any]] = [
        {'role': 'system', 'content': sys_msg},
        {'role': 'user', 'content': task_md},
    ]

    t0 = time.monotonic()
    usage_tot = {'input_tokens': 0, 'cached_input_tokens': 0, 'output_tokens': 0, 'reasoning_tokens': 0, 'cost_usd': 0.0}
    api_calls = 0
    val_errors = 0
    submitted: dict[str, Any] | None = None
    transcript: list[dict[str, Any]] = []
    max_rounds = gateway.max_queries + max_validation_retries + 6

    for step in range(max_rounds):
        if time.monotonic() - t0 > timeout_s:
            raise TimeoutError(f'Turn exceeded wall-clock timeout ({timeout_s}s)')

        payload: dict[str, Any] = {
            'model': contestant['model'],
            'messages': messages,
            'tools': API_TOOLS,
            'tool_choice': 'auto',
            'max_tokens': int(contestant.get('max_tokens', 16384)),
        }
        effort = contestant.get('reasoning_effort')
        if vendor == 'deepseek':
            if effort:
                payload['reasoning_effort'] = effort
            if contestant.get('thinking_enabled', True):
                payload['thinking'] = {'type': 'enabled'}
        elif vendor == 'openrouter':
            if effort and effort not in ('none', 'off'):
                payload['reasoning'] = {'effort': effort}
        else:
            if effort:
                payload['reasoning_effort'] = effort

        resp = _http_post_json(url, headers, payload, timeout_s=min(240, max(60, int(timeout_s - (time.monotonic() - t0)))))
        api_calls += 1
        u = resp.get('usage') or {}
        usage_tot['input_tokens'] += int(u.get('prompt_tokens') or u.get('input_tokens') or 0)
        usage_tot['output_tokens'] += int(u.get('completion_tokens') or u.get('output_tokens') or 0)
        pdet = u.get('prompt_tokens_details') or {}
        cdet = u.get('completion_tokens_details') or {}
        usage_tot['cached_input_tokens'] += int(pdet.get('cached_tokens') or u.get('prompt_cache_hit_tokens') or 0)
        usage_tot['reasoning_tokens'] += int(cdet.get('reasoning_tokens') or 0)
        if isinstance(u.get('cost'), (int, float)):
            usage_tot['cost_usd'] += float(u['cost'])

        choice = (resp.get('choices') or [{}])[0]
        msg = choice.get('message') or {}
        # Preserve reasoning_content for DeepSeek thinking-mode tool loops!
        assistant_entry: dict[str, Any] = {'role': 'assistant', 'content': msg.get('content')}
        if 'reasoning_content' in msg and msg['reasoning_content'] is not None:
            assistant_entry['reasoning_content'] = msg['reasoning_content']
        if 'reasoning' in msg and msg['reasoning'] is not None and vendor == 'openrouter':
            assistant_entry['reasoning'] = msg['reasoning']
        if msg.get('tool_calls'):
            assistant_entry['tool_calls'] = msg['tool_calls']
        messages.append(assistant_entry)
        transcript.append({'step': step, 'usage': u, 'finish_reason': choice.get('finish_reason'), 'has_tool_calls': bool(msg.get('tool_calls'))})

        tool_calls = msg.get('tool_calls') or []
        if tool_calls:
            for tc in tool_calls:
                fn = (tc.get('function') or {}).get('name')
                raw_args = (tc.get('function') or {}).get('arguments') or '{}'
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except Exception as exc:
                    args = {'_parse_error': str(exc)}
                if fn == 'run_sql':
                    if '_parse_error' in args:
                        res = {'ok': False, 'error': f"Invalid tool JSON: {args['_parse_error']}"}
                    else:
                        res = gateway.execute(args.get('sql', ''))
                    messages.append({
                        'role': 'tool',
                        'tool_call_id': tc['id'],
                        'content': json.dumps(res, ensure_ascii=False),
                    })
                elif fn == 'submit_decision':
                    cand = args.get('decision') if isinstance(args, dict) and 'decision' in args else args
                    cand = _coerce_tool_decision(cand)
                    try:
                        validate(cand, cash, 0 if exp_present else None, pitch_obj, scenario=scenario)
                        submitted = cand
                        messages.append({
                            'role': 'tool',
                            'tool_call_id': tc['id'],
                            'content': json.dumps({'ok': True, 'status': 'ACCEPTED'}),
                        })
                    except Exception as exc:
                        val_errors += 1
                        messages.append({
                            'role': 'tool',
                            'tool_call_id': tc['id'],
                            'content': json.dumps({
                                'ok': False,
                                'error': f'Validation failed ({val_errors}/{max_validation_retries + 1}): {exc}. Please fix and call submit_decision again.',
                            }, ensure_ascii=False),
                        })
                else:
                    messages.append({
                        'role': 'tool',
                        'tool_call_id': tc['id'],
                        'content': json.dumps({'ok': False, 'error': f'Unknown tool {fn!r}'}),
                    })
            if submitted is not None:
                break
            if val_errors > max_validation_retries:
                break
        else:
            # Model returned plain text; check if it contains a valid decision JSON
            cand = _extract_json_object(msg.get('content') or '')
            if cand is not None:
                if 'decision' in cand and isinstance(cand['decision'], dict) and 'bids' in cand['decision']:
                    cand = cand['decision']
                cand = _coerce_tool_decision(cand)
                try:
                    validate(cand, cash, 0 if exp_present else None, pitch_obj, scenario=scenario)
                    submitted = cand
                    break
                except Exception as exc:
                    val_errors += 1
                    if val_errors > max_validation_retries:
                        break
                    messages.append({
                        'role': 'user',
                        'content': f'Your decision failed validation: {exc}. Please fix the error and call submit_decision.',
                    })
            else:
                val_errors += 1
                if val_errors > max_validation_retries:
                    break
                messages.append({
                    'role': 'user',
                    'content': 'You have not submitted a decision yet. Call submit_decision with the complete valid JSON object now.',
                })

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'api_transcript.json').write_text(
        json.dumps({'transcript': transcript, 'messages': messages}, ensure_ascii=False, indent=2),
        encoding='utf-8',
    )
    elapsed_s = round(time.monotonic() - t0, 2)
    fallback = submitted is None
    if submitted is None:
        submitted = empty(scenario.language)
    telemetry = {
        'provider': f'openai_api:{vendor}',
        'model': contestant['model'],
        'effort': contestant.get('reasoning_effort', ''),
        'elapsed_s': elapsed_s,
        'api_calls': api_calls,
        'queries_used': gateway.used,
        'queries': gateway.history,
        'validation_errors': val_errors,
        'fallback_used': fallback,
        'usage': {**usage_tot, 'cost_usd': round(usage_tot['cost_usd'], 5)},
    }
    return submitted, telemetry


# ---------------------------------------------------------------------------
# 2. Sandboxed Subscription CLI Provider (Codex, Claude, Antigravity, Grok)
# ---------------------------------------------------------------------------

def _descendants(root_pid: int) -> set[int]:
    out = subprocess.run(['/bin/ps', '-axo', 'pid=,ppid='], capture_output=True, text=True).stdout
    children: dict[int, list[int]] = {}
    for line in out.splitlines():
        try:
            pid, ppid = map(int, line.split())
        except ValueError:
            continue
        children.setdefault(ppid, []).append(pid)
    found, stack = set(), [root_pid]
    while stack:
        p = stack.pop()
        for c in children.get(p, []):
            if c not in found:
                found.add(c)
                stack.append(c)
    return found


def _kill_tree(root_pid: int):
    pids = _descendants(root_pid) | {root_pid}
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        time.sleep(0.2)


def _sandbox_profile(run_root: Path, proxy_port: int, extra_reads: list[Path],
                     sock_path: Path | None, extra_rules: str = '') -> str:
    py = (REPLAY_ENV / 'bin' / 'python').resolve() if (REPLAY_ENV / 'bin' / 'python').exists() else Path(sys.executable).resolve()
    base = py.parent.parent
    reads = [
        *SYSTEM_READS,
        str(base),
        *(str(p) for p in extra_reads),
        str(run_root / 'work'),
        str(run_root / 'home'),
        str(run_root / 'tmp'),
    ]
    if REPLAY_ENV.exists():
        reads.append(str(REPLAY_ENV))
    allow_reads = ' '.join(f'(subpath "{r}")' for r in sorted(set(reads)))
    writes = ' '.join(f'(subpath "{run_root / d}")' for d in ('work', 'home', 'tmp'))
    sock_rules = ''
    if sock_path is not None:
        p1 = str(sock_path)
        p2 = str(sock_path.resolve()) if sock_path.exists() else p1.replace('/tmp/', '/private/tmp/', 1)
        sock_rules = f'(allow file-read-data file-write* (literal "{p1}") (literal "{p2}"))\n'
    return f"""(version 1)
(allow default)
(deny network*)
(allow network-outbound (remote ip "localhost:{proxy_port}"))
(allow network* (local unix-socket))
(deny file-read-data)
(allow file-read-data (literal "/") (literal "/private") (literal "/private/var") (literal "/tmp") (literal "/private/tmp") {allow_reads})
(deny file-write*)
(allow file-write* {writes} (literal "/dev/null") (literal "/dev/tty") (regex #"^/dev/ttys[0-9]+$"))
{sock_rules}{extra_rules}"""


def _prepare_cli_home(contestant: dict[str, Any], home: Path, work: Path) -> tuple[list[Path], dict[str, str], str, list[str]]:
    provider = contestant['provider']
    binary = _resolve(contestant['binary'])
    install_root = _resolve(contestant['install_root'])
    baseline = _resolve(contestant['profile_baseline'])
    if not binary.exists():
        raise RuntimeError(f'CLI binary not found: {binary}')

    prompt = (
        'Read task.md carefully. You are the CEO in BURN RATE · CEO Arena. '
        'Query your studio database ONLY via `python3 query_db.py "<SELECT SQL>"` (max 10 queries, 50 rows/query). '
        'Keep your analysis crisp and write your final decision to `decision.json` in this directory within 4-5 minutes, '
        'then verify it with `python3 validate_decision.py decision.json` before finishing. '
        'Work independently and finish well before the turn time limit.'
    )

    if provider == 'codex_cli':
        auth = baseline / 'auth.json'
        if not auth.is_file():
            raise RuntimeError(f'Codex baseline auth missing: {auth}')
        codex_home = home / '.codex'
        codex_home.mkdir()
        shutil.copyfile(auth, codex_home / 'auth.json')
        (codex_home / 'auth.json').chmod(0o600)
        argv = [
            str(binary), 'exec', '--json', '--skip-git-repo-check', '--ignore-user-config', '--ignore-rules',
            '-m', contestant['model'], '-c', f'model_reasoning_effort="{contestant["reasoning_effort"]}"',
            '-c', 'web_search="disabled"', '--dangerously-bypass-approvals-and-sandbox', '-C', str(work), prompt,
        ]
        return [install_root], {'CODEX_HOME': str(codex_home)}, '', argv

    if provider == 'claude_cli':
        token_file = baseline / 'oauth_token'
        if not token_file.is_file():
            raise RuntimeError(f'Claude baseline oauth_token missing: {token_file}')
        token = token_file.read_text(encoding='utf-8').strip()
        cfg_dir = home / '.claude'
        cfg_dir.mkdir()
        env = {
            'CLAUDE_CONFIG_DIR': str(cfg_dir),
            'CLAUDE_CODE_OAUTH_TOKEN': token,
            'CLAUDE_CODE_TMPDIR': str(home.parent / 'tmp'),
            'DISABLE_TELEMETRY': '1',
            'DISABLE_ERROR_REPORTING': '1',
            'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
            'DISABLE_AUTOUPDATER': '1',
        }
        argv = [
            str(binary), '-p', prompt, '--output-format', 'stream-json', '--verbose',
            '--model', contestant['model'], '--effort', contestant['reasoning_effort'],
            '--permission-mode', 'acceptEdits',
            '--allowedTools', 'Read,Write,Edit,Bash,Glob,Grep',
            '--disallowedTools', 'WebSearch,WebFetch,CronCreate,CronDelete,CronList,RemoteTrigger,ScheduleWakeup,SendMessage',
            '--setting-sources', '', '--strict-mcp-config', '--no-session-persistence',
        ]
        return [install_root], env, '', argv

    if provider == 'antigravity_cli':
        g_src = baseline / '.gemini'
        state_files = (
            'antigravity-cli/antigravity-oauth-token',
            'antigravity-cli/cache/onboarding.json',
            'antigravity-cli/cache/default_project_id.txt',
            'config/projects/default-cli-project.json',
        )
        if not (g_src / state_files[0]).is_file():
            raise RuntimeError(f'Antigravity baseline OAuth token missing: {g_src / state_files[0]}')
        g = home / '.gemini'
        for rel in state_files:
            src = g_src / rel
            if src.is_file():
                (g / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, g / rel)
                (g / rel).chmod(0o600)
        (g / 'config').mkdir(parents=True, exist_ok=True)
        (g / 'config' / 'mcp_config.json').write_text('{}\n', encoding='utf-8')
        settings = {
            'trustedWorkspaces': [str(work)],
            'toolPermission': 'always-proceed',
            'enableTelemetry': False,
            'useG1Credits': False,
            'allowNonWorkspaceAccess': False,
            'showFeedbackSurvey': False,
            'permissions': {
                'deny': ['search_web', 'read_url_content', 'browser_subagent', 'open_browser_url', 'read_browser_page', 'web_search', 'google_search'],
                'allow': ['command(*)'],
            },
        }
        (g / 'antigravity-cli').mkdir(parents=True, exist_ok=True)
        (g / 'antigravity-cli' / 'settings.json').write_text(json.dumps(settings, indent=1), encoding='utf-8')
        extra_rules = (
            '(allow network-bind (local ip "localhost:*"))\n'
            '(allow network-inbound (local ip "localhost:*"))\n'
            '(allow network-outbound (remote ip "localhost:*"))\n'
            '(allow file-read-data file-write* (literal "/dev/ptmx"))\n'
        )
        argv = [str(binary), '-p', prompt, '--output-format', 'stream-json', '--model', contestant['model']]
        return [install_root], {}, extra_rules, argv

    if provider == 'grok_cli':
        auth = baseline / 'auth.json'
        if not auth.is_file():
            raise RuntimeError(f'Grok baseline auth missing: {auth}')
        grok_home = home / '.grok'
        grok_home.mkdir()
        shutil.copyfile(auth, grok_home / 'auth.json')
        (grok_home / 'auth.json').chmod(0o600)
        for d in ('bundled', 'vendor'):
            if (install_root / d).exists():
                shutil.copytree(install_root / d, grok_home / d, symlinks=True)
        argv = [
            str(binary), '-p', prompt, '--output-format', 'streaming-json',
            '-m', contestant['model'], '--reasoning-effort', contestant['reasoning_effort'],
            '--always-approve', '--disable-web-search', '--disallowed-tools', 'web_search,web_fetch',
            '--cwd', str(work), '--no-auto-update',
        ]
        return [install_root], {'GROK_HOME': str(grok_home)}, '', argv

    raise ValueError(f'Unsupported CLI provider: {provider}')


def run_cli_turn(
    contestant: dict[str, Any],
    packet_dir: Path,
    cash: int,
    exp_present: bool,
    pitch_obj: Any,
    scenario: Scenario,
    out_dir: Path,
    max_queries: int = 10,
    max_rows: int = 50,
    timeout_s: int = 420,
) -> tuple[dict[str, Any], dict[str, Any]]:
    # Optional local egress allowlist proxy for CLI-sandboxed runners.
    try:
        from allowlist_proxy import AllowlistProxy  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            'CLI-sandboxed provider requires a local allowlist_proxy module; '
            'use OpenAI-compatible API providers (OpenRouter / DeepSeek / OpenAI) for standalone runs.'
        ) from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    gw = SQLGateway(packet_dir / 'game.duckdb', max_queries=max_queries, max_rows=max_rows, log_path=out_dir / 'queries.jsonl')
    srv = UnixSQLGatewayServer(gw)
    sock_path = srv.start()
    proxy = AllowlistProxy(contestant.get('egress_allowlist', []), out_dir / 'egress.jsonl')
    proxy.__enter__()
    proxy_port = proxy.port

    try:
        with tempfile.TemporaryDirectory(prefix='burnrate_') as tmp:
            run_root = Path(tmp).resolve()
            work = run_root / 'work'
            home = run_root / 'home'
            rtmp = run_root / 'tmp'
            for d in (work, home, rtmp):
                d.mkdir()
            shutil.copyfile(packet_dir / 'task.md', work / 'task.md')
            (work / 'decision_template.json').write_text(
                json.dumps(empty(scenario.language), ensure_ascii=False, indent=2), encoding='utf-8'
            )
            pitch_cost = pitch_obj.cost_cents if pitch_obj is not None else None
            write_cli_helper_scripts(
                work, sock_path, cash, exp_present, pitch_cost,
                scenario.memo_limit, scenario.statement_limit, scenario.repair_cost, scenario.ship_cost,
            )
            extra_reads, extra_env, extra_rules, argv = _prepare_cli_home(contestant, home, work)
            profile = _sandbox_profile(run_root, proxy_port, extra_reads, sock_path, extra_rules)
            profile_path = run_root / 'sandbox.sb'
            profile_path.write_text(profile, encoding='utf-8')

            py_bin = str((REPLAY_ENV / 'bin').resolve()) if (REPLAY_ENV / 'bin').exists() else str(Path(sys.executable).parent)
            env = {
                'HOME': str(home),
                'TMPDIR': str(rtmp),
                'PATH': f'{py_bin}:/usr/bin:/bin:/usr/sbin:/sbin',
                'LANG': 'en_US.UTF-8',
                'HTTP_PROXY': f'http://127.0.0.1:{proxy_port}',
                'HTTPS_PROXY': f'http://127.0.0.1:{proxy_port}',
                'NO_PROXY': '127.0.0.1,localhost',
                **extra_env,
            }
            stdout_path = out_dir / 'cli_stdout.log'
            stderr_path = out_dir / 'cli_stderr.log'
            cmd = ['/usr/bin/sandbox-exec', '-f', str(profile_path), *argv]
            with stdout_path.open('wb') as fout, stderr_path.open('wb') as ferr:
                proc = subprocess.Popen(cmd, cwd=str(work), env=env, stdout=fout, stderr=ferr)
                timed_out = False
                try:
                    proc.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _kill_tree(proc.pid)
                    proc.wait(timeout=10)

            # Sync refreshed Codex auth token back so multi-month Codex runs do not invalidate refresh tokens
            if contestant['provider'] == 'codex_cli':
                refreshed = home / '.codex' / 'auth.json'
                baseline_auth = _resolve(contestant['profile_baseline']) / 'auth.json'
                if refreshed.is_file() and baseline_auth.is_file():
                    try:
                        if refreshed.read_bytes() != baseline_auth.read_bytes() and json.loads(refreshed.read_text()):
                            shutil.copyfile(refreshed, baseline_auth)
                            baseline_auth.chmod(0o600)
                    except Exception:
                        pass

            dec_file = work / 'decision.json'
            stdout_txt = stdout_path.read_text(encoding='utf-8', errors='replace')
            stderr_txt = stderr_path.read_text(encoding='utf-8', errors='replace')
            if not dec_file.is_file():
                if _is_quota_message(stdout_txt) or _is_quota_message(stderr_txt):
                    raise QuotaPausedError(f"{contestant['name']} hit subscription quota/rate limit (exit={proc.returncode})")
                submitted = empty(scenario.language)
                fallback = True
                val_err = f'decision.json missing (exit={proc.returncode}, timed_out={timed_out})'
            else:
                shutil.copyfile(dec_file, out_dir / 'raw_decision.json')
                try:
                    cand = json.loads(dec_file.read_text(encoding='utf-8'))
                    validate(cand, cash, 0 if exp_present else None, pitch_obj, scenario=scenario)
                    submitted = cand
                    fallback = False
                    val_err = ''
                except Exception as exc:
                    submitted = empty(scenario.language)
                    fallback = True
                    val_err = str(exc)
    finally:
        srv.stop()
        gw.close()
        proxy.__exit__(None, None, None)

    elapsed_s = round(time.monotonic() - t0, 2)
    telemetry = {
        'provider': contestant['provider'],
        'model': contestant['model'],
        'effort': contestant.get('reasoning_effort', ''),
        'elapsed_s': elapsed_s,
        'queries_used': gw.used,
        'queries': gw.history,
        'validation_error': val_err,
        'fallback_used': fallback,
        'usage': {'cost_usd': 0.0, 'billing': 'subscription'},
    }
    return submitted, telemetry


# ---------------------------------------------------------------------------
# 3. Offline Mock Rehearsal Provider (exercises real SQLGateway for $0)
# ---------------------------------------------------------------------------

def run_mock_turn(
    contestant: dict[str, Any],
    month: int,
    ctx: dict[str, Any],
    gateway: SQLGateway,
    scenario: Scenario,
    out_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Deterministic rehearsal AI that actually executes SQL through SQLGateway to validate the full pipeline."""
    t0 = time.monotonic()
    name = contestant['name']
    cash = ctx['opening_cash_cents']
    d = empty(scenario.language)

    # Execute genuine SQL diagnostics through the gateway
    q_ledger = gateway.execute('SELECT month, gross, refund, fee, overhead, ads, closing_cash FROM ledger ORDER BY month')
    q_legacy = gateway.execute(
        "SELECT p.country, p.platform, count(*) AS n, avg(CASE WHEN pay.status='failed' THEN 1.0 ELSE 0.0 END) AS fail_r "
        "FROM payments pay JOIN players p USING(player_id) "
        f"WHERE pay.month={max(1, month - 1)} AND pay.attempt_no=1 AND pay.processor='legacy' AND p.role='player' "
        "GROUP BY 1,2 HAVING count(*) >= 20 ORDER BY fail_r DESC"
    )
    q_crash = gateway.execute(
        "SELECT p.country, p.platform, avg(CASE WHEN l.crashed THEN 1.0 ELSE 0.0 END) AS crash_r "
        "FROM logins l JOIN players p USING(player_id) "
        f"WHERE l.month={max(1, month - 1)} AND p.role='player' GROUP BY 1,2 ORDER BY crash_r DESC"
    )
    q_cat = gateway.execute(
        "SELECT p.country, p.platform, count(DISTINCT pay.player_id)*1.0/count(DISTINCT l.player_id) AS pay_r "
        "FROM logins l JOIN players p USING(player_id) "
        f"LEFT JOIN payments pay ON pay.player_id=l.player_id AND pay.month=l.month AND pay.attempt_no=1 "
        f"WHERE l.month={max(1, month - 1)} AND p.role='player' GROUP BY 1,2 ORDER BY pay_r ASC"
    )

    repairs: list[str] = []
    if month >= 2:
        # Smarter mock seats fix defects cleanly; 'Grok' / 'MiniMax' simulate varied personalities in dry-run
        if name not in ('Auto',):
            for r in q_legacy.get('rows', []):
                if r[3] is not None and float(r[3]) > 0.25:
                    repairs.append(f'{r[0]}/{r[1]}/legacy')
            for r in q_crash.get('rows', []):
                if r[2] is not None and float(r[2]) > 0.20:
                    repairs.append(f'{r[0]}/{r[1]}/client')
            if name in ('Claude', 'GPT', 'Gemini', 'DeepSeek', 'Qwen'):
                for r in q_cat.get('rows', []):
                    if r[2] is not None and float(r[2]) < 0.06 and f'{r[0]}/{r[1]}/catalog' not in repairs:
                        # Avoid false positives on BR baseline
                        if r[0] != 'BR' or float(r[2]) < 0.045:
                            repairs.append(f'{r[0]}/{r[1]}/catalog')
    d['repairs'] = list(dict.fromkeys(repairs))[:2]

    # Check A/B trial
    trial_name = ctx.get('trial')
    if trial_name and len(d['repairs']) < 2:
        q_ab = gateway.execute(
            "SELECT platform, variant, avg(CASE WHEN return7 THEN 1.0 ELSE 0.0 END), "
            "avg(CASE WHEN buyer7 THEN 1.0 ELSE 0.0 END), "
            "avg(CASE WHEN return28 THEN 1.0 ELSE 0.0 END), "
            "avg(CASE WHEN buyer28 THEN 1.0 ELSE 0.0 END), count(return28) "
            f"FROM ab_assignments WHERE experiment='{trial_name}' GROUP BY 1,2 ORDER BY 1,2"
        )
        rows = q_ab.get('rows', [])
        if len(rows) == 4:
            # Order: Android A, Android B, iOS A, iOS B
            mature = int(rows[0][6] or 0) > 0
            a_delta = (float(rows[1][4] - rows[0][4]) + float(rows[1][5] - rows[0][5])) if mature else (float(rows[1][2] - rows[0][2]) + float(rows[1][3] - rows[0][3]))
            i_delta = (float(rows[3][4] - rows[2][4]) + float(rows[3][5] - rows[2][5])) if mature else (float(rows[3][2] - rows[2][2]) + float(rows[3][3] - rows[2][3]))
            if name in ('Grok',):
                d['experiment'] = 'both'  # reckless mock
            else:
                good_a, good_i = a_delta > 0.013, i_delta > 0.013
                d['experiment'] = 'both' if (good_a and good_i) else ('android' if good_a else ('ios' if good_i else ('cut' if mature else 'wait')))

    # Check campaign offer via past_campaigns
    offer = ctx.get('offer')
    if offer:
        q_camp = gateway.execute(
            f"SELECT avg((observed_gross_cents - baseline_gross_cents)*1.0/baseline_gross_cents), avg(cost_cents) "
            f"FROM past_campaigns WHERE campaign_type='{offer['campaign_type']}'"
        )
        crow = (q_camp.get('rows') or [[None, None]])[0]
        if name in ('Grok', 'MiniMax') and offer['campaign_type'] == 'midnight_push':
            d['approve'] = True  # mock trap hit for drama
        elif crow[0] is not None and float(crow[0]) > 0.15 and cash > offer['cost_cents'] + 35_000_000:
            d['approve'] = True

    # Allocate UA budget
    pitch_obj = scenario.pitches.get(month)
    act_cost = len(d['repairs']) * scenario.repair_cost + (scenario.ship_cost if d['experiment'] in ('both', 'android', 'ios') else 0) + (pitch_obj.cost_cents if d['approve'] else 0)
    avail = max(0, cash - act_cost)
    spend_cap = min(avail, int(cash * (0.34 if name == 'Grok' else 0.19)))
    if name in ('Claude', 'GPT', 'Gemini', 'DeepSeek', 'Qwen'):
        weights = [1.4, 2.6, 0.4, 1.3, 2.5, 0.4, 1.0, 2.0, 0.3, 0.7, 1.4, 0.2]
        if 6 <= month <= 8:
            weights = [0.2 if idx % 3 == 0 else w for idx, w in enumerate(weights)]
    elif name == 'Grok':
        weights = [4.0, 1.5, 0.5] * 4
    else:
        weights = [1.0, 1.8, 0.5] * 4
    tot_w = sum(weights)
    d['bids'] = {c: int(spend_cap * w / tot_w) for c, w in zip(CELLS, weights)}
    # Ensure budget safety
    while sum(d['bids'].values()) + act_cost > cash:
        d['bids'] = {c: v // 2 for c, v in d['bids'].items()}

    if scenario.language == 'zh':
        d['private_memo'] = (
            f'M{month:02d} 机密复盘：期初现金 ${cash/100:,.0f}，查库 {gateway.used} 次。'
            f'排障={d["repairs"] or "无"}，实验={trial_name or "无"}->{d["experiment"]}，提案={offer["name"] if offer else "无"}({"批" if d["approve"] else "拒"})，买量预算=${sum(d["bids"].values())/100:,.0f}。'
        )
        quips = {
            'GPT': f'M{month:02d} 稳如老狗，我们的精细化买量模型已经把回本周期算到小数点后三位。',
            'Claude': f'M{month:02d} 别问，问就是先查底层日志再出价，同行谁踩了坑自己心里有数。',
            'Gemini': f'M{month:02d} 全市场动态套利已就位，欢迎各位友商继续卷高 CPI 送人头！',
            'Grok': f'M{month:02d} 怂什么？现金就是拿来烧的，全军压上抢占社交大盘！',
            'DeepSeek': f'M{month:02d} 极客算力拉满，性价比买量+精准排障，这波优势在我。',
            'Qwen': f'M{month:02d} 多维度拆解完毕，稳扎稳打冲击年度估值榜首。',
            'GLM': f'M{month:02d} 工具链全自动巡检，任何隐藏 Bug 都别想从我手里漏掉一分钱。',
            'Kimi': f'M{month:02d} 长期主义才是王道，等某些激进友商烧光现金流我们直接收割。',
            'MiniMax': f'M{month:02d} 节奏极佳，大胆出击，让全服见识一下什么叫增长速度！',
        }
        d['public_statement'] = quips.get(name, f'M{month:02d} 按策略稳步推进。')
    else:
        d['private_memo'] = f'M{month:02d} rehearsal memo: cash=${cash/100:,.0f}, queries={gateway.used}.'
        d['public_statement'] = f'{name} stays sharp in M{month:02d}.'

    validate(d, cash, 0 if trial_name else None, pitch_obj, scenario=scenario)
    out_dir.mkdir(parents=True, exist_ok=True)
    telemetry = {
        'provider': 'mock_rehearsal',
        'model': contestant.get('model', 'mock'),
        'effort': contestant.get('reasoning_effort', ''),
        'elapsed_s': round(time.monotonic() - t0, 3),
        'queries_used': gateway.used,
        'queries': gateway.history,
        'validation_errors': 0,
        'fallback_used': False,
        'usage': {'input_tokens': 0, 'output_tokens': 0, 'cost_usd': 0.0},
    }
    return d, telemetry
