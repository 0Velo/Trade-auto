"""agent_winrate 공용: 후보 테이블 로드, 설정 → 거래 목록 → 통계."""
import glob
import os

import numba as nb
import numpy as np
import pandas as pd

D = '/tmp/claude-0/s/731068033141/scratchpad/wr'
TPS = [0.005, 0.007, 0.010]
ADV = [0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.095]
CK = [16, 48, 96, 288, 672, 2880]
TRAIN8 = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']
PERIODS = {'train': ('2021-03-01', '2024-01-01'), 'val': ('2024-01-01', '2025-07-01'), 'final': ('2025-07-01', '2027-01-01')}
COST, FUND15 = 0.0014, 0.0000125 * 0.25


def load_all():
    ps = []
    for p in sorted(glob.glob(f'{D}/*.pkl')):
        x = pd.read_pickle(p)
        x['coin'] = os.path.basename(p).replace('USDT.pkl', '')
        ps.append(x)
    a = pd.concat(ps, ignore_index=True)
    a['coin'] = a.coin.astype('category')
    a['cid'] = a.coin.cat.codes.astype(np.int32)
    a['t'] = pd.to_datetime(a.t, utc=True)
    s = a.side.to_numpy().astype(np.float32)
    # 방향 맞춘 특징 (롱 기준으로 통일: 값이 클수록 '추세 방향'·'상승')
    for k in ['dema200', 'dema50', 'e50gt200', 'r1h', 'r4h', 'r24h', 'r7d', 'bbz', 'h1_dema200', 'h4_dema200', 'h4_dema50',
              'h4_e50gt200', 'h4_r24h', 'h1_dema50', 'btc_r24h', 'btc_r4h', 'btc_dema200', 'btc_h4_dema200', 'btc_h4_dema50',
              'btc_h4_e50gt200']:
        a['s_' + k] = a[k] * s
    for k in ['rsi14', 'rsi2', 'h1_rsi14', 'h4_rsi14', 'btc_rsi14']:
        a['s_' + k] = np.where(s > 0, a[k], 100 - a[k])   # 롱 기준 RSI (낮을수록 과매도)
    a['liq_sig'] = 0.095 / a.dsig
    return a


@nb.njit(cache=True)
def _greedy(cid, i, exitbar, mask):
    take = np.zeros(len(i), np.bool_)
    cur = -1
    nxt = -1
    for j in range(len(i)):
        if not mask[j]:
            continue
        if cid[j] != cur:
            cur = cid[j]
            nxt = -1
        if i[j] >= nxt:
            take[j] = True
            nxt = exitbar[j] + 1
    return take


def outcome(a, tp=2, stop=7, tN=None):
    """각 행을 그 설정으로 진입했을 때의 (증거금 수익, 보유 봉수, 사유). 사유 0=익절 1=청산 2=봇손절 3=시간."""
    INF = 10**9
    kt = a[f'ktp{tp}'].to_numpy()
    kt = np.where(kt < 0, INF, kt)
    ks = a[f'kad{stop}'].to_numpy()
    ks = np.where(ks < 0, INF, ks)
    kend = a.kend.to_numpy()
    if tN is None:
        kN = np.full(len(a), INF)
        ckv = np.zeros(len(a), np.float32)
    else:
        kN = np.full(len(a), CK[tN] - 1)
        ckv = a[f'ck{tN}'].to_numpy()
    is_s = (ks <= kt) & (ks <= kN) & (ks < INF)
    is_t = ~is_s & (kt < INF) & (kt <= kN)
    is_n = ~is_s & ~is_t & (kN <= kend)
    gross = np.where(is_s, a[f'fad{stop}'].to_numpy(), np.where(is_t, TPS[tp], np.where(is_n, ckv, a.rend.to_numpy())))
    k = np.where(is_s, ks, np.where(is_t, kt, np.where(is_n, kN, kend)))
    m = 10 * (gross - COST - FUND15 * (k + 1))
    liq = is_s & ((stop == 7) | (gross <= -0.095))
    m = np.where(liq, -1.0, np.maximum(m, -1.0))
    reason = np.where(is_s, np.where(liq, 1, 2), np.where(is_t, 0, 3))
    return m, k + 1, reason


def trades(a, mask, out):
    m, bars, reason = out
    i = a.i.to_numpy()
    take = _greedy(a.cid.to_numpy(), i, i + bars, mask)   # 청산 봉 = (i+1)+(bars-1)
    t = a.loc[take, ['coin', 't', 'side']].copy()
    t['m'] = m[take]
    t['bars'] = bars[take]
    t['reason'] = reason[take]
    t['exit_t'] = t.t + pd.to_timedelta((t.bars + 1) * 15, unit='min')
    return t


def summ(t):
    if len(t) == 0:
        return dict(n=0, win=np.nan, liq=0, avg=np.nan, pf=np.nan, coins_pos='0/0', acct=np.nan, mdd=np.nan, hold_h=np.nan)
    t = t.sort_values('exit_t')
    m = t.m.to_numpy()
    eq = np.cumprod(1 + 0.05 * m)
    g, l = m[m > 0].sum(), -m[m < 0].sum()
    pc = t.groupby('coin', observed=True).m.sum()
    return dict(n=len(m), win=float((m > 0).mean()), liq=int((t.reason == 1).sum()), stp=int((t.reason == 2).sum()),
                tout=int((t.reason == 3).sum()), avg=float(m.mean()), pf=float(g / l) if l > 0 else np.inf,
                coins_pos=f'{(pc > 0).sum()}/{len(pc)}', npos=int((pc > 0).sum()), ncoin=len(pc),
                acct=float(eq[-1] - 1), mdd=float((1 - eq / np.maximum.accumulate(eq)).max()),
                hold_h=float(t.bars.mean() * 0.25))


def period_mask(a, p):
    s, e = PERIODS[p]
    t = a.t
    return ((t >= pd.Timestamp(s, tz='UTC')) & (t < pd.Timestamp(e, tz='UTC'))).to_numpy()
