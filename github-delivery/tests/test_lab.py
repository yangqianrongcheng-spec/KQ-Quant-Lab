"""Engineering checks with isolated fixtures. No personal holdout is consumed."""
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
from datetime import datetime
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
import market as m
import engine
import ledger
import stats
import shadow
import app


def cfg(**args):
    return m.settings(dict({"source":"user"},**args))


class Lab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(dir=m.LOCAL)
        cls.folder=Path(cls.temp.name)
        cls.df=m.features(m.make_demo())
        cls.days=pd.DatetimeIndex(sorted(cls.df.date.unique()))
        cls.raw=pd.read_csv(m.TEMPLATE)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def read(self,df):
        with patch.object(m,"INBOX",self.folder):
            df.to_csv(self.folder/"bars.csv",index=False)
            return m.read_data(cfg())

    def test_input_template(self):
        self.assertEqual(len(self.read(self.raw)),4)
        for column,value in [("available_at","2025-01-02 21:01"),("high",8),("upper",2),("member",3),
                             ("code","../x"),("lot",0),("tax_bps",-1),("factor",0),("external",123)]:
            test=self.raw.copy()
            test.loc[0,column]=value
            with self.subTest(column=column),self.assertRaises(ValueError):
                self.read(test)
        with self.assertRaisesRegex(ValueError,"重复"):
            self.read(pd.concat([self.raw,self.raw]))

    def test_configuration(self):
        for bad in [dict(samples=0),dict(pool=4,count=5),dict(top_p=1.1),dict(batch=99,samples=8),
                    dict(start="2025-02-02",end="2025-02-01"),dict(experience="2025-2"),
                    dict(mode="freeze",dataset="historical_1800"),
                    dict(rules=[dict(field="x",op=">",value=1)])]:
            with self.assertRaises(ValueError):
                cfg(**bad)

    def test_restart_can_recognize_only_matching_local_worker(self):
        info=dict(state="running",pid=123)
        with patch.object(app.psutil,"Process") as process:
            process.return_value.cmdline.return_value=["python", "src/worker.py", "one-run"]
            self.assertTrue(app.live_worker("one-run",info))
            self.assertFalse(app.live_worker("other-run",info))
            self.assertFalse(app.live_worker("one-run",dict(info,state="done")))

    def test_time_boundary(self):
        a=self.df[self.df.date<=self.days[100]]
        b=m.features(a)
        for col in ("liquidity","momentum","change","ratio","down","broken"):
            pd.testing.assert_series_equal(a[col],b[col])
        class Spy:
            def predict_batch(inner,histories,stamps,future,**kwargs):
                self.assertTrue(all(x.max()==self.days[100] for x in stamps))
                self.assertTrue(all(x.iloc[0]==self.days[101] for x in future))
                self.assertEqual(kwargs["top_p"],.9)
                return [pd.DataFrame({"close":[x.iloc[-1].close]}) for x in histories]
        score=m.infer(Spy(),self.df,self.df[self.df.date==self.days[100]].index.tolist(),
                      self.days[101],cfg(),1,42)
        np.testing.assert_allclose(score,0)

    def test_limits_and_costs(self):
        d=self.days[:7]
        bars=self.df.iloc[:7].copy()
        bars[["open","close","adj","adj_open"]]=10.
        bars["blockbuy"]=False
        bars["blocksell"]=False
        bars.loc[1,"blockbuy"]=True
        bars.loc[3,"blocksell"]=True
        bars.loc[4,["suspended","blocksell","blockbuy"]]=[1,True,True]
        code=bars.code.iloc[0]
        exchange=ledger.provider(bars,self.folder/"qlib")
        q={r.date:{code:r} for r in bars.itertuples()}
        targets={date:dict(A=[code] if i<2 else [],state="开启") for i,date in enumerate(d)}
        r,orders,hold=ledger.simulate(exchange,q,targets,d,cfg(capital=10000,count=1,cap=50),"A",1)
        self.assertEqual(orders.status.tolist(),["涨停","成交","跌停","停牌","成交"])
        self.assertEqual(orders.filled.tolist(),[0.,500.,0.,0.,500.])
        self.assertEqual(hold.shares.tolist(),[500.,500.,500.])
        self.assertEqual(r.closed.sum(),1)
        self.assertAlmostEqual(r.account.iloc[-1],10000-10-2.5-10)
        self.assertTrue((orders.date>orders.signal_date).all())
        self.assertTrue((r.cash>=0).all())
        double=ledger.simulate(exchange,q,targets,d,cfg(capital=10000,count=1,cap=50),"A",1,"slip")[0]
        self.assertAlmostEqual(double.account.iloc[-1],r.account.iloc[-1]-10)

    def test_custom_filters(self):
        s=self.df[self.df.date==self.days[99]].assign(score=1.,custom=0.)
        s.loc[s.index[4],"custom"]=1
        rules=[dict(field="custom",op=">",value=.5),dict(field="score",op=">=",value=1.)]
        t,_=ledger.selections(s,cfg(rules=rules))
        self.assertEqual(t[self.days[99]]["B"],["DEMO004"])
        t,_=ledger.selections(s,cfg(switch="external",threshold=0))
        self.assertEqual(t[self.days[99]]["B"],[])
        t,_=ledger.selections(s.assign(external=np.nan),cfg(switch="external"))
        self.assertIsNone(t[self.days[99]]["B"])

    def test_holdout_protection(self):
        for mode in ("research","benchmark","emotion"):
            with self.assertRaises(ValueError):
                engine.check_dates(cfg(mode=mode,experience="2025-11"),self.days)
        engine.check_dates(cfg(mode="prepare",experience="2025-11",start="2024-06-01",end="2024-10-11"),self.days[-30:])
        with self.assertRaises(ValueError):
            engine.check_dates(cfg(source="synthetic",mode="freeze"),self.days)

    def test_forward_checkpoints(self):
        d=pd.DatetimeIndex(["2026-12-17","2026-12-18"])
        now=datetime(2026,12,18,17)
        shadow.validate_day(d,"2026-12-21",now,dict(date="2026-12-17",next="2026-12-18"))
        for later in ("2026-12-18","2026-12-19",""):
            with self.assertRaises(ValueError):
                shadow.validate_day(d,later,now)
        with self.assertRaises(ValueError):
            shadow.validate_day(d,"2026-12-21",datetime(2026,12,19,17))
        with self.assertRaises(ValueError):
            shadow.validate_day(d,"2026-12-21",now,dict(date="2026-12-17",next="2026-12-20"))

    def test_rank_and_reversal(self):
        f=self.df.copy()
        f["score"]=f.code.str[-3:].astype(int)
        f["adj_open"]=np.exp(f.score*f.history/100000)
        for h in (1,5):
            g=stats.gate(f,f,self.days,h,self.folder)
            self.assertEqual(g["status"],"通过")
            self.assertEqual(g["days"],len(self.days)-h-1)
            self.assertAlmostEqual(g["ic"],1.)
            reverse=stats.gate(f,f.assign(score=-f.score),self.days,h,self.folder)
            self.assertEqual(reverse["status"],"反向，暂停")
            short=stats.gate(f,f,self.days[:20],h,self.folder)
            self.assertEqual(short["status"],"证据不足")

    def test_lock_isolated(self):
        f=self.df.copy()
        f["date"]=f.date.map(dict(zip(self.days,pd.bdate_range("2024-06-03",periods=len(self.days)))))
        f["available_at"]=f.date+pd.Timedelta(hours=18)
        root=self.folder/"isolated"
        root.mkdir()
        c=cfg(mode="freeze",experience="2025-12",start="2024-08-01",end="2025-05-15",confirmed=True,
              switch="external",threshold=20)
        with patch.object(engine,"LOCK",root),patch.object(m,"read_data",return_value=f),\
             patch.object(engine,"model_id",return_value="isolated-test-model"):
            with self.assertRaisesRegex(ValueError,"测时"):
                engine.run(c,root,lambda _:None)
            with patch.object(engine,"verify_benchmark",return_value={"test":True}):
                engine.run(c,root,lambda _:None)
            with self.assertRaisesRegex(ValueError,"覆盖"):
                engine.run(c,root,lambda _:None)
            with self.assertRaisesRegex(ValueError,"第 0 关"):
                engine.run(dict(c,mode="evaluate"),root,lambda _:None)
            with patch.object(engine,"prediction",side_effect=lambda frame,selected,*args:selected.assign(score=0.)):
                result=engine.run(dict(c,mode="gate"),root,lambda _:None)
                self.assertEqual(result["gate"]["1"]["status"],"证据不足")
            with self.assertRaisesRegex(ValueError,"已执行"):
                engine.run(dict(c,mode="gate"),root,lambda _:None)
            with self.assertRaisesRegex(ValueError,"停止"):
                engine.run(dict(c,mode="evaluate"),root,lambda _:None)
            f.loc[0,"open"]+=.01
            with self.assertRaisesRegex(ValueError,"发生变化"):
                engine.run(dict(c,mode="gate"),root,lambda _:None)

    def test_no_remote_or_invalid_run(self):
        client=app.app.test_client()
        self.assertEqual(client.post("/api/run",json={},headers={"Origin":"https://example.org"}).status_code,403)
        self.assertEqual(client.post("/api/run",json=dict(samples=-1)).status_code,400)
        self.assertEqual(client.get("/api/run/..").status_code,404)
        self.assertEqual(client.get("/").status_code,200)
        with client.get("/template") as response:
            self.assertEqual(response.status_code,200)


if __name__=="__main__":
    unittest.main(verbosity=2)
