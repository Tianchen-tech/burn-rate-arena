"""Parallel worlds must have no financial or information spillovers."""
import json
import tempfile
import unittest
from pathlib import Path

import duckdb
import numpy as np

from controller import _load_state, _save_state, load_roster, run_series, series_table
from engine import empty
from packet import export_packet
from parallel import offers, fill, draw, person_keys
from scenarios import load_scenario, CELLS
from season import run

ROOT=Path(__file__).resolve().parent
SC=load_scenario(ROOT/'seasons/p01_private.json')


class ParallelTests(unittest.TestCase):
    def test_peer_actions_and_removal(self):
        def path(roster, orders):
            game=run(scenario=SC,roster=roster,overrides=orders)
            return [{k:v for k,v in p.items() if k!='place'} for m in game['rounds'] for p in m['rows'] if p['name']=='First']
        solo=path({'First':'analyst'}, {})
        order=empty() | {'bids':dict.fromkeys(CELLS, SC.start_cash // 13)}
        self.assertEqual(solo,path({'Rival':'search','First':'analyst'},{(1,'Rival'):order}))
        self.assertEqual(solo,path({'First':'analyst','Rival':'blitz'},{}))
        self.assertEqual(len(solo),12)

    def test_same_orders_same_finances(self):
        game=run(scenario=SC,roster={'A':'baseline','B':'baseline'})
        for m in game['rounds']:
            a,b=m['rows']
            self.assertEqual(a['place'],b['place'])
            for k in ['value','forecast','cash','gross','profit','refund','by_market','charges']:
                self.assertEqual(a[k],b[k])
            self.assertEqual(a['spend'],sum(a['charges']))

    def test_common_users_keep_draws(self):
        a=person_keys(2,np.array([20,30]+[0]*10),100)
        b=person_keys(2,np.array([1,30]+[0]*10),100)
        for f in ['carry','pack','platform','intent','crash','reset']:
            np.testing.assert_array_equal(draw(a,42,3,f)[-130:],draw(b,42,3,f)[-130:])

    def test_fill(self):
        prices,block=offers(123,3,SC)
        bids=block*prices[0]+prices[1]-1
        units=fill(bids,prices,block)
        np.testing.assert_array_equal(units[0],block)
        self.assertFalse(units[1:].any())
        self.assertTrue((fill(bids+1,prices,block)[1]==1).all())
        for factor in range(10):
            budget=factor*bids
            units=fill(budget,prices,block)
            self.assertTrue((units<=block).all())
            self.assertTrue(((units*prices).sum(axis=0)<=budget).all())

    def test_packet_isolation_and_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            roster={'A':'search','OTHER_STUDIO':'launch'}
            order=empty()|{'public_statement':'OTHERS_QUOTE','private_memo':'OTHERS_SECRET'}
            ctx=export_packet('A',4,root/'turn',scenario=SC,roster=roster,overrides={(2,'OTHER_STUDIO'):order})
            page=(root/'turn/task.md').read_text()
            for word in ('OTHER_STUDIO','OTHERS_QUOTE','OTHERS_SECRET','prior_industry_by_gross','open_issues'):
                self.assertNotIn(word,page)
            self.assertEqual(ctx,export_packet('A',4,root/'second',scenario=SC,roster={'A':'search'}))
            self.assertEqual(len(ctx['current_quotes']),12)
            with duckdb.connect(str(root/'turn/game.duckdb'),read_only=True) as c:
                self.assertEqual(c.execute('select count(*) from ua_spend').fetchone()[0],108)
                self.assertEqual(c.execute('select sum(cost_cents) from ua_spend').fetchone(),c.execute('select sum(ads) from ledger').fetchone())
                self.assertEqual(c.execute('select closing_cash from ledger where month=3').fetchone()[0],ctx['opening_cash_cents'])
                self.assertEqual(c.execute("select sum(gross) from ledger").fetchone(),
                    c.execute("select sum(attempt_cents) from payments join players using(player_id) where role='player' and status='succeeded'").fetchone())

    def test_no_mode_mixing(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            roster={'roster_id':'A'}
            _save_state(p,_load_state(p,SC,roster,True))
            with self.assertRaises(ValueError):_load_state(p,SC,roster,False)
            with self.assertRaises(ValueError):_load_state(p,SC,roster|{'defaults':{}},True)
            with self.assertRaises(ValueError):_load_state(p,load_scenario(ROOT/'seasons/s01_private.json'),roster,True)

    def test_season_is_not_a_copy_of_s01(self):
        s01=load_scenario(ROOT/'seasons/s01_private.json')
        self.assertFalse(set(SC.issues.values()) & set(s01.issues.values()))
        self.assertFalse({p.campaign_type for p in SC.pitches.values()} & {p.campaign_type for p in s01.pitches.values()})
        self.assertEqual(sum(t.endswith('catalog') for t in SC.issues.values()),2)
        for p in SC.pitches.values():
            past=[c.observed_gross_cents/c.baseline_gross_cents for c in SC.past_campaigns if c.campaign_type==p.campaign_type]
            self.assertGreaterEqual(len(past),2)
            # The typical past run must be an honest guide to the true lift.
            self.assertAlmostEqual(float(np.median(past)),p.lift,delta=.02)

    def test_idle_firm_is_under_pressure(self):
        game=run(scenario=SC,roster={'A':'baseline'},overrides={(m,'A'):empty('zh') for m in range(1,13)})
        last=game['rounds'][-1]['rows'][0]
        self.assertTrue(last['bankrupt'] or last['value']<0)

    def test_series_ranks_by_median_run(self):
        row=lambda n,v,b=0:dict(name=n,value=v,cash=v,bankrupt=b)
        runs=[[row('Lucky',900),row('Steady',500),row('Gone',-1,12),row('Early',-1,7)],
              [row('Lucky',100),row('Steady',500),row('Gone',-1,11),row('Early',-1,8)],
              [row('Lucky',100),row('Steady',400),row('Gone',999),row('Early',-1,9)]]
        table=series_table([{'rounds':[{'rows':r}]} for r in runs])
        self.assertEqual([t['name'] for t in table],['Steady','Lucky','Gone','Early'])
        self.assertEqual([t['bankruptcies'] for t in table],[0,0,2,3])

    def test_series_resumes_and_keeps_its_plan(self):
        cfg=load_roster(ROOT/'seasons/s01_roster.json')
        cfg={**cfg,'contestants':[c for c in cfg['contestants'] if c['name'] in ('GPT','Auto')]}
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'series'
            first=run_series(SC,cfg,out,2,mock=True,verbose=False)
            before=(out/'r1/state.json').read_text()
            again=run_series(SC,cfg,out,2,mock=True,verbose=False)
            self.assertEqual(first['table'],again['table'])
            self.assertEqual(json.loads(before)['decisions'],json.loads((out/'r1/state.json').read_text())['decisions'])
            self.assertIn('FINAL',(out/'series.md').read_text())
            with self.assertRaises(ValueError):
                run_series(SC,cfg,out,3,mock=True,verbose=False)
