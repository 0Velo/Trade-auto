"""후보 설정 → 기간별 거래 (코인당 1개 greedy) / 전체 신호 행 (계좌 시뮬용)."""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
sys.path.insert(0, '/home/user/bitback-signal/research/agent_freq')
from lib import PERIODS, i15  # noqa: E402
from screen import C, SMA, greedy, trig_mask  # noqa: E402

_cache = {}
TRAIN8 = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']


def rows(tf, side):
    k = (tf, side)
    if k not in _cache:
        _cache[k] = pd.read_pickle(f'{C}/c_{tf}_{side}.pkl')
    return _cache[k]


def nn(v):
    return v is None or (isinstance(v, float) and np.isnan(v))


def sel(cfg, period):
    df = rows(cfg['tf'], cfg['side'])
    t0, t1 = i15(PERIODS[period][0]), i15(PERIODS[period][1])
    df = df[(df.e >= t0) & (df.e < t1)]
    with np.errstate(invalid='ignore'):
        m = trig_mask(df, cfg['trig'], cfg['L'])
        m = np.array(m, dtype=bool)
        if cfg['trend'] == 'ema200':
            m = m & df.tr.to_numpy()
        if not nn(cfg['cg']):
            m = m & (df.cg.to_numpy() >= cfg['cg'])
        if not nn(cfg['bg']):
            m = m & (df[SMA[cfg['tf']]].to_numpy().astype(bool) if cfg['bg'] == 'sma' else df.bg.to_numpy() >= float(cfg['bg']))
        if not nn(cfg['dv']):
            m = m & (df.dv.to_numpy() >= cfg['dv'])
        if not nn(cfg['r24']):
            m = m & (df.r24.to_numpy() > cfg['r24'])
    return df[m]


def all_rows(cfg, period, sid=0):
    d = sel(cfg, period)
    xi = int(cfg['xi'])
    return pd.DataFrame(dict(ci=d.ci.to_numpy(), e=d.e.to_numpy(), x=d[f'x{xi}'].to_numpy(), side=cfg['side'],
                             m=d[f'm{xi}'].to_numpy().astype(float), r=d[f'why{xi}'].to_numpy(), q=d.q.to_numpy(), sid=sid))


def trades(cfg, period):
    a = all_rows(cfg, period)
    tk = greedy(a.ci.to_numpy(), a.e.to_numpy(), a.x.to_numpy(), np.ones(len(a), bool))
    return a[tk]


def tstat(t, coins=None):
    m = t.m.to_numpy()
    n = len(m)
    if n < 3:
        return dict(n=n)
    pc = t.groupby('ci').m.agg(['sum', 'size'])
    pc = pc[pc['size'] >= 3]
    return dict(n=n, win=round(float((m > 0).mean()), 3), avg=round(float(m.mean()), 4),
                t=round(float(m.mean() / (m.std(ddof=1) / np.sqrt(n))), 2), liq=int((t.r == 4).sum()),
                cpos=f'{int((pc["sum"] > 0).sum())}/{len(pc)}', days=len(np.unique((t.e + 36) // 96)))


def label(c):
    s = 'L' if c['side'] > 0 else 'S'
    return f"{s}|{c['tf']}|{c['trig']}{c['L']:g}|{c['trend']}|cg={c['cg']}|bg={c['bg']}|dv={c['dv']}|r24={c['r24']}|x{int(c['xi'])}"


LONG_B = dict(tf='15m', side=1, trig='rsi14', L=25, trend='none', cg=5, bg=5, dv=4.75, r24=-8, xi=0)
