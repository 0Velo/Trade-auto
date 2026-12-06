"""10배 · 익절 +1%(증거금 +10%) 고정 · 손절 없음(격리 청산 -9.5%) 백테스트.

증거금 기준 수익 = 가격수익 × 10, 최저 -100% (격리마진: 그 포지션 증거금만 날아감).
비용: 선물 테이커 0.05% + 슬리피지 0.02% = 편도 0.07%, 펀딩비 시간당 0.00125% (8시간 0.01%) 를 롱/숏 모두 비용으로.
학습: 8코인 2021-03~2023 / 검증: 36코인 2024-01~2026-11 (학습에서 고른 규칙을 그대로).
사용: python3 scripts/lev.py
"""
import glob
import itertools
import os
import sys
from multiprocessing import Pool

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from engine import Rule, backtest, indicators, load  # noqa: E402

LEV, TP, LIQ, COST, FUND = 10, 1.0, 9.5, 0.0007, 0.0000125
TRAIN8 = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']
ALL = sorted(os.path.basename(p).replace('USDT_4h.csv.gz', '') for p in glob.glob('/home/user/bitback-signal/data/*USDT_4h.csv.gz'))
HOLD_DAYS = {'7일': 7, '30일': 30, '무제한(180일)': 180}
TFS = {'15m': 0.25, '1h': 1, '4h': 4}
TRIG = [('any', 0), ('rsi14', 30), ('rsi2', 10), ('bb', 0), ('brk', 20)]

GRID = [(tf, hd, Rule(t, lv, tr, TP, 0, int(HOLD_DAYS[hd] * 24 / TFS[tf]), sd, 1.0, sl_pct=LIQ, funding=FUND, tp_mode='pct'))
        for tf, hd, (t, lv), tr, sd in itertools.product(TFS, HOLD_DAYS, TRIG, ['ema200', 'stack', 'none'], ['long', 'both'])]

_d = {}


def get(c, tf):
    if (c, tf) not in _d:
        df = load(f'{c}USDT', tf)
        _d[(c, tf)] = (df, indicators(df))
    return _d[(c, tf)]


def run(tf, r, coins, start, end):
    ts = []
    for c in coins:
        df, ind = get(c, tf)
        t = backtest(df, ind, r, cost=COST, start=start, end=end)
        if len(t):
            t['coin'] = c
            ts.append(t)
    if not ts:
        return pd.DataFrame(columns=['ret', 'reason', 'bars', 'coin', 'exit_time'])
    t = pd.concat(ts).sort_values('exit_time')
    t['m'] = np.maximum(t.ret * LEV, -1.0)   # 증거금 기준
    return t


def summ(t, tf):
    if len(t) == 0:
        return dict(n=0)
    m = t.m.to_numpy()
    liq = (t.reason == '손절').sum()
    # 계좌의 5% 를 증거금으로 쓰는 걸 거래마다 순서대로 반복했다고 가정 (동시보유 무시)
    eq = np.cumprod(1 + 0.05 * m)
    return dict(n=len(t), win=float((m > 0).mean()), liq=int(liq), liq_pct=liq / len(t),
                tout=int((t.reason == '시간청산').sum()), avg_m=float(m.mean()),
                hold_med_h=float(t.bars.median() * TFS[tf]),
                acct=float(eq[-1] - 1), acct_mdd=float((1 - eq / np.maximum.accumulate(eq)).max()))


def job(g):
    tf, hd, r = g
    return g, summ(run(tf, r, TRAIN8, '2021-03-01', '2024-01-01'), tf)


def oos(g):
    tf, hd, r = g
    return g, summ(run(tf, r, ALL, '2024-01-01', None), tf)


if __name__ == '__main__':
    with Pool(4) as p:
        tr = p.map(job, GRID, chunksize=4)
    tr_df = pd.DataFrame([dict(tf=g[0], hold=g[1], rule=g[2].label().split(' · 익절')[0] + ' · ' + g[2].side, **s) for g, s in tr])
    tr_df.to_csv('/home/user/bitback-signal/results/lev_train.csv', index=False)
    ok = sorted([x for x in tr if x[1].get('n', 0) >= 100], key=lambda x: -x[1]['avg_m'])[:15]
    with Pool(4) as p:
        te = dict(p.map(oos, [g for g, _ in ok]))
    rows = []
    for g, s in ok:
        o = te[g]
        rows.append(dict(봉=g[0], 버티기=g[1], 규칙=g[2].label().split(' · 익절')[0] + ' · ' + g[2].side,
                         학습_거래=s['n'], 학습_승률=s['win'], 학습_청산=s['liq'], 학습_평균=s['avg_m'],
                         검증_거래=o['n'], 검증_승률=o['win'], 검증_청산=o['liq'], 검증_시간청산=o['tout'],
                         검증_평균=o['avg_m'], 보유중앙_시간=o['hold_med_h'], 계좌5퍼씩=o['acct'], 계좌MDD=o['acct_mdd']))
    out = pd.DataFrame(rows)
    out.to_csv('/home/user/bitback-signal/results/lev_oos.csv', index=False)
    f = out.copy()
    for k in ['학습_승률', '검증_승률']:
        f[k] = (f[k] * 100).map('{:.1f}%'.format)
    for k in ['학습_평균', '검증_평균', '계좌5퍼씩', '계좌MDD']:
        f[k] = (f[k] * 100).map('{:+.1f}%'.format)
    pd.set_option('display.width', 300)
    pd.set_option('display.max_columns', 30)
    print('학습 증거금평균 상위 15개 → 검증에 그대로 적용')
    print(f.to_string(index=False))
    # 전체 그림: 학습 결과 분포
    v = tr_df[tr_df.n >= 100]
    print(f'\n학습 {len(v)}개 규칙 중 증거금 평균 플러스: {(v.avg_m > 0).sum()}개, 승률 92%↑: {(v.win >= .92).sum()}개')
