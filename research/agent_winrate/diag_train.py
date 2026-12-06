"""학습 구간만: 기준 규칙 거래들의 특징 구간별 승률/평균 (필터 아이디어 탐색용). 검증/최종 데이터는 보지 않음."""
import sys
sys.path.insert(0, '/home/user/bitback-signal/research/agent_winrate')
import numpy as np
import pandas as pd
import wrlib as W
a = W.load_all()
pm = W.period_mask(a, 'train')
print('train coins:', sorted(a.loc[pm, 'coin'].unique().tolist()))
out = W.outcome(a, 2, 7, None)
mask = pm & (a.s_rsi14 < 30).to_numpy() & (a.s_dema200 > 0).to_numpy()
t = W.trades(a, mask, out)
print('baseline', W.summ(t))
# 비중첩 거래 대신 '모든 후보 행' 기준 진단 (표본 많게): 학습 구간 rsi14<35 후보 전부
m, bars, reason = out
c = a[pm & (a.s_rsi14 < 35).to_numpy()].copy()
c['m'] = m[pm & (a.s_rsi14 < 35).to_numpy()]
c['liq'] = c.m <= -0.99
print('all candidate rows', len(c), 'win', (c.m > 0).mean().round(4), 'avg', c.m.mean().round(4))
feats = ['s_rsi14', 's_rsi2', 's_dema200', 's_dema50', 's_e50gt200', 'atrpct', 'atrrank', 'dsig', 'dsig1', 'liq_sig', 's_r1h', 's_r4h',
         's_r24h', 's_r7d', 'volr', 's_bbz', 'hour', 'wd', 'age', 's_h1_rsi14', 's_h4_rsi14', 's_h1_dema200', 's_h4_dema200',
         's_h4_dema50', 's_h4_e50gt200', 'h4_atrpct', 's_h4_r24h', 's_btc_r24h', 's_btc_r4h', 'btc_dsig', 's_btc_dema200',
         's_btc_h4_dema200', 's_btc_h4_dema50', 's_btc_h4_e50gt200', 's_btc_rsi14', 'side']
pd.set_option('display.width', 250)
for f in feats:
    x = c[f]
    if x.nunique() <= 8:
        g = c.groupby(x, observed=True)
    else:
        g = c.groupby(pd.qcut(x, 10, duplicates='drop'), observed=True)
    r = g.agg(n=('m', 'size'), win=('m', lambda v: (v > 0).mean()), liq=('liq', 'mean'), avg=('m', 'mean'))
    print(f'\n== {f}'); print(r.round(4).to_string())
