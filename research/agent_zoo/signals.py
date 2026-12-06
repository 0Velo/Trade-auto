"""agent_zoo: 고전 지표 계열 신호 카탈로그.

모든 신호는 마감된 TF 봉 i 의 값만 사용 → 진입은 i+1 봉 시가 (= 15분봉 index, 시각 t_i + TF).
각 변형(variant)은 (long_bool, short_bool) 를 돌려줌. 레짐 플래그(비트0=BTC 4h EMA200 방향 일치, 비트1=코인 4h EMA200 방향 일치)는 신호 봉 마감 시각 기준.
출력: SIG/{tf}.pkl = {variant: DataFrame(coin, e15, side, flags)}
"""
import glob
import os
import pickle
import sys
from multiprocessing import Pool

import numba as nb
import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/scripts')
from engine import atr, ema, rsi  # noqa: E402

DATA = '/home/user/bitback-signal/data'
SIG = '/tmp/claude-0/s/731068033141/scratchpad/zoo/sig'
TFH = {'15m': 0.25, '1h': 1.0, '4h': 4.0}


def ld(sym, tf):
    return pd.read_csv(f'{DATA}/{sym}_{tf}.csv.gz', index_col=0, parse_dates=True).astype(float)


def xup(a, b):
    return (a > b) & (a.shift() <= b.shift())


def xdn(a, b):
    return (a < b) & (a.shift() >= b.shift())


def first(cond):
    return cond & ~cond.shift(fill_value=False)


@nb.njit(cache=True)
def _supertrend(h, l, c, a, mult):
    n = len(c)
    d = np.zeros(n, np.int8)
    ub = np.full(n, np.nan)
    lb = np.full(n, np.nan)
    for i in range(n):
        if np.isnan(a[i]):
            continue
        hl2 = (h[i] + l[i]) / 2
        bu, bl = hl2 + mult * a[i], hl2 - mult * a[i]
        if i == 0 or np.isnan(ub[i - 1]):
            ub[i], lb[i], d[i] = bu, bl, 1
            continue
        ub[i] = bu if (bu < ub[i - 1] or c[i - 1] > ub[i - 1]) else ub[i - 1]
        lb[i] = bl if (bl > lb[i - 1] or c[i - 1] < lb[i - 1]) else lb[i - 1]
        if d[i - 1] == 1:
            d[i] = -1 if c[i] < lb[i] else 1
        else:
            d[i] = 1 if c[i] > ub[i] else -1
    return d


@nb.njit(cache=True)
def _psar(h, l, af0, afmax):
    n = len(h)
    d = np.zeros(n, np.int8)
    if n < 3:
        return d
    up = True
    sar = l[0]
    ep = h[0]
    af = af0
    d[0] = 1
    for i in range(1, n):
        sar = sar + af * (ep - sar)
        if up:
            sar = min(sar, l[i - 1], l[i - 2] if i >= 2 else l[i - 1])
            if l[i] < sar:
                up = False
                sar = ep
                ep = l[i]
                af = af0
            else:
                if h[i] > ep:
                    ep = h[i]
                    af = min(af + af0, afmax)
        else:
            sar = max(sar, h[i - 1], h[i - 2] if i >= 2 else h[i - 1])
            if h[i] > sar:
                up = True
                sar = ep
                ep = h[i]
                af = af0
            else:
                if l[i] < ep:
                    ep = l[i]
                    af = min(af + af0, afmax)
        d[i] = 1 if up else -1
    return d


@nb.njit(cache=True)
def _ha_open(o, c, hac):
    n = len(o)
    r = np.empty(n)
    r[0] = (o[0] + c[0]) / 2
    for i in range(1, n):
        r[i] = (r[i - 1] + hac[i - 1]) / 2
    return r


def variants(d, tf):
    """d: OHLCV DataFrame (TF). returns dict name -> (long Series[bool], short Series[bool])."""
    o, h, l, c, v = d.open, d.high, d.low, d.close, d.volume
    V = {}
    A14 = atr(d, 14)
    e = {n: ema(c, n) for n in (8, 9, 20, 21, 50, 55, 200)}
    # 1. MACD
    for (f, s, g) in [(12, 26, 9), (8, 21, 5)]:
        m = ema(c, f) - ema(c, s)
        sg = m.ewm(span=g, adjust=False, min_periods=g).mean()
        hist = m - sg
        V[f'macd_x_{f}_{s}'] = (xup(m, sg), xdn(m, sg))
        if f == 12:
            V['macd_xzone'] = (xup(m, sg) & (m < 0), xdn(m, sg) & (m > 0))
            V['macd_zero'] = (xup(m, 0 * m), xdn(m, 0 * m))
            V['macd_histturn'] = ((hist < 0) & (hist > hist.shift()) & (hist.shift() < hist.shift(2)),
                                  (hist > 0) & (hist < hist.shift()) & (hist.shift() > hist.shift(2)))
    # 2. Supertrend
    a10 = atr(d, 10).to_numpy()
    for mult in (2, 3, 4):
        st = pd.Series(_supertrend(h.to_numpy(), l.to_numpy(), c.to_numpy(), a10, float(mult)), index=d.index)
        ok = pd.Series(~np.isnan(a10), index=d.index) & pd.Series(~np.isnan(a10), index=d.index).shift(fill_value=False)
        V[f'supertrend_{mult}'] = ((st == 1) & (st.shift() == -1) & ok, (st == -1) & (st.shift() == 1) & ok)
    # 3. Ichimoku
    ten = (h.rolling(9).max() + l.rolling(9).min()) / 2
    kij = (h.rolling(26).max() + l.rolling(26).min()) / 2
    sa = ((ten + kij) / 2).shift(26)
    sb = ((h.rolling(52).max() + l.rolling(52).min()) / 2).shift(26)
    top, bot = np.maximum(sa, sb), np.minimum(sa, sb)
    V['ichi_cloud'] = (xup(c, top), xdn(c, bot))
    V['ichi_tk'] = (xup(ten, kij) & (c > top), xdn(ten, kij) & (c < bot))
    # 4. Stochastic / StochRSI
    k = 100 * (c - l.rolling(14).min()) / (h.rolling(14).max() - l.rolling(14).min())
    K = k.rolling(3).mean()
    D = K.rolling(3).mean()
    V['stoch'] = (xup(K, D) & (D < 20), xdn(K, D) & (D > 80))
    r = rsi(c, 14)
    sr = 100 * (r - r.rolling(14).min()) / (r.rolling(14).max() - r.rolling(14).min())
    SK = sr.rolling(3).mean()
    SD = SK.rolling(3).mean()
    V['stochrsi'] = (xup(SK, SD) & (SD < 20), xdn(SK, SD) & (SD > 80))
    V['stochrsi_10'] = (xup(SK, SD) & (SD < 10), xdn(SK, SD) & (SD > 90))
    # 5. ADX / DMI
    up_m, dn_m = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up_m > dn_m) & (up_m > 0), up_m, 0.0), index=d.index)
    ndm = pd.Series(np.where((dn_m > up_m) & (dn_m > 0), dn_m, 0.0), index=d.index)
    pdi = 100 * pdm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / A14
    ndi = 100 * ndm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / A14
    dx = 100 * (pdi - ndi).abs() / (pdi + ndi)
    adx = dx.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    for th in (20, 25):
        V[f'dmi_x_adx{th}'] = (xup(pdi, ndi) & (adx > th), xdn(pdi, ndi) & (adx > th))
    V['adx_rise25'] = (xup(adx, adx * 0 + 25) & (pdi > ndi), xup(adx, adx * 0 + 25) & (pdi < ndi))
    # 6. Keltner
    for m_ in (1.5, 2.0):
        ku, kl = e[20] + m_ * a10_s(a10, d), e[20] - m_ * a10_s(a10, d)
        V[f'kelt_brk_{m_:g}'] = (xup(c, ku), xdn(c, kl))
        V[f'kelt_rev_{m_:g}'] = (xdn(c, kl), xup(c, ku))
    # 7. PSAR
    ps = pd.Series(_psar(h.to_numpy(), l.to_numpy(), 0.02, 0.2), index=d.index)
    V['psar'] = ((ps == 1) & (ps.shift() == -1), (ps == -1) & (ps.shift() == 1))
    # 8. CCI
    tp = (h + l + c) / 3
    w = np.lib.stride_tricks.sliding_window_view(tp.to_numpy(), 20)
    md = np.full(len(tp), np.nan)
    md[19:] = np.abs(w - w.mean(axis=1, keepdims=True)).mean(axis=1)
    cci = (tp - tp.rolling(20).mean()) / (0.015 * pd.Series(md, index=d.index))
    z = cci * 0
    V['cci_rev100'] = (xup(cci, z - 100), xdn(cci, z + 100))
    V['cci_rev200'] = (xup(cci, z - 200), xdn(cci, z + 200))
    V['cci_trend100'] = (xup(cci, z + 100), xdn(cci, z - 100))
    # 9. Williams %R
    wr = -100 * (h.rolling(14).max() - c) / (h.rolling(14).max() - l.rolling(14).min())
    z = wr * 0
    V['willr_80'] = (xup(wr, z - 80), xdn(wr, z - 20))
    V['willr_95'] = (xup(wr, z - 95), xdn(wr, z - 5))
    # 10. MFI
    rmf = tp * v
    pos = rmf.where(tp > tp.shift(), 0.0).rolling(14).sum()
    neg = rmf.where(tp < tp.shift(), 0.0).rolling(14).sum()
    mfi = 100 - 100 / (1 + pos / neg.replace(0, np.nan))
    z = mfi * 0
    V['mfi_20'] = (xup(mfi, z + 20), xdn(mfi, z + 80))
    V['mfi_10'] = (xup(mfi, z + 10), xdn(mfi, z + 90))
    # 11. OBV
    obv = (np.sign(c.diff()).fillna(0) * v).cumsum()
    oe = obv.ewm(span=20, adjust=False, min_periods=20).mean()
    V['obv_trend'] = (xup(obv, oe) & (c > e[50]), xdn(obv, oe) & (c < e[50]))
    lowc = c <= c.rolling(20).min()
    highc = c >= c.rolling(20).max()
    orank = obv.rolling(20).rank(pct=True)
    V['obv_div'] = (first(lowc & (orank > 0.5)), first(highc & (orank < 0.5)))
    # 12. Heikin-Ashi
    hac = (o + h + l + c) / 4
    hao = pd.Series(_ha_open(o.to_numpy(), c.to_numpy(), hac.to_numpy()), index=d.index)
    hah, hal = pd.concat([h, hao, hac], axis=1).max(axis=1), pd.concat([l, hao, hac], axis=1).min(axis=1)
    g = hac > hao
    V['ha_flip'] = (g & ~g.shift(fill_value=True), ~g & g.shift(fill_value=False))
    red2 = (~g.shift(fill_value=True)) & (~g.shift(2, fill_value=True))
    grn2 = g.shift(fill_value=False) & g.shift(2, fill_value=False)
    V['ha_strong'] = (g & red2 & (hal >= hao - 1e-12), ~g & grn2 & (hah <= hao + 1e-12))
    # 13. EMA crossovers / triple
    for a_, b_ in [(9, 21), (20, 50), (50, 200)]:
        V[f'ema_x_{a_}_{b_}'] = (xup(e[a_], e[b_]), xdn(e[a_], e[b_]))
    al = (e[8] > e[21]) & (e[21] > e[55])
    ad = (e[8] < e[21]) & (e[21] < e[55])
    V['tema_align'] = (first(al), first(ad))
    # 14. rolling 1-day VWAP deviation (in ATR)
    nday = int(round(24 / TFH[tf]))
    vw = (tp * v).rolling(nday).sum() / v.rolling(nday).sum()
    dev = (c - vw) / A14
    z = dev * 0
    for kk in (2, 3):
        V[f'vwap_rev{kk}'] = (xdn(dev, z - kk), xup(dev, z + kk))
    # 15. NR7 / NR4 / inside bar breakout
    rng = h - l
    nr7 = (rng <= rng.rolling(7).min()).shift(fill_value=False)
    nr4 = (rng <= rng.rolling(4).min()).shift(fill_value=False)
    ib = ((h < h.shift()) & (l > l.shift())).shift(fill_value=False)
    for nm, cond in [('nr7', nr7), ('nr4', nr4), ('inside', ib)]:
        V[f'{nm}_brk'] = (cond & (c > h.shift()), cond & (c < l.shift()))
    # 16. Bollinger squeeze breakout
    mid, sd = c.rolling(20).mean(), c.rolling(20).std(ddof=0)
    bu, bl = mid + 2 * sd, mid - 2 * sd
    bwr = (4 * sd / mid).rolling(120).rank(pct=True)
    for q in (0.1, 0.2):
        sq = bwr.shift().rolling(5).min() < q
        V[f'bbsq_{int(q * 100)}'] = (sq & xup(c, bu), sq & xdn(c, bl))
    # 17. Opening range breakout (UTC day)
    day = d.index.floor('1D')
    hrs = (d.index - day) / pd.Timedelta('1h')
    for orh in (1, 4):
        if orh < TFH[tf]:
            continue
        in_or = pd.Series(hrs + TFH[tf] <= orh, index=d.index)
        orhi = h.where(in_or).groupby(day).transform('max')
        orlo = l.where(in_or).groupby(day).transform('min')
        after = ~in_or
        bl_ = after & (c > orhi)
        bs_ = after & (c < orlo)
        cl = bl_.groupby(day).cumsum()
        cs = bs_.groupby(day).cumsum()
        if not (orh == 4 and tf == '15m' and False):
            V[f'orb_{orh}h'] = (bl_ & (cl == 1), bs_ & (cs == 1))
    # 18. Large candle continuation / reversal
    body = c - o
    for kk in (2, 3):
        big_g, big_r = body > kk * A14.shift(), body < -kk * A14.shift()
        V[f'bigc_cont{kk}'] = (big_g, big_r)
        V[f'bigc_rev{kk}'] = (big_r, big_g)
    # 19. 3-bar reversal / engulfing
    red, grn = c < o, c > o
    V['rev3bar'] = (red.shift(2, fill_value=False) & red.shift(fill_value=False) & (l.shift() < l.shift(2)) & grn & (c > h.shift()),
                    grn.shift(2, fill_value=False) & grn.shift(fill_value=False) & (h.shift() > h.shift(2)) & red & (c < l.shift()))
    V['engulf'] = (red.shift(fill_value=False) & grn & (o <= c.shift()) & (c >= o.shift()) & (c < e[20]),
                   grn.shift(fill_value=False) & red & (o >= c.shift()) & (c <= o.shift()) & (c > e[20]))
    # 20. Grid / DCA (fixed rules)
    for gp in (0.02, 0.05):
        lv = np.floor(np.log(c) / np.log(1 + gp))
        V[f'grid_{int(gp * 100)}'] = (lv < lv.shift(), lv > lv.shift())
    hi1, lo1 = h.rolling(nday).max(), l.rolling(nday).min()
    for x in (0.05, 0.10):
        V[f'dip_{int(x * 100)}'] = (xdn(c / hi1, c * 0 + 1 - x), xup(c / lo1, c * 0 + 1 + x))
    # 0. baseline: one entry per UTC day at 00:00 open (signal = last bar of previous day)
    lastbar = pd.Series(hrs + TFH[tf] >= 24 - 1e-9, index=d.index)
    V['base_daily'] = (lastbar, lastbar)
    # common warmup guard
    ok = e[200].notna() & A14.notna()
    return {k: (a.fillna(False).astype(bool) & ok, b.fillna(False).astype(bool) & ok) for k, (a, b) in V.items()}


def a10_s(a10, d):
    return pd.Series(a10, index=d.index)


def regime(sym):
    """4h close>EMA200 series by close time."""
    d = ld(sym, '4h')
    e2 = ema(d.close, 200)
    ct = (d.index + pd.Timedelta(hours=4)).values.astype('datetime64[m]').astype(np.int64)
    up = (d.close > e2).to_numpy()
    dn = (d.close < e2).to_numpy()
    return ct, up, dn


def asof(ct, val, q):
    j = np.searchsorted(ct, q, side='right') - 1
    out = np.zeros(len(q), bool)
    m = j >= 0
    out[m] = val[j[m]]
    return out


def per_coin(args):
    ci, sym = args
    t15 = pd.read_csv(f'{DATA}/{sym}_15m.csv.gz', usecols=[0]).iloc[:, 0]
    t15 = pd.to_datetime(t15, utc=True).values.astype('datetime64[m]').astype(np.int64)
    bct, bup, bdn = regime('BTCUSDT')
    cct, cup, cdn = regime(sym)
    out = {}
    for tf in ('15m', '1h', '4h'):
        d = ld(sym, tf)[['open', 'high', 'low', 'close', 'volume']]
        V = variants(d, tf)
        ctime = (d.index + pd.Timedelta(hours=TFH[tf])).values.astype('datetime64[m]').astype(np.int64)
        e15 = np.searchsorted(t15, ctime)
        valid = (e15 < len(t15))
        valid[valid] &= t15[e15[valid]] == ctime[valid]
        flL = asof(bct, bup, ctime).astype(np.uint8) | (asof(cct, cup, ctime).astype(np.uint8) << 1)
        flS = asof(bct, bdn, ctime).astype(np.uint8) | (asof(cct, cdn, ctime).astype(np.uint8) << 1)
        for name, (ls, ss) in V.items():
            ls, ss = ls.to_numpy() & valid, ss.to_numpy() & valid
            il, is_ = np.nonzero(ls)[0], np.nonzero(ss)[0]
            e = np.concatenate([e15[il], e15[is_]]).astype(np.int32)
            sd = np.concatenate([np.ones(len(il), np.int8), -np.ones(len(is_), np.int8)])
            fl = np.concatenate([flL[il], flS[is_]])
            o_ = np.lexsort((sd, e))
            out[(tf, name)] = (np.full(len(e), ci, np.int16), e[o_], sd[o_], fl[o_])
    return ci, sym, out


def coins():
    return sorted(os.path.basename(p).replace('_15m.csv.gz', '') for p in glob.glob(f'{DATA}/*USDT_15m.csv.gz'))


if __name__ == '__main__':
    os.makedirs(SIG, exist_ok=True)
    syms = coins()
    acc = {}
    with Pool(2) as p:
        for ci, sym, out in p.imap_unordered(per_coin, list(enumerate(syms))):
            for k, v in out.items():
                acc.setdefault(k, []).append(v)
            print(sym, flush=True)
    res = {}
    for k, lst in acc.items():
        lst.sort(key=lambda x: x[0][0] if len(x[0]) else 0)
        res[k] = tuple(np.concatenate([x[i] for x in lst]) for i in range(4))
    with open(f'{SIG}/all.pkl', 'wb') as f:
        pickle.dump({'coins': syms, 'sig': res}, f)
    print('variants', len({k[1] for k in res}), 'keys', len(res))
