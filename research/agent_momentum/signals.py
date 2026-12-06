"""신호 생성 (모두 마감된 봉 기준, 진입은 다음 1h 봉 시가).
XS  : 단면 모멘텀 — 일봉 마감 때 코인별 과거 L일 수익률(또는 변동성 조정) 순위, 상위 K 롱 / 하위 K 숏, R일마다 리밸런스
TSM : 시계열 모멘텀 — 코인별 과거 L일 수익률 z = r/(일변동성·√L) > θ 롱, < -θ 숏. 부호가 뒤집히면 신호청산
BRK : 돌파 + 거래량 — 종가 > 직전 N봉 최고가 & 거래량 > vm × 직전 20봉 평균 (숏 대칭), 추세/BTC 국면 필터
"""
import numpy as np

from core import hold_1h, resample, to_1h


class Ctx:
    def __init__(self, arr, coins):
        self.arr, self.coins = arr, coins
        self.N = arr.shape[2]
        self.bi = coins.index('BTC')
        self.tf = {1: arr, 4: resample(arr, 4), 24: resample(arr, 24)}
        D = self.tf[24]
        lr = np.log(D[3][:, 1:] / D[3][:, :-1])
        lr = np.concatenate([np.full((lr.shape[0], 1), np.nan), lr], 1)
        self.dlr = lr
        self.dvol = rolling_std(lr, 30)                      # 일봉 m 마감 기준 30일 일변동성
        self.hist = np.cumsum(np.isfinite(D[3]), axis=1)     # 일봉 m 까지 데이터 일수
        # 1h 로 펼친 일변동성 (일봉 m 마감 값 → 다음 날 24시간)
        v = np.nan_to_num(self.dvol, nan=-1.0)
        hv = np.repeat(v, 24, axis=1)[:, :self.N - 24]
        self.unit_vol = np.full((len(coins), self.N), np.nan)
        self.unit_vol[:, 24:24 + hv.shape[1]] = hv
        self.unit_vol[self.unit_vol < 0] = np.nan
        self.unit_pct = np.full((len(coins), self.N), 0.01)
        self._reg = {}

    def regime(self, k):
        """BTC 종가 > 50일 SMA (k시간 봉 기준) → +1, 아니면 -1"""
        if k not in self._reg:
            c = self.tf[k][3][self.bi]
            n = 50 * 24 // k
            sma = rolling_mean(c[None], n)[0]
            self._reg[k] = np.where(np.isnan(sma), 0, np.where(c > sma, 1, -1)).astype(np.int8)
        return self._reg[k]


def rolling_mean(x, n):
    cs = np.nancumsum(np.nan_to_num(x), axis=1)
    cnt = np.cumsum(np.isfinite(x), axis=1)
    out = np.full(x.shape, np.nan)
    s = cs[:, n:] - cs[:, :-n]
    k = cnt[:, n:] - cnt[:, :-n]
    with np.errstate(all='ignore'):
        out[:, n:] = np.where(k == n, s / n, np.nan)
    # 첫 창
    out[:, n - 1] = np.where(cnt[:, n - 1] == n, cs[:, n - 1] / n, np.nan)
    return out


def rolling_std(x, n):
    m1 = rolling_mean(x, n)
    m2 = rolling_mean(x * x, n)
    with np.errstate(all='ignore'):
        return np.sqrt(np.maximum(m2 - m1 * m1, 0) * n / (n - 1))


def ema(x, n):
    out = np.full(x.shape, np.nan)
    a = 2 / (n + 1)
    for i in range(x.shape[0]):
        v = np.nan
        cnt = 0
        for j in range(x.shape[1]):
            xv = x[i, j]
            if np.isnan(xv):
                v = np.nan
                cnt = 0
                continue
            cnt += 1
            v = xv if np.isnan(v) else a * xv + (1 - a) * v
            if cnt >= n:
                out[i, j] = v
    return out


def shift(x, s):
    out = np.full(x.shape, np.nan)
    if s == 0:
        return x.copy()
    out[:, s:] = x[:, :-s]
    return out


def side_mask(sig, side):
    if side == 'long':
        sig = np.where(sig > 0, sig, 0)
    elif side == 'short':
        sig = np.where(sig < 0, sig, 0)
    return sig.astype(np.int8)


def xs(ctx, L, skip, score, R, K, side, regime):
    """반환 ent, hold (1h)"""
    D = ctx.tf[24]
    c = D[3]
    with np.errstate(all='ignore'):
        r = shift(c, skip) / shift(c, skip + L) - 1
        if score == 'radj':
            sd = shift(rolling_std(ctx.dlr, L), skip)
            r = r / (sd * np.sqrt(L))
    C, M = c.shape
    elig = np.isfinite(r) & (ctx.hist >= L + skip + 30) & np.isfinite(c)
    reg = ctx.regime(24)
    tgt = np.zeros((C, M), np.int8)
    rebal = np.zeros(M, bool)
    last = np.zeros(C, np.int8)
    for m in range(M):
        if m % R == 0:
            e = np.where(elig[:, m])[0]
            new = np.zeros(C, np.int8)
            if len(e) >= 2 * K + 2:
                o = e[np.argsort(r[e, m], kind='stable')]
                if side in ('long', 'both') and (regime == 'none' or reg[m] > 0):
                    new[o[-K:]] = 1
                if side in ('short', 'both') and (regime == 'none' or reg[m] < 0):
                    new[o[:K]] = -1
            last = new
            rebal[m] = True
        tgt[:, m] = last
    ent_k = np.where(rebal[None, :], tgt, 0).astype(np.int8)
    return to_1h(ent_k, 24, ctx.N), hold_1h(tgt, 24, ctx.N)


def tsm(ctx, L, theta, k, side, regime):
    X = ctx.tf[k]
    c = X[3]
    bpd = 24 // k
    lr = np.log(c[:, 1:] / c[:, :-1])
    lr = np.concatenate([np.full((c.shape[0], 1), np.nan), lr], 1)
    with np.errstate(all='ignore'):
        r = c / shift(c, L * bpd) - 1
        vol = rolling_std(lr, 30 * bpd) * np.sqrt(bpd)      # 일변동성
        z = r / (vol * np.sqrt(L))
    sig = np.where(z > theta, 1, np.where(z < -theta, -1, 0)).astype(np.int8)
    raw = np.where(r > 0, 1, np.where(r < 0, -1, 0)).astype(np.int8)
    if regime == 'align':
        reg = ctx.regime(k)
        sig = np.where(sig == reg[None, :], sig, 0).astype(np.int8)
    sig = side_mask(sig, side)
    return to_1h(sig, k, ctx.N), hold_1h(raw, k, ctx.N)


def brk(ctx, k, N, vm, trend, regime, side):
    X = ctx.tf[k]
    o, h, l, c, v = X
    hh = np.full(c.shape, np.nan)
    ll = np.full(c.shape, np.nan)
    # 직전 N봉 최고/최저 (봉 m 제외)
    from numpy.lib.stride_tricks import sliding_window_view as sw
    with np.errstate(all='ignore'):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            hh[:, N:] = sw(h, N, axis=1)[:, :-1].max(axis=2)
            ll[:, N:] = sw(l, N, axis=1)[:, :-1].min(axis=2)
            va = np.full(c.shape, np.nan)
            va[:, 20:] = sw(v, 20, axis=1)[:, :-1].mean(axis=2)
    up = c > hh
    dn = c < ll
    if vm > 0:
        vok = v > vm * va
        up &= vok
        dn &= vok
    if trend == 'ema200':
        e = ema(c, 200)
        up &= c > e
        dn &= c < e
    if regime == 'align':
        reg = ctx.regime(k)
        up &= reg[None, :] > 0
        dn &= reg[None, :] < 0
    sig = np.where(up, 1, np.where(dn, -1, 0)).astype(np.int8)
    sig = side_mask(sig, side)
    return to_1h(sig, k, ctx.N), np.zeros((len(ctx.coins), ctx.N), np.int8)
