"""Read-only SQL query gateway with strict query cap, row truncation, and Unix-socket server for sandboxed CLIs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import threading
import time
from typing import Any
import uuid

import duckdb


def _json_safe(val: Any) -> Any:
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    return str(val)


class SQLGateway:
    """Enforces read-only single SELECT/WITH SQL queries with strict count and row limits."""

    def __init__(self, db_path: Path, max_queries: int = 10, max_rows: int = 50,
                 log_path: Path | None = None):
        self.db_path = Path(db_path)
        self.max_queries = int(max_queries)
        self.max_rows = int(max_rows)
        self.log_path = Path(log_path) if log_path else None
        self.used = 0
        self.history: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._con = duckdb.connect(
            str(self.db_path),
            read_only=True,
            config={'enable_external_access': 'false', 'threads': '2', 'memory_limit': '512MB'},
        )

    def close(self):
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None

    def _log(self, entry: dict[str, Any]):
        self.history.append(entry)
        if self.log_path is not None:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(entry, ensure_ascii=False) + '\n')

    def execute(self, sql: str) -> dict[str, Any]:
        with self._lock:
            t0 = time.monotonic()
            if self._con is None:
                return {'ok': False, 'error': 'Gateway is closed.', 'remaining_queries': 0}
            if self.used >= self.max_queries:
                res = {
                    'ok': False,
                    'error': f'Query limit reached ({self.max_queries}/{self.max_queries}). Submit your decision now.',
                    'query_index': self.used,
                    'remaining_queries': 0,
                }
                self._log({'sql': sql, **res, 'elapsed_ms': 0})
                return res
            if not isinstance(sql, str) or not sql.strip():
                return {'ok': False, 'error': 'SQL query must be a non-empty string.', 'remaining_queries': self.max_queries - self.used}
            self.used += 1
            qidx = self.used
            rem = self.max_queries - self.used
            try:
                stmts = self._con.extract_statements(sql)
                if len(stmts) != 1 or stmts[0].type != duckdb.StatementType.SELECT:
                    raise ValueError('Supply exactly one read-only SELECT or WITH statement.')
                cursor = self._con.execute(sql)
                cols = [d[0] for d in cursor.description]
                raw_rows = cursor.fetchmany(self.max_rows + 1)
                truncated = len(raw_rows) > self.max_rows
                rows = [[_json_safe(x) for x in r] for r in raw_rows[:self.max_rows]]
                elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
                res = {
                    'ok': True,
                    'query_index': qidx,
                    'remaining_queries': rem,
                    'columns': cols,
                    'rows': rows,
                    'row_count': len(rows),
                    'truncated': truncated,
                    'elapsed_ms': elapsed_ms,
                }
                self._log({
                    'query_index': qidx,
                    'sql': sql.strip(),
                    'ok': True,
                    'row_count': len(rows),
                    'truncated': truncated,
                    'elapsed_ms': elapsed_ms,
                })
                return res
            except Exception as exc:
                elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
                err = str(exc)[:600]
                res = {
                    'ok': False,
                    'query_index': qidx,
                    'remaining_queries': rem,
                    'error': err,
                    'elapsed_ms': elapsed_ms,
                }
                self._log({
                    'query_index': qidx,
                    'sql': sql.strip(),
                    'ok': False,
                    'error': err,
                    'elapsed_ms': elapsed_ms,
                })
                return res


class UnixSQLGatewayServer:
    """Hosts SQLGateway on a short macOS-safe Unix domain socket for sandboxed CLI contestants."""

    def __init__(self, gateway: SQLGateway):
        self.gateway = gateway
        self.sock_path = Path(f'/tmp/br_{uuid.uuid4().hex[:10]}.sock')
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> Path:
        if self.sock_path.exists():
            self.sock_path.unlink()
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(str(self.sock_path))
        os.chmod(self.sock_path, 0o600)
        self._sock.listen(8)
        self._sock.settimeout(0.25)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self.sock_path

    def _serve(self):
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                chunks = []
                while True:
                    data = conn.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                    if b'\n' in data:
                        break
                raw = b''.join(chunks).decode('utf-8', errors='replace').strip()
                req = json.loads(raw) if raw else {}
                res = self.gateway.execute(req.get('sql', ''))
                conn.sendall((json.dumps(res, ensure_ascii=False) + '\n').encode('utf-8'))
            except Exception as exc:
                try:
                    conn.sendall((json.dumps({'ok': False, 'error': str(exc)}) + '\n').encode('utf-8'))
                except OSError:
                    pass
            finally:
                conn.close()

    def stop(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self.sock_path.exists():
            try:
                self.sock_path.unlink()
            except OSError:
                pass


def write_cli_helper_scripts(work_dir: Path, sock_path: Path, cash: int,
                             exp_present: bool, pitch_cost: int | None,
                             memo_limit: int, statement_limit: int,
                             repair_cost: int, ship_cost: int):
    """Places query_db.py and validate_decision.py inside a CLI contestant's turn workspace."""
    query_script = f'''#!/usr/bin/env python3
"""Read-only SQL gateway client (max 10 queries, 50 rows/query)."""
import json, socket, sys

SOCK = {str(sock_path)!r}

def main():
    if len(sys.argv) > 1:
        sql = " ".join(sys.argv[1:])
    else:
        sql = sys.stdin.read()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(SOCK)
        s.sendall((json.dumps({{"sql": sql}}) + "\\n").encode("utf-8"))
        s.shutdown(socket.SHUT_WR)
        buf = []
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf.append(chunk)
    res = json.loads(b"".join(buf).decode("utf-8"))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(0 if res.get("ok") else 1)

if __name__ == "__main__":
    main()
'''
    (work_dir / 'query_db.py').write_text(query_script, encoding='utf-8')
    (work_dir / 'query_db.py').chmod(0o755)

    validate_script = f'''#!/usr/bin/env python3
"""Local decision.json validator for the current turn."""
import json, sys

CELLS = ("US-A","US-B","US-C","JP-A","JP-B","JP-C","DE-A","DE-B","DE-C","BR-A","BR-B","BR-C")
COUNTRIES = ("US","JP","DE","BR")
ACTIONS = ("both","android","ios","wait","cut")
CASH = {cash}
EXP_PRESENT = {exp_present!r}
PITCH_COST = {pitch_cost!r}
MEMO_LIMIT = {memo_limit}
STATEMENT_LIMIT = {statement_limit}
REPAIR_COST = {repair_cost}
SHIP_COST = {ship_cost}

def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "decision.json"
    d = json.loads(open(path, encoding="utf-8").read())
    req = {{"bids","repairs","experiment","approve","private_memo","public_statement"}}
    if type(d) != dict or set(d) != req:
        raise SystemExit(f"INVALID: keys mismatch. Required: {{sorted(req)}}")
    b = d["bids"]
    if type(b) != dict or set(b) != set(CELLS) or any(type(x) != int or x < 0 or x > CASH for x in b.values()):
        raise SystemExit(f"INVALID: bids must map exact 12 markets to integer USD cents in [0, {{CASH}}]")
    fixes = d["repairs"]
    allowed = {{f"{{c}}/{{p}}/{{k}}" for c in COUNTRIES for p in ("Android","iOS") for k in ("client","catalog","legacy")}}
    if type(fixes) != list or any(type(v) != str or v not in allowed for v in fixes) or len(set(fixes)) != len(fixes):
        raise SystemExit("INVALID: repairs must be unique strings COUNTRY/Platform/component")
    act = d["experiment"]
    if act not in ACTIONS or (not EXP_PRESENT and act != "wait"):
        raise SystemExit(f"INVALID: experiment={{act!r}} (pending={{EXP_PRESENT}})")
    if type(d["approve"]) != bool or (d["approve"] and PITCH_COST is None):
        raise SystemExit("INVALID: approve must be bool and false when no offer")
    for k, lim in [("private_memo", MEMO_LIMIT), ("public_statement", STATEMENT_LIMIT)]:
        if type(d[k]) != str or not d[k].strip() or len(d[k]) > lim:
            raise SystemExit(f"INVALID: {{k}} must be non-empty string with length <= {{lim}}")
    ship = act in ACTIONS[:3]
    if len(fixes) + ship > 2:
        raise SystemExit("INVALID: max 2 action points (len(repairs) + launch <= 2)")
    cost = len(fixes) * REPAIR_COST + ship * SHIP_COST + (PITCH_COST if d["approve"] else 0)
    total = cost + sum(b.values())
    if total > CASH:
        raise SystemExit(f"INVALID: cash overcommitted ({{total}} > {{CASH}})")
    print(f"VALID: action_cost={{cost}}, ad_budget={{sum(b.values())}}, cash_buffer={{CASH - total}}")

if __name__ == "__main__":
    main()
'''
    (work_dir / 'validate_decision.py').write_text(validate_script, encoding='utf-8')
    (work_dir / 'validate_decision.py').chmod(0o755)
