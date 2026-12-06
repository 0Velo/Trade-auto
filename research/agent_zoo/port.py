"""agent_zoo 현실 계좌 시뮬레이터 (15분 해상도).

- 시작 100 USDT, 증거금 = 현재 자산(현금+보유 증거금, 실현 기준)의 10%, 최대 5포지션, 같은 진입 시각에 최대 2개 신규,
  코인당 1포지션, 그날(KST) 실현손익 <= -20% × 자산이면 그날 신규 진입 중단, 그날 강제청산 1회 나오면 신규 중단.
- 후보가 여러 개면 직전 24시간 거래대금(quote volume) 큰 순.
- 거래 결과(증거금 수익 m, 보유 봉 k)는 zoolib 커널과 동일 (비용·펀딩 포함). 청산 시각 = 청산 봉 끝.
- MDD 는 1시간 종가 기준 평가손익(MTM) 포함 자산 곡선으로 계산.
- 거래일 % = (청산이 있었던 UTC 날짜 수) / 기간 날짜 수.
"""
import heapq

import numpy as np
import pandas as pd

import zoolib as Z

DATA = '/home/user/bitback-signal/data'
_QV = {}
_C15 = {}


def qv24(T):
    if not _QV:
        for i, c in enumerate(T.coins):
            d = pd.read_csv(f'{DATA}/{c}_15m.csv.gz', usecols=['quote_volume', 'close'])
            q = d.quote_volume.rolling(96, min_periods=1).sum().shift(1).fillna(0).to_numpy()
            _QV[i] = q
            _C15[i] = d.close.to_numpy()
    return _QV


def run(T, tf, var, side, regime, combo, period, trail_mode='C', pct=0.10, maxpos=5, max_new=2, daily_loss=0.20, start=100.0,
        sig=None, record=False):
    if sig is None:
        coin, e, sd = T.select(tf, var, side, regime, period)
    else:
        coin, e, sd = sig
    M, K, R = outcomes(T, coin, e, sd, combo, trail_mode)
    return run_arrays(T, coin, e, sd, M, K, R, period, pct, maxpos, max_new, daily_loss, start, record)


def outcomes(T, coin, e, sd, combo, trail_mode='C', slip=0.0):
    G = T.gather(coin, e, sd, trail_mode)
    si, ti, tr, hi = combo
    _, M, K, R, Gr = Z.trades_one(si, ti, tr, hi, coin.astype(np.int64), e.astype(np.int64), G['ks'], G['fs'], G['kt'], G['kr'],
                                  G['fr'], G['sr'], G['ch'], G['kend'], G['rend'])
    if slip:
        g2 = Gr - slip * np.isin(R, (1, 2))
        M = np.array([Z.margin(g, k) for g, k in zip(g2, K)])
    return M, K, R


def run_arrays(T, coin, e, sd, M, K, R, period, pct=0.10, maxpos=5, max_new=2, daily_loss=0.20, start=100.0, record=False):
    QV = qv24(T)
    tmin = T.t[T.off[coin] + e]
    tx = tmin + (K + 1) * 15
    q = np.array([QV[c][x] for c, x in zip(coin, e)])
    order = np.lexsort((-q, tmin))
    cash = start
    openp = {}
    heap = []
    day_pnl, day_liq = {}, {}
    taken = []
    i = 0
    n = len(order)

    def realize(upto):
        nonlocal cash
        while heap and heap[0][0] <= upto:
            xt, j = heapq.heappop(heap)
            mar = openp.pop(coin[j])[1]
            pnl = mar * M[j]
            cash += mar + pnl
            d = (xt - 1 + 9 * 60) // 1440
            day_pnl[d] = day_pnl.get(d, 0.0) + pnl
            if M[j] <= -0.999:
                day_liq[d] = day_liq.get(d, 0) + 1

    while i < n:
        t0 = tmin[order[i]]
        grp = []
        while i < n and tmin[order[i]] == t0:
            grp.append(order[i])
            i += 1
        realize(t0)
        eq = cash + sum(v[1] for v in openp.values())
        d = (t0 + 9 * 60) // 1440
        if day_pnl.get(d, 0.0) <= -daily_loss * eq or day_liq.get(d, 0) >= 1:
            continue
        opened = 0
        for j in grp:
            if opened >= max_new or len(openp) >= maxpos:
                break
            if coin[j] in openp:
                continue
            mar = eq * pct
            if cash < mar:
                break
            cash -= mar
            openp[coin[j]] = (j, mar)
            heapq.heappush(heap, (tx[j], j))
            taken.append((j, mar))
            opened += 1
    realize(np.iinfo(np.int64).max)
    end = cash
    tj = np.array([x[0] for x in taken], int)
    mar = np.array([x[1] for x in taken])
    a, b = Z.PERIODS[period]
    p0, p1 = Z.mins(a), min(Z.mins(b), int(T.t.max()))
    ndays = (p1 - p0) / 1440
    res = dict(end=end, n=len(tj), n_sig=n)
    if len(tj) == 0:
        res.update(mdd=0.0, win=np.nan, avg_m=np.nan, liq=0, tday=0.0)
        return res
    # MTM 1h 곡선
    grid = np.arange(p0 // 60 * 60, max(p1, tx[tj].max()) + 60, 60)
    eqc = np.full(len(grid), start, float)
    real = np.zeros(len(grid))
    xs = np.searchsorted(grid, tx[tj])
    np.add.at(real, np.minimum(xs, len(grid) - 1), mar * M[tj])
    eqc += np.cumsum(real)
    for jj, mr in zip(tj, mar):
        c = coin[jj]
        g0 = T.off[c] + e[jj]
        i0 = np.searchsorted(grid, tmin[jj], side='right')
        i1 = np.searchsorted(grid, tx[jj])
        if i1 <= i0:
            continue
        gt = grid[i0:i1]
        loc = np.searchsorted(T.t[T.off[c]:T.off[c] + T.n[c]], gt - 15)
        loc = np.clip(loc, 0, T.n[c] - 1)
        cl = _C15[c][loc]
        o_en = T_open(T, c, e[jj])
        ur = np.maximum(10 * (sd[jj] * (cl - o_en) / o_en - 0.0014), -1.0)
        eqc[i0:i1] += mr * ur
    mdd = float((1 - eqc / np.maximum.accumulate(eqc)).max())
    days = np.unique((tx[tj] - 1) // 1440)
    res.update(mdd=mdd, win=float((M[tj] > 0).mean()), avg_m=float(M[tj].mean()), liq=int((M[tj] <= -0.999).sum()),
               tday=len(days) / ndays, avg_mp=float(np.mean(mar)))
    if record:
        tr = pd.DataFrame(dict(coin=[T.coins[c] for c in coin[tj]], entry=pd.to_datetime(tmin[tj], unit='m', utc=True),
                               exit=pd.to_datetime(tx[tj], unit='m', utc=True), side=sd[tj], m=M[tj], reason=R[tj], margin=mar,
                               pnl=mar * M[tj]))
        return res, tr, pd.Series(eqc, index=pd.to_datetime(grid, unit='m', utc=True))
    return res


_OPEN = {}


def T_open(T, c, e):
    if c not in _OPEN:
        _OPEN[c] = pd.read_csv(f'{DATA}/{T.coins[c]}_15m.csv.gz', usecols=['open']).open.to_numpy()
    return _OPEN[c][e]
