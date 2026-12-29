"""One open auction per session. Qlib checks side limits and books the fills."""
import json
import math

import numpy as np
import pandas as pd
import qlib
from qlib.data import D
from qlib.backtest.decision import Order
from qlib.backtest.position import Position
from qlib.backtest.exchange import Exchange
from market import FEATURES, rule_pass, sentiment_state


def provider(df, directory):
    for sub in ("calendars","instruments","features"):
        (directory/sub).mkdir(parents=True, exist_ok=True)
    calendar = pd.DatetimeIndex(sorted(df.date.unique()))
    (directory/"calendars/day.txt").write_text("\n".join(calendar.strftime("%Y-%m-%d"))+"\n")
    instruments = []
    for code,group in df.groupby("code"):
        if code in {"CON","PRN","NUL","AUX"} or code.startswith(("COM","LPT")):
            raise ValueError("不支持该证券代码")
        start,end = group.date.min(),group.date.max()
        instruments.append(f"{code}\t{start:%Y-%m-%d}\t{end:%Y-%m-%d}")
        folder = directory/"features"/code.lower()
        folder.mkdir(exist_ok=True)
        offset = calendar.get_loc(start)
        data = group.set_index("date").reindex(calendar[offset:calendar.get_loc(end)+1])
        for field in ["open","close","change","volume","factor","blockbuy","blocksell"]:
            values = data[field].astype(float).to_numpy()
            np.r_[offset,values].astype("<f4").tofile(folder/f"{field}.day.bin")
    (directory/"instruments/all.txt").write_text("\n".join(instruments)+"\n")
    qlib.init(provider_uri=str(directory),region="cn",kernels=1,expression_cache=None,dataset_cache=None)
    exchange = Auction(codes=sorted(df.code.unique()),freq="day",deal_price="open",
                       limit_threshold=("$blockbuy","$blocksell"),trade_unit=None)
    original = df.set_index(["code","date"]).sort_index()
    check = exchange.quote_df.reindex(original.index)
    for col in ["open","close","factor","volume","blockbuy","blocksell"]:
        if not np.allclose(check["$"+col], original[col],rtol=1e-5):
            raise ValueError(f"Qlib 回读不一致 {col}")
    return exchange


def costs(value, selling, cfg, tax, slip):
    if value<=0:
        return 0.,0.,0.
    return (max(cfg["minimum"],value*cfg["commission"]/10000),
            value*tax/10000 if selling else 0.,value*slip/10000)


class Auction(Exchange):
    def _calc_trade_info_by_order(self, order, position, dealt_order_amount):
        bar = self.bar
        selling = order.direction == Order.SELL
        order.factor = bar.factor
        price = bar.open*bar.factor
        amount = order.amount
        raw = amount*bar.factor
        if not selling:
            raw = min(raw,position.get_cash()/bar.open)
            raw = math.floor(raw/bar.lot+1e-8)*bar.lot
            while raw>0:
                value = raw*bar.open
                if value+sum(costs(value,False,self.cfg,0,self.slip))<=position.get_cash()+1e-8:
                    break
                raw -= bar.lot
            amount = raw/bar.factor
        order.deal_amount = amount
        value = amount*price
        return price,value,sum(costs(value,selling,self.cfg,self.tax,self.slip))


def selections(signals,cfg,emotion=False,rule_control=False):
    targets, reasons = {},[]
    for date,group in signals.groupby("date"):
        group = group.sort_values(["score","code"],ascending=[False,True])
        count = cfg["count"]
        equal = sorted(group.code)
        simple = group.sort_values(["momentum","code"],ascending=[False,True]).head(count).code.tolist()
        base = equal if emotion else group.head(count).code.tolist()
        state, _ = sentiment_state(group,cfg)
        keep = pd.Series(True,index=group.index)
        if not emotion and cfg["rules"]:
            require_all=cfg.get("rule_match","all")=="all"
            checks=[]
            for rule in cfg["rules"]:
                field = rule["field"]
                if field not in group:
                    raise ValueError(f"数据中缺少 {field}")
                passed = rule_pass(group[field],rule)
                checks.append((rule,passed))
            results = pd.concat([passed for _,passed in checks],axis=1)
            keep = results.all(axis=1) if require_all else results.any(axis=1)
            for rule,passed in checks:
                for code in group.loc[~passed & ~keep,"code"]:
                    reasons.append((date,code,FEATURES[rule["field"]]+rule["op"]+str(rule["value"])))
        if cfg.get("pattern", {}).get("entry") and not emotion:
            passed = group.pattern_entry
            reasons.extend((date, code, "均线缠绕未达标") for code in group.loc[~passed,"code"])
            keep &= passed
        eligible = group.loc[keep]
        chosen = equal if emotion else eligible.code.head(count).tolist()
        if rule_control:
            control = eligible.sort_values(["liquidity","code"],ascending=[False,True]).code.head(count).tolist()
        if state!="开启":
            reasons.append((date,"ALL","情绪"+state))
            chosen = [] if state=="关闭" else None
        targets[date] = dict(A=base,B=chosen,equal=equal,simple=simple,state=state)
        if rule_control:
            targets[date]["rule_only"] = control if state=="开启" else chosen
    return targets,pd.DataFrame(reasons,columns=["date","code","condition_not_met"])


def simulate(exchange, quotes, targets, dates, cfg, track, horizon, scenario="base", offset=0, emotion=False):
    cash = cfg["capital"]
    pos = Position(cash=cash)
    exchange.cfg = cfg
    exchange.slip = cfg["slip"]*(2 if scenario=="slip" else 1)
    previous = cash
    rows,orders,holdings = [],[],[]
    active = {}
    pending = set()
    forced = {}
    uses_rules = track in ("B","rule_only") and not emotion
    for step,date in enumerate(dates[1:]):
        signal_step = step-int(scenario=="late")
        signal_date = dates[max(signal_step,0)]
        state = targets.get(signal_date,{}).get("state","缺失")
        rebalance = signal_step>=offset and (signal_step-offset)%horizon==0
        selection = targets.get(signal_date,{}).get(track)
        if scenario=="matched" and targets.get(signal_date,{}).get("B") is None:
            rebalance=False
        if selection is None:
            rebalance = False
        if rebalance:
            slots = len(selection) if track=="equal" or emotion else cfg["count"]
            weight = min(cfg["cap"]/100,1/max(slots,1))
            if uses_rules:
                weight *= cfg["exposure"]/100
            if scenario=="matched":
                rule_selection=targets[signal_date]["B"]
                if rule_selection is None:
                    raise ValueError("等目标仓位对照需要有效信号")
                weight *= len(rule_selection)/max(1,len(selection))
                if not emotion:
                    weight *= cfg["exposure"]/100
            active = {code:weight for code in selection if weight>0}
            pending = set(pos.get_stock_list())-set(active)
        if uses_rules and signal_step >= 0:
            for code in targets.get(signal_date,{}).get("exit",set()):
                if pos.check_stock(code):
                    forced.setdefault(code,signal_date)
            for code in forced:
                active.pop(code,None)
            pending.update(forced)
        bars = quotes[date]
        previous_quotes = quotes[dates[step]]
        trades = []
        sold_today = set()
        for code in sorted(set(pos.get_stock_list())|set(active)):
            if code not in bars:
                raise ValueError(f"{date.date()} {code} 持仓或目标缺少行情，请补停牌或退市处置记录")
            if not rebalance and code not in pending:
                continue
            bar = bars[code]
            held = pos.get_stock_amount(code)
            desired = 0.
            if code in active:
                desired = previous*active[code]/previous_quotes[code].adj
            delta = desired-held
            if scenario=="churn" and rebalance and held>0 and desired>0:
                trades.extend([(-held,code),(desired,code)])
                continue
            if desired>0:
                units = math.floor(abs(delta)*bar.factor/bar.lot+1e-8)
                delta = math.copysign(units*bar.lot/bar.factor,delta)
            if abs(delta)>1e-9:
                trades.append((delta,code))
        totals = dict(commission=0.,tax=0.,slippage=0.,closed=0,rejected=0,attempts=0)
        turnover = 0
        for delta,code in sorted(trades,key=lambda item:(item[0]>0,item[1])):
            bar = bars[code]
            selling = delta<0
            if not selling and code in sold_today and pos.check_stock(code):
                continue
            order = Order(code,abs(delta),Order.SELL if selling else Order.BUY,date,date)
            exchange.bar = bar
            exchange.tax = getattr(bar,"tax_bps",cfg["tax"])
            value,fees,_ = exchange.deal_order(order,position=pos)
            commission,tax,slippage = costs(value,selling,cfg,exchange.tax,exchange.slip)
            reason = "成交"
            if value==0:
                reason = "停牌" if bar.suspended else ("跌停" if selling else "涨停" if bar.blockbuy else "现金或交易单位不足")
                totals["rejected"]+=1
            elif order.deal_amount+1e-7<abs(delta):
                reason = "部分成交"
            exit_date = forced.get(code)
            if selling:
                sold_today.add(code)
                if not pos.check_stock(code):
                    pending.discard(code)
                    forced.pop(code,None)
                    totals["closed"]+=1
            turnover += value
            totals["attempts"]+=1
            totals["commission"]+=commission
            totals["tax"]+=tax
            totals["slippage"]+=slippage
            orders.append(dict(signal_date=exit_date if exit_date is not None else signal_date,date=date,code=code,side="卖" if selling else "买",
                               requested=abs(delta)*bar.factor,filled=order.deal_amount*bar.factor,
                               price=bar.open,value=value,commission=commission,tax=tax,slippage=slippage,status=reason))
            if cfg.get("pattern",{}).get("exit") and uses_rules:
                orders[-1]["trigger"] = "形态卖出" if exit_date is not None else "例行调仓"
        largest = 0
        for code in sorted(pos.get_stock_list()):
            bar = bars[code]
            pos.update_stock_price(code,bar.adj)
            value = pos.get_stock_amount(code)*bar.adj
            largest = max(largest,value)
            holdings.append(dict(date=date,code=code,shares=pos.get_stock_amount(code)*bar.factor,value=value))
        account = pos.calculate_value()
        if pos.get_cash() < -1e-5 or account<=0:
            raise ValueError("账户现金或净值异常")
        fees = totals["commission"]+totals["tax"]+totals["slippage"]
        rows.append(dict(date=date,account=account,cash=pos.get_cash(),turnover=turnover/previous,
                         exposure=1-pos.get_cash()/account,largest=largest/account,
                         target=json.dumps(active,sort_keys=True),switch=state,fees=fees,cost=fees/previous,
                         **{"return":(account-previous+fees)/previous},**totals))
        previous = account
    report = pd.DataFrame(rows).set_index("date")
    return report,pd.DataFrame(orders),pd.DataFrame(holdings)
