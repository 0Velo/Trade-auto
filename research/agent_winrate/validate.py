"""학습 격자에서 사전 규칙으로 후보를 뽑아 검증 구간(2024-01~2025-06)에 그대로 적용 → 최종 후보 ≤3개 선정.
사전 규칙: 학습 n>=300, 플러스 코인>=60% 중 t-stat 상위 15 + both 상위 3 + short 상위 2 + 기준(lev.py 최고) 1.
검증 선정: 검증 n>=200, 평균>0, 플러스 코인>=50% 인 것 중 검증 t-stat 상위 3개.
"""
import json
import sys
sys.path.insert(0, '/home/user/bitback-signal/research/agent_winrate')
import numpy as np
import pandas as pd
import wrlib as W

OUTD = '/home/user/bitback-signal/results/agent_winrate'
r = pd.read_csv(f'{OUTD}/train_grid.csv')
v = r[(r.n >= 300) & (r.npos >= 0.6 * r.ncoin)].sort_values('tstat', ascending=False)
cand = pd.concat([v.head(15), v[v.side == 'both'].head(3), v[v.side == 'short'].head(2),
                  r[(r.trig == 'R14<30') & (r.t15 == 'ema200') & (r.h4 == '-') & (r.btc == '-') & (r.vol == '-') & (r.r24 == '-')
                    & (r.side == 'both') & (r.exit == '청산9.5%/30일')]]).drop_duplicates()

a = W.load_all()


def mask_of(c, a):
    s = a
    m = {'R14<25': s.s_rsi14 < 25, 'R14<30': s.s_rsi14 < 30, 'R14<35': s.s_rsi14 < 35, 'R2<5': s.s_rsi2 < 5}[c['trig']].to_numpy().copy()
    if c['t15'] == 'ema200': m &= (s.s_dema200 > 0).to_numpy()
    if c['h4'] == 'h4>ema200': m &= (s.s_h4_dema200 > 0).to_numpy()
    if c['h4'] == 'h4>ema200+5%': m &= (s.s_h4_dema200 > 0.05).to_numpy()
    if c['btc'] == 'btc4h>ema200': m &= (s.s_btc_h4_dema200 > 0).to_numpy()
    if c['btc'] == 'btc4h>ema200+5%': m &= (s.s_btc_h4_dema200 > 0.05).to_numpy()
    if c['vol'].startswith('liqσ>=2.5'): m &= (s.liq_sig >= 2.5).to_numpy()
    if c['vol'].startswith('liqσ<=2.0'): m &= (s.liq_sig <= 2.0).to_numpy()
    if c['r24'] == 'r24>-8%': m &= (s.s_r24h > -0.08).to_numpy()
    if c['r24'] == 'r24<-5%': m &= (s.s_r24h < -0.05).to_numpy()
    if c['side'] == 'long': m &= (s.side == 1).to_numpy()
    if c['side'] == 'short': m &= (s.side == -1).to_numpy()
    return m


EXITS = {'청산9.5%/30일': (2, 7, None), '청산9.5%/24h': (2, 7, 2), '청산9.5%/3일': (2, 7, 3), '손절6%/30일': (2, 4, None),
         '손절6%/24h': (2, 4, 2), '손절6%/3일': (2, 4, 3), '손절4%/30일': (2, 2, None), '손절4%/24h': (2, 2, 2), '손절4%/3일': (2, 2, 3)}


def run(c, p, tp=None):
    ex = EXITS[c['exit']]
    if tp is not None:
        ex = (tp,) + ex[1:]
    pm = W.period_mask(a, p)
    sub = a[pm].reset_index(drop=True)
    return W.trades(sub, mask_of(c, sub), W.outcome(sub, *ex))


def tstat(t):
    m = t.m.to_numpy()
    return m.mean() / m.std(ddof=1) * np.sqrt(len(m)) if len(m) > 2 else np.nan


if __name__ == '__main__':
    rows = []
    for k, (_, c) in enumerate(cand.iterrows()):
        out = dict(id=k, **{x: c[x] for x in ['trig', 't15', 'h4', 'btc', 'vol', 'r24', 'side', 'exit']})
        for p in ['train', 'val']:
            t = run(c, p)
            s = W.summ(t)
            for kk in ['n', 'win', 'liq', 'avg', 'pf', 'npos', 'ncoin', 'acct', 'mdd']:
                out[f'{p}_{kk}'] = s.get(kk)
            out[f'{p}_t'] = tstat(t)
        rows.append(out)
    res = pd.DataFrame(rows)
    res.to_csv(f'{OUTD}/val_candidates.csv', index=False)
    pd.set_option('display.width', 300); pd.set_option('display.max_columns', 40)
    print(res.round(4).to_string(index=False))
    ok = res[(res.val_n >= 200) & (res.val_avg > 0) & (res.val_npos >= 0.5 * res.val_ncoin)].sort_values('val_t', ascending=False).head(3)
    print('\nselected for final:', ok.id.tolist())
    json.dump([cand.iloc[i][['trig', 't15', 'h4', 'btc', 'vol', 'r24', 'side', 'exit']].to_dict() for i in ok.id], open(f'{OUTD}/final_selected.json', 'w'), ensure_ascii=False, indent=1)
