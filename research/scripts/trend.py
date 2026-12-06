"""선물용 탐색: 짧은 손절 / 큰 익절. 학습(8코인, 2021-03~2023)에서 고르고, 고른 것 전부를 검증(2024-01~, 36코인)에 그대로 적용.

사용: python3 scripts/trend.py 4h
"""
import glob
import itertools
import os
import sys
from multiprocessing import Pool

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from engine import Rule, backtest, indicators, load, stats  # noqa: E402

TF = sys.argv[1]
TRAIN8 = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']
ALL = sorted(os.path.basename(p).replace('USDT_4h.csv.gz', '') for p in glob.glob('/home/user/bitback-signal/data/*USDT_4h.csv.gz'))
NEW = [c for c in ALL if c not in TRAIN8]

TRIG = [('brk', 20), ('brk', 55), ('pull', 40), ('pull', 45), ('rsi14', 30), ('bb', 0)]
GRID = [Rule(t, lv, tr, tp, sl, mb, sd, 1.0)
        for (t, lv), tr, tp, sl, mb, sd in itertools.product(
            TRIG, ['ema200', 'stack'], [2, 3, 4, 6], [1, 1.5, 2], [48, 120], ['long', 'both'])
        if tp >= sl]

_data = {}


def get(c):
    if c not in _data:
        df = load(f'{c}USDT', TF)
        _data[c] = (df, indicators(df))
    return _data[c]


def run(r, coins, start, end):
    ts = []
    for c in coins:
        df, ind = get(c)
        t = backtest(df, ind, r, start=start, end=end)
        if len(t):
            t['coin'] = c
            ts.append(t)
    return pd.concat(ts).sort_values('exit_time') if ts else pd.DataFrame(columns=['ret', 'slpct', 'coin'])


def summarize(t, coins):
    s = stats(t)
    pos = sum(1 for c in coins if (t.coin == c).sum() >= 5 and t[t.coin == c].ret.mean() > 0)
    tot = sum(1 for c in coins if (t.coin == c).sum() >= 5)
    return dict(n=s['trades'], win=s['win'], avg=s['avg'], pf=s['pf'],
                sl_med=float(t.slpct.median()) if len(t) else np.nan,
                sl_p90=float(t.slpct.quantile(.9)) if len(t) else np.nan,
                plus_coins=f'{pos}/{tot}')


def train_one(r):
    return r, summarize(run(r, TRAIN8, '2021-03-01', '2024-01-01'), TRAIN8)


def oos_one(r):
    return (r, summarize(run(r, TRAIN8, '2024-01-01', None), TRAIN8),
            summarize(run(r, NEW, '2024-01-01', None), NEW),
            summarize(run(r, ALL, '2024-01-01', None), ALL))


if __name__ == '__main__':
    with Pool(4) as p:
        tr = p.map(train_one, GRID, chunksize=8)
    df = pd.DataFrame([dict(rule=r.label(), **s) for r, s in tr])
    df.to_csv(f'/home/user/bitback-signal/results/trend_train_{TF}.csv', index=False)
    ok = [(r, s) for r, s in tr if s['n'] >= 80 and s['pf'] > 1.15]
    ok.sort(key=lambda x: -x[1]['avg'])
    top = [r for r, _ in ok[:20]]
    print(f'[{TF}] 후보 {len(GRID)}개 → 학습 PF>1.15 & 거래≥80: {len(ok)}개. 학습 평균 상위 {len(top)}개를 검증에 그대로 적용')
    with Pool(4) as p:
        res = p.map(oos_one, top)
    trd = dict(tr)
    rows = []
    for r, a, b, c in res:
        t = trd[r]
        rows.append(dict(rule=r.label(), 학습_n=t['n'], 학습_승률=t['win'], 학습_평균=t['avg'], 학습_PF=t['pf'],
                         검증학습코인_평균=a['avg'], 검증새코인_평균=b['avg'],
                         검증_n=c['n'], 검증_승률=c['win'], 검증_평균=c['avg'], 검증_PF=c['pf'],
                         플러스코인=c['plus_coins'], 손절폭_중앙=c['sl_med'], 손절폭_상위10=c['sl_p90']))
    out = pd.DataFrame(rows)
    out.to_csv(f'/home/user/bitback-signal/results/trend_oos_{TF}.csv', index=False)
    pd.set_option('display.width', 300)
    pd.set_option('display.max_columns', 30)
    f = out.copy()
    for k in f.columns:
        if k in ('학습_승률', '검증_승률'):
            f[k] = (f[k] * 100).map('{:.0f}%'.format)
        elif '평균' in k or '손절폭' in k:
            f[k] = (f[k] * 100).map('{:+.2f}%'.format)
        elif 'PF' in k:
            f[k] = f[k].map('{:.2f}'.format)
    print(f.to_string(index=False))
