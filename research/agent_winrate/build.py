"""agent_winrate: 15m 후보 봉별 특징량 + (TP/역행레벨/시간청산) 결과를 미리 계산해 저장.

신호 봉 i (마감) → 진입 i+1 시가. 결과는 진입 봉(오프셋 0)부터 스캔.
한 봉에서 TP 와 역행레벨 둘 다 닿으면 역행(손절/청산) 우선 — 검색 단계에서 k_adv <= k_tp 로 처리.
상위 타임프레임/BTC 특징은 '마감 시각' 기준으로 15m 봉 마감 시각에 asof 정렬 (미래 데이터 없음).
"""
import glob
import os
import sys

import numba as nb
import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/scripts')
from engine import atr, ema, load, rsi  # noqa: E402

OUT = '/tmp/claude-0/s/731068033141/scratchpad/wr'
TPS = np.array([0.005, 0.007, 0.010])
ADV = np.array([0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.095])
CK = np.array([16, 48, 96, 288, 672, 2880])   # 4h 12h 24h 3d 7d 30d (15m 봉 수)
H = 2880


@nb.njit(cache=True)
def outcomes(o, h, l, c, idxs, side):
    m = len(idxs)
    n = len(o)
    ktp = np.full((m, 3), -1, np.int32)
    kad = np.full((m, 8), -1, np.int32)
    fad = np.full((m, 8), np.nan, np.float32)    # 역행 레벨 체결 시 gross 수익 (갭 반영)
    ck = np.full((m, 6), np.nan, np.float32)     # 시간청산 체크포인트 종가 gross 수익
    kend = np.full(m, -1, np.int32)              # 스캔 끝난 오프셋 (데이터 끝/30일)
    rend = np.full(m, np.nan, np.float32)
    for j in range(m):
        e = idxs[j] + 1
        if e >= n:
            continue
        en = o[e]
        last = min(n - 1, e + H - 1)
        done = False
        for k in range(0, last - e + 1):
            b = e + k
            if side == 1:
                adv = (en - l[b]) / en
                fav = (h[b] - en) / en
            else:
                adv = (h[b] - en) / en
                fav = (en - l[b]) / en
            for q in range(8):
                if kad[j, q] < 0 and adv >= ADV_[q]:
                    kad[j, q] = k
                    stop = -ADV_[q]
                    if k > 0:
                        og = side * (o[b] - en) / en
                        if og < stop:
                            stop = og
                    fad[j, q] = stop
            for q in range(3):
                if ktp[j, q] < 0 and fav >= TPS_[q]:
                    ktp[j, q] = k
            for q in range(6):
                if k == CK_[q] - 1:
                    ck[j, q] = side * (c[b] - en) / en
            if ktp[j, 2] >= 0 or kad[j, 7] >= 0:
                kend[j] = k
                rend[j] = side * (c[b] - en) / en
                done = True
                break
        if not done:
            kend[j] = last - e
            rend[j] = side * (c[last] - en) / en
    return ktp, kad, fad, ck, kend, rend


TPS_ = TPS
ADV_ = ADV
CK_ = CK


def htf(sym, tf, hours, idx15_close):
    d = load(sym, tf)
    c = d.close
    f = pd.DataFrame(index=d.index + pd.Timedelta(hours=hours))   # 마감 시각
    f['rsi14'] = rsi(c, 14).values
    e200, e50 = ema(c, 200), ema(c, 50)
    f['dema200'] = (c / e200 - 1).values
    f['dema50'] = (c / e50 - 1).values
    f['e50gt200'] = np.sign(e50 - e200).values
    f['atrpct'] = (atr(d, 14) / c).values
    f['r24h'] = (c / c.shift(int(24 / hours)) - 1).values
    return f.reindex(idx15_close, method='ffill')


def feats15(d):
    c, v = d.close, d.volume
    f = pd.DataFrame(index=d.index)
    f['rsi14'] = rsi(c, 14)
    f['rsi2'] = rsi(c, 2)
    e200, e50 = ema(c, 200), ema(c, 50)
    f['dema200'] = c / e200 - 1
    f['dema50'] = c / e50 - 1
    f['e50gt200'] = np.sign(e50 - e200)
    a = atr(d, 14)
    f['atrpct'] = a / c
    f['atrrank'] = f.atrpct.rolling(500, min_periods=200).rank(pct=True)
    lr = np.log(c).diff()
    f['dsig'] = lr.rolling(672, min_periods=300).std() * np.sqrt(96)
    f['dsig1'] = lr.rolling(96, min_periods=60).std() * np.sqrt(96)
    for nm, k in [('r1h', 4), ('r4h', 16), ('r24h', 96), ('r7d', 672)]:
        f[nm] = c / c.shift(k) - 1
    f['volr'] = v / v.rolling(96, min_periods=60).mean()
    mid, sd = c.rolling(20).mean(), c.rolling(20).std(ddof=0)
    f['bbz'] = (c - mid) / sd
    f['hi24'] = c / d.high.rolling(96).max() - 1
    f['lo24'] = c / d.low.rolling(96).min() - 1
    f['hour'] = d.index.hour + d.index.minute / 60
    f['wd'] = d.index.weekday
    f['age'] = np.arange(len(d)) / 96.0
    return f


def main():
    syms = sorted(os.path.basename(p).replace('_4h.csv.gz', '') for p in glob.glob('/home/user/bitback-signal/data/*USDT_4h.csv.gz'))
    b15 = load('BTCUSDT', '15m')
    btc_close_t = b15.index + pd.Timedelta(minutes=15)
    bf = feats15(b15)
    bfe = pd.DataFrame({'btc_r24h': bf.r24h.values, 'btc_r4h': bf.r4h.values, 'btc_dsig': bf.dsig.values,
                        'btc_dema200': bf.dema200.values, 'btc_rsi14': bf.rsi14.values}, index=btc_close_t)
    b4 = htf('BTCUSDT', '4h', 4, btc_close_t)
    bfe['btc_h4_dema200'] = b4.dema200.values
    bfe['btc_h4_dema50'] = b4.dema50.values
    bfe['btc_h4_e50gt200'] = b4.e50gt200.values
    for s in syms:
        d = load(s, '15m')
        tclose = d.index + pd.Timedelta(minutes=15)
        f = feats15(d)
        h1 = htf(s, '1h', 1, tclose)
        h4 = htf(s, '4h', 4, tclose)
        for k in ['rsi14', 'dema200', 'dema50', 'e50gt200', 'atrpct']:
            f['h1_' + k] = h1[k].values
            f['h4_' + k] = h4[k].values
        f['h4_r24h'] = h4['r24h'].values
        bb = bfe.reindex(tclose, method='ffill')
        for k in bb.columns:
            f[k] = bb[k].values
        o, hh, ll, cc = (d[k].to_numpy() for k in ('open', 'high', 'low', 'close'))
        keep_l = ((f.rsi14 <= 35) | (f.rsi2 <= 5)).to_numpy() & f.dema200.notna().to_numpy()
        keep_s = ((f.rsi14 >= 65) | (f.rsi2 >= 95)).to_numpy() & f.dema200.notna().to_numpy()
        keep_l[-1] = keep_s[-1] = False
        parts = []
        for side, keep in ((1, keep_l), (-1, keep_s)):
            ix = np.nonzero(keep)[0]
            ktp, kad, fad, ck, kend, rend = outcomes(o, hh, ll, cc, ix.astype(np.int64), side)
            p = f.iloc[ix].astype('float32').reset_index(drop=True)
            p['i'] = ix
            p['side'] = side
            p['t'] = d.index[ix].values
            for q in range(3):
                p[f'ktp{q}'] = ktp[:, q]
            for q in range(8):
                p[f'kad{q}'] = kad[:, q]
                p[f'fad{q}'] = fad[:, q]
            for q in range(6):
                p[f'ck{q}'] = ck[:, q]
            p['kend'] = kend
            p['rend'] = rend
            parts.append(p)
        p = pd.concat(parts).sort_values(['i', 'side']).reset_index(drop=True)
        p.to_pickle(f'{OUT}/{s}.pkl')
        print(s, len(d), len(p), flush=True)


if __name__ == '__main__':
    main()
