"""거래량 돌파 신호 전부 + 신호별 거래 결과(15분 경로) + 순위용 특징값.

신호 (4h 봉 i 마감 기준, 봇 vbrk 와 동일):
  long : close_i > max(high_{i-20..i-1}) & vol_i > 1.5*mean(vol_{i-20..i-1}) & BTC close_i > SMA300(BTC 4h close, i 포함)
  short: close_i < min(low_{i-20..i-1})  & 같은 거래량 조건 & BTC close_i < SMA300
  코인 4h 마감봉 >= 210개 (봇 조건), 스팟 24h 거래대금 >= 1M USDT (선물 5M 대용)
진입: 봉 i+1 시가 (= 15분 index 16(i+1) 시가). 비용 0.07%/편도, 펀딩 0.01%/8h.
청산 (봇 PosExits, 증거금% → 가격%): 손절 -7%, 트레일 시작 +1.5% (최고 수익 기준), 트레일 폭 0.5%p (진입가 기준),
  최대 보유 336h, 강제청산 -9.5% (시가 갭으로만 도달 가능). 15분봉, cons=1: 같은 봉에서 최고점 갱신 후 저가가
  새 트레일선 아래면 새 트레일선에서 청산 (보수적).
"""
import numba as nb
import numpy as np
import pandas as pd

PANEL = '/home/user/bitback-signal/research/agent_rank/cache/panel.npz'
COST, FUND15, LIQ, LEV = 0.0007, 0.0001 / 32, 0.095, 10.0
SL, TA, TD, MAXH15 = 0.07, 0.015, 0.005, 336 * 4


def load():
    z = np.load(PANEL)
    return z['p15'], z['b4'], list(z['coins'])


@nb.njit(cache=True)
def sim_one(o, h, l, c, e, side, cons, maxh15):
    """15분 index e 시가 진입. 반환 (청산 index(그 봉 끝 = 다음 봉 시작 시점 → x 는 실현 시각 index), 가격수익 g, 이유, 15분봉 수)
    이유 0 손절 2 트레일 4 시간 5 강제청산 6 데이터끝"""
    n = len(o)
    px0 = o[e]
    stop_r = -SL          # 수익률 기준 바닥
    peak = 0.0
    k = e
    while True:
        if k >= n or np.isnan(o[k]):
            k -= 1
            return k + 1, side * (c[k] - px0) / px0, 6, k + 1 - e
        if k - e >= maxh15:
            return k, side * (o[k] - px0) / px0, 4, k - e
        ro = side * (o[k] - px0) / px0
        if side > 0:
            rlo = (l[k] - px0) / px0
            rhi = (h[k] - px0) / px0
            rcl = (c[k] - px0) / px0
            bad_close = c[k] < o[k]
        else:
            rlo = (px0 - h[k]) / px0
            rhi = (px0 - l[k]) / px0
            rcl = (px0 - c[k]) / px0
            bad_close = c[k] > o[k]
        if ro <= -LIQ:
            return k + 1, -LIQ, 5, k + 1 - e
        if rlo <= stop_r:
            g = min(stop_r, ro)
            if g <= -LIQ:
                return k + 1, -LIQ, 5, k + 1 - e
            return k + 1, g, (0 if stop_r < 0 else 2), k + 1 - e
        if rhi > peak:
            peak = rhi
        if peak >= TA and peak - TD > stop_r:
            stop_r = peak - TD
        chk = rlo if (cons == 1 or (cons == 2 and bad_close)) else rcl
        if chk <= stop_r:
            return k + 1, stop_r, (0 if stop_r < 0 else 2), k + 1 - e
        k += 1


@nb.njit(cache=True)
def sim_all(O, H, L, C, ks, es, sides, cons, maxh15):
    m = len(ks)
    out = np.empty((m, 4))
    for j in range(m):
        k = ks[j]
        x, g, r, nb_ = sim_one(O[k], H[k], L[k], C[k], es[j], sides[j], cons, maxh15)
        out[j, 0] = x; out[j, 1] = g; out[j, 2] = r; out[j, 3] = nb_
    return out


def wilder(x, n):
    out = np.full(x.shape, np.nan)
    for r in range(x.shape[0]):
        v, cnt = np.nan, 0
        for j in range(x.shape[1]):
            xv = x[r, j]
            if np.isnan(xv):
                v, cnt = np.nan, 0
                continue
            cnt += 1
            v = xv if np.isnan(v) else v + (xv - v) / n
            if cnt >= n:
                out[r, j] = v
    return out


def roll(x, n, fn):
    from numpy.lib.stride_tricks import sliding_window_view as sw
    out = np.full(x.shape, np.nan)
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        out[:, n:] = fn(sw(x, n, axis=1)[:, :-1], axis=2)   # 직전 n봉 (봉 i 제외)
    return out


def build(cons=1, minqv=1e6, maxh=336):
    p15, b4, coins = load()
    o, h, l, c, v, qv = b4
    C, M = c.shape
    bi = coins.index('BTC')
    hh = roll(h, 20, np.max)
    ll = roll(l, 20, np.min)
    va = roll(v, 20, np.mean)
    bc = c[bi]
    sma = pd.Series(bc).rolling(300).mean().to_numpy()
    reg = np.where(np.isnan(sma), 0, np.where(bc > sma, 1, -1))
    hist = np.cumsum(np.isfinite(c), axis=1)
    qv24 = pd.DataFrame(qv.T).rolling(6).sum().to_numpy().T
    qv7 = pd.DataFrame(qv.T).rolling(42).sum().to_numpy().T / 7
    pc = np.concatenate([np.full((C, 1), np.nan), c[:, :-1]], 1)
    tr = np.fmax(h - l, np.fmax(np.abs(h - pc), np.abs(l - pc)))
    atr = wilder(tr, 14)
    with np.errstate(all='ignore'):
        vok = v > 1.5 * va
        up = (c > hh) & vok & (reg[None, :] > 0)
        dn = (c < ll) & vok & (reg[None, :] < 0)
        ok = (hist >= 210) & (qv24 >= minqv) & np.isfinite(atr)
    up &= ok
    dn &= ok
    up[:, -1] = dn[:, -1] = False
    ks, ii = np.nonzero(up | dn)
    side = np.where(up[ks, ii], 1, -1)
    es = (ii + 1) * 16
    keep = ~np.isnan(p15[0][ks, es])
    ks, ii, side, es = ks[keep], ii[keep], side[keep], es[keep]
    res = sim_all(p15[0], p15[1], p15[2], p15[3], ks, es, side.astype(np.float64), cons, maxh * 4)
    g = res[:, 1]
    hold_h = res[:, 3] / 4
    m = np.where(res[:, 2] == 5, -1.0, np.maximum(LEV * (g - 2 * COST - FUND15 * res[:, 3]), -1.0))
    s = side
    with np.errstate(all='ignore'):
        lvl = np.where(s > 0, hh[ks, ii], ll[ks, ii])
        cc = c[ks, ii]
        c6 = c[ks, ii - 6]; c42 = c[ks, ii - 42]
        f = pd.DataFrame(dict(
            coin=ks, bar=ii, side=s, e15=es, x15=res[:, 0].astype(int), g=g, m=m, reason=res[:, 2].astype(int), hold_h=hold_h,
            qv24=qv24[ks, ii],
            vr=v[ks, ii] / va[ks, ii],
            brk_atr=s * (cc - lvl) / atr[ks, ii],
            brk_pct=s * (cc / lvl - 1),
            atrp=atr[ks, ii] / cc,
            m24=s * (cc / c6 - 1),
            m7=s * (cc / c42 - 1),
            rs7=s * (cc / c42 - bc[ii] / bc[ii - 42]),
            qvs=qv24[ks, ii] / qv7[ks, ii],
            cs=s * (cc - o[ks, ii]) / (h[ks, ii] - l[ks, ii]),
            close_px=cc,
        ))
    f['crowd'] = f.groupby('bar').coin.transform('size')
    f['crowd_side'] = f.groupby(['bar', 'side']).coin.transform('size')
    t4 = pd.date_range('2021-01-01', periods=M, freq='4h', tz='UTC')
    f['time'] = t4[f.bar.to_numpy()]
    return f.sort_values(['bar', 'coin']).reset_index(drop=True), coins


if __name__ == '__main__':
    import sys
    cons = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    maxh = int(sys.argv[2]) if len(sys.argv) > 2 else 336
    f, coins = build(cons, maxh=maxh)
    f['sym'] = np.array(coins)[f.coin]
    f.to_pickle(f'/home/user/bitback-signal/research/agent_rank/cache/sig_c{cons}' + ('' if maxh == 336 else f'_h{maxh}') + '.pkl')
    print(len(f))
    for per, (a, b) in {'train': ('2021-03-01', '2024-01-01')}.items():   # 최종 구간은 여기서 보지 않음
        x = f[(f.time >= a) & (f.time < b)]
        print(per, len(x), 'avg m', round(x.m.mean(), 4), 'win', round((x.m > 0).mean(), 3), 'liq', (x.reason == 5).sum(), 'crowd>=5 frac', round((x.crowd >= 5).mean(), 2))
