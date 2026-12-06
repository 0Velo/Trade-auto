"""봇 리플레이 DB 요약: python rpstat.py DB FROM TO [START]"""
import sqlite3
import sys

import numpy as np
import pandas as pd

KST = pd.Timedelta(hours=9)


def stat(db, frm, to, start=100.0):
    c = sqlite3.connect(db)
    t = pd.read_sql('select open_time, close_time, symbol, side, pnl, pct, reason, strategy from trades', c)
    eq = pd.read_sql('select time, balance from equity order by time', c)
    days = pd.date_range(frm, to, freq='D', inclusive='left')
    t['day'] = (pd.to_datetime(t.close_time, unit='ms') + KST).dt.floor('D')
    td = set(t.day)
    flags = np.array([d in td for d in days])
    # 가장 긴 무거래 구간 (일)
    gap, cur = 0, 0
    for f in flags:
        cur = 0 if f else cur + 1
        gap = max(gap, cur)
    e = eq.balance.to_numpy()
    mdd = float((1 - e / np.maximum.accumulate(e)).max()) if len(e) else 0.0
    end = start + t.pnl.sum()
    out = dict(trades=len(t), trade_day_pct=round(100 * flags.mean(), 1), win=round(100 * (t.pnl > 0).mean(), 1),
               liq=int((t.reason == '강제청산').sum()), timeout=int((t.reason == '보유시간 초과').sum()),
               end=round(end, 2), mdd_pct=round(100 * mdd, 1), max_gap_days=gap)
    per = t.groupby('strategy').agg(n=('pnl', 'size'), win=('pnl', lambda x: round(100 * (x > 0).mean(), 1)),
                                    pnl=('pnl', 'sum'), avg_pct=('pct', 'mean'),
                                    days=('day', 'nunique'))
    per['pnl'] = per.pnl.round(2)
    per['avg_pct'] = per.avg_pct.round(2)
    # 해당 전략만 거래한 날 수 (다른 전략 거래 없는 날)
    return out, per, t


if __name__ == '__main__':
    o, p, _ = stat(sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]) if len(sys.argv) > 4 else 100.0)
    print(o)
    print(p.to_string())
