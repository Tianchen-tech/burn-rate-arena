import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import duckdb

from controller import load_roster, run_tournament
from desk import query
from engine import CELLS, NAMES, START, clear, empty, validate
from gateway import SQLGateway, UnixSQLGatewayServer
from packet import export_packet
from providers import QuotaPausedError
from scenarios import DEFAULT_SCENARIO, load_scenario
from season import run, save

HERE = Path(__file__).resolve().parent


class ArenaChecks(unittest.TestCase):
    def test_finite_market(self):
        small = [100_000] * 12
        floor, _, _ = clear(42, 1, {'a': small})
        high, cap, won = clear(42, 1, {'a': small, 'b': [100_000_000] * 12})
        self.assertTrue((high > floor).all())
        self.assertTrue((sum(won.values()) <= cap).all())
        self.assertTrue((won['a'] * high <= small).all())

    def test_order_validation(self):
        for bad in [
            dict(approve=True),
            dict(experiment='both'),
            dict(repairs=['JP/Android/legacy'] * 2),
            dict(bids={c: START for c in CELLS}),
            dict(public_statement=''),
            dict(bids={c: True for c in CELLS}),
            dict(private_memo='x' * 801),
            dict(public_statement='x' * 181),
        ]:
            with self.assertRaises(ValueError):
                validate(empty() | bad, START, None, None)
        with self.assertRaises(ValueError):
            validate(empty() | dict(experiment='both', repairs=['US/iOS/client', 'US/iOS/legacy']), START, 0, None)

    def test_symmetry_and_sealed_order(self):
        roster = dict.fromkeys(NAMES, 'baseline')
        a = run(701, roster=roster)
        b = run(701, roster=dict(reversed(list(roster.items()))))
        self.assertEqual(a['rounds'], b['rounds'])
        for rnd in a['rounds']:
            self.assertEqual(len(set(p['cash'] for p in rnd['rows'])), 1)

    def test_season_and_exit(self):
        a = run()
        self.assertEqual(a, run())
        self.assertEqual(len(a['rounds']), 12)
        balances = dict.fromkeys(NAMES, START)
        out = {}
        for m in a['rounds']:
            for r in m['rows']:
                n = r['name']
                if n in out:
                    self.assertEqual(r, out[n])
                    continue
                self.assertEqual(r['cash'], balances[n] + r['profit'])
                balances[n] = r['cash']
                self.assertEqual(r['profit'], r['gross'] - sum(r[k] for k in ('refund', 'fee', 'overhead', 'spend', 'cost')))
                self.assertEqual(r['value'], r['cash'] + r['forecast'])
                self.assertEqual(bool(r['bankrupt']), r['cash'] < 0)
                if r['bankrupt']:
                    out[n] = r
        self.assertTrue(out)

    def test_packet_scope_and_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'turn'
            d = empty() | dict(public_statement='SAY_THIS', private_memo='KEEP_THIS')
            ctx = export_packet('Orbit', 4, p, overrides={(3, 'Moss'): d})
            self.assertEqual({q.name for q in p.iterdir()}, {'game.duckdb', 'task.md'})
            text = (p / 'task.md').read_text(encoding='utf-8')
            self.assertIn('SAY_THIS', text)
            self.assertNotIn('KEEP_THIS', text)
            self.assertNotIn('open_issues', text)
            self.assertIn('past_campaigns', text)
            self.assertIn('company_actions', text)
            with duckdb.connect(str(p / 'game.duckdb'), read_only=True, config={'enable_external_access': 'false'}) as con:
                sql = lambda s: query(con, s)[1]
                self.assertEqual(sql('SELECT max(month) FROM logins'), [(3,)])
                self.assertEqual(sql('SELECT max(month) FROM payments'), [(3,)])
                self.assertEqual(sql('SELECT closing_cash FROM ledger WHERE month=3'), [(ctx['opening_cash_cents'],)])
                self.assertEqual(sql("SELECT count(return28) FROM ab_assignments WHERE experiment='Daily reminder'"), [(0,)])
                self.assertEqual(sql("SELECT count(return28) FROM ab_assignments WHERE experiment='Welcome pack'"), [(24000,)])
                self.assertEqual(
                    sql('SELECT sum(gross) FROM ledger'),
                    sql("SELECT sum(attempt_cents) FROM payments JOIN players USING(player_id) WHERE status='succeeded' AND role='player'"),
                )
                self.assertEqual(sql('SELECT sum(refund) FROM ledger'), sql('SELECT sum(amount_cents) FROM refunds'))
                self.assertEqual(sql('SELECT sum(ads) FROM ledger'), sql('SELECT sum(cost_cents) FROM ua_spend'))
                self.assertGreaterEqual(sql('SELECT count(*) FROM past_campaigns')[0][0], 4)
                with self.assertRaises(ValueError):
                    query(con, 'select 1; select 2')
                with self.assertRaises(duckdb.Error):
                    query(con, "SELECT * FROM read_csv('/etc/hosts')")
            out = Path(tmp) / 'out'
            save(run(overrides={(1, 'Orbit'): empty() | dict(public_statement='</script><b>hi')}), out)
            self.assertNotIn('</script><b>hi', (out / 'replay.html').read_text(encoding='utf-8'))

    def test_sql_gateway_limits_and_unix_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'turn'
            export_packet('Orbit', 3, p)
            gw = SQLGateway(p / 'game.duckdb', max_queries=2, max_rows=5, log_path=Path(tmp) / 'q.jsonl')
            srv = UnixSQLGatewayServer(gw)
            sock_path = srv.start()
            try:
                def call(sql_text):
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                        s.connect(str(sock_path))
                        s.sendall((json.dumps({'sql': sql_text}) + '\n').encode('utf-8'))
                        s.shutdown(socket.SHUT_WR)
                        buf = []
                        while chunk := s.recv(65536):
                            buf.append(chunk)
                    return json.loads(b''.join(buf).decode('utf-8'))

                r1 = call('SELECT player_id FROM players LIMIT 10')
                self.assertTrue(r1['ok'])
                self.assertEqual(r1['row_count'], 5)
                self.assertTrue(r1['truncated'])
                self.assertEqual(r1['remaining_queries'], 1)

                r2 = call('DROP TABLE players')
                self.assertFalse(r2['ok'])
                self.assertEqual(r2['remaining_queries'], 0)

                r3 = call('SELECT 1')
                self.assertFalse(r3['ok'])
                self.assertIn('Query limit reached', r3['error'])
            finally:
                srv.stop()
                gw.close()

    def test_s01_scenario_client_crash_and_offer_blurb(self):
        sc = load_scenario(HERE / 'seasons' / 's01_private.json')
        self.assertEqual(sc.season_id, 'S01')
        self.assertEqual(sc.language, 'zh')
        with tempfile.TemporaryDirectory() as tmp:
            # Month 9 sees Month 8 logins where US/iOS/client triggered!
            p = Path(tmp) / 'm9'
            ctx = export_packet('Orbit', 9, p, scenario=sc)
            self.assertIsNotNone(ctx['offer'])
            self.assertIn('past_campaigns', ctx['offer']['pitch'])
            with duckdb.connect(str(p / 'game.duckdb'), read_only=True) as con:
                row = con.execute(
                    "SELECT avg(CASE WHEN crashed THEN 1.0 ELSE 0.0 END), max(client_version) "
                    "FROM logins JOIN players USING(player_id) "
                    "WHERE month=8 AND country='US' AND platform='iOS' AND role='player'"
                ).fetchone()
                self.assertGreater(row[0], 0.30)
                self.assertEqual(row[1], '2.1')

    def test_controller_mock_checkpoint_and_quota_resume(self):
        sc = load_scenario(HERE / 'seasons' / 's01_private.json')
        rcfg = load_roster(HERE / 'seasons' / 's01_roster.json')
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'run_s01'
            # Run months 1-2 in mock mode
            res1 = run_tournament(sc, rcfg, out, mock=True, max_month=2, verbose=False)
            self.assertEqual(res1['status'], 'completed')
            self.assertEqual(res1['completed_months'], 2)
            self.assertTrue((out / 'replay.html').is_file())
            self.assertTrue((out / 'summary.md').is_file())

            # Simulate a quota pause on month 3 for Grok, then resume cleanly!
            real_mock = __import__('providers').run_mock_turn
            call_count = {'n': 0}

            def flaky_mock(contestant, month, ctx, gw, scenario, out_dir):
                call_count['n'] += 1
                if month == 3 and contestant['name'] == 'Grok':
                    raise QuotaPausedError('Simulated Grok weekly limit')
                return real_mock(contestant, month, ctx, gw, scenario, out_dir)

            with mock.patch('controller.run_mock_turn', side_effect=flaky_mock):
                res_pause = run_tournament(sc, rcfg, out, mock=True, max_month=3, workers=1, verbose=False)
            self.assertEqual(res_pause['status'], 'paused')
            self.assertEqual(res_pause['paused_at']['team'], 'Grok')
            self.assertEqual(res_pause['paused_at']['month'], 3)
            # Only GPT, Claude, Gemini, Grok (paused) should have been called in month 3 (months 1-2 cached!)
            self.assertEqual(call_count['n'], 4)

            # Now resume without the fault: finishes month 3 and embeds SQL telemetry in replay.html
            res2 = run_tournament(sc, rcfg, out, mock=True, max_month=3, verbose=False)
            self.assertEqual(res2['status'], 'completed')
            self.assertEqual(res2['completed_months'], 3)
            replay_txt = (out / 'replay.html').read_text(encoding='utf-8')
            self.assertIn('GPT-6.3 Astra', replay_txt)
            self.assertIn('DeepSeek V4.1 Flash 1214', replay_txt)
            self.assertIn('SQL AUDIT', replay_txt)


if __name__ == '__main__':
    unittest.main()
