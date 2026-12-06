"""봇과 같은 제약의 계좌 시뮬레이터.

4h 봉 경계 T (= 봉 t 시가, 15분 index 16t) 마다:
 1) 청산 시각 x15 <= T 인 포지션 실현 (증거금 × m). 실현 손익은 실제 청산 시각의 KST 날짜로 집계.
 2) 평가금액(MTM) = 현금 + Σ(증거금 + 미실현) — 미실현은 봉 t-1 종가 기준 (봇은 마지막 equity 기록으로 사이징)
 3) 봉 t-1 에서 나온 신호 후보: 이미 보유 중인 코인 제외 → (군중 규칙) → 순위 → 최대 max_new 개, 빈 자리만큼
    진입 차단: 오늘(KST) 실현손익 <= -daily_loss × 평가금액, 오늘 강제청산 >= 1
    증거금 = max(평가금액 × pct, 1 USDT), 사용가능잔고 < 증거금 × 1.05 면 건너뜀
 진입가 = 봉 t 시가 (봇은 직전 종가 + 슬리피지로 진입 — 거의 같음), 비용은 거래 결과 m 에 이미 포함.
"""
import numpy as np
import pandas as pd

KST = 9 * 4   # 15분 단위 9시간
DAY15 = 96
PERIODS = {'train': ('2021-03-01', '2024-01-01'), 'val': ('2024-01-01', '2025-07-01'), 'final': ('2025-07-01', '2027-01-01')}


def bar_range(per):
    t0 = pd.Timestamp('2021-01-01', tz='UTC')
    a, b = PERIODS[per]
    return int((pd.Timestamp(a, tz='UTC') - t0) / pd.Timedelta('4h')), int((pd.Timestamp(b, tz='UTC') - t0) / pd.Timedelta('4h'))


def kday(t15):
    return (t15 + KST) // DAY15


def simulate(f, close4, per, key=None, asc=False, pct=0.10, maxpos=5, max_new=2, crowd_max=None, crowd_min=None,
             daily_loss=0.20, start=100.0, rng=None, cooldown=0, record=False):
    """f: 신호 DataFrame (bar, coin, side, e15, x15, m, g, reason, crowd, 특징...). key: 정렬 기준 열 (None=qv24 desc)."""
    b0, b1 = bar_range(per)
    f = f[(f.bar >= b0) & (f.bar < b1)]
    bars = f.bar.to_numpy(); coin = f.coin.to_numpy(); side = f.side.to_numpy(); x15 = f.x15.to_numpy()
    m = f.m.to_numpy(); reason = f.reason.to_numpy(); crowd = f.crowd.to_numpy(); px = f.close_px.to_numpy()
    if key == 'random':
        kv = rng.random(len(f))
    elif key is None:
        kv = f.qv24.to_numpy()
    else:
        kv = f[key].to_numpy()
    kv = np.nan_to_num(kv, nan=-np.inf if not asc else np.inf)
    if asc:
        kv = -kv
    tie = f.qv24.to_numpy()
    # 봉별 index
    starts = np.searchsorted(bars, np.arange(b0, b1 + 1))
    cash = start
    openp = {}   # coin -> (idx, margin, entry_px, side)
    exits = []   # (x15, idx)
    day_pnl = {}
    day_liq = {}
    last_exit = {}
    taken = []
    eq_curve = np.empty(b1 - b0 + 1)
    import heapq
    for t in range(b0 + 1, b1 + 1 + 400):   # 기간 끝 이후엔 진입 없이 청산만
        T = 16 * t
        while exits and exits[0][0] <= T:
            xt, j = heapq.heappop(exits)
            mar = openp[coin[j]][1]
            pnl = mar * m[j]
            cash += mar + pnl
            d = kday(xt - 1)
            day_pnl[d] = day_pnl.get(d, 0.0) + pnl
            if reason[j] == 5:
                day_liq[d] = day_liq.get(d, 0) + 1
            last_exit[coin[j]] = t
            del openp[coin[j]]
            if record:
                taken[-1 - [r[0] for r in taken[::-1]].index(j)][4] = pnl
        if t > b1:
            if not openp:
                break
            continue
        # MTM (봉 t-1 종가)
        eq = cash
        for ck, (j, mar, p0, sd) in openp.items():
            pc = close4[ck, t - 1]
            if np.isfinite(pc):
                eq += mar * (1 + max(10 * (sd * (pc - p0) / p0 - 0.0014), -1.0))
            else:
                eq += mar
        eq_curve[t - b0 - 1] = eq
        if t == b1:
            continue
        s0, s1 = starts[t - 1 - b0], starts[t - b0]
        if s1 <= s0 or len(openp) >= maxpos:
            continue
        d = kday(T)
        if day_pnl.get(d, 0.0) <= -daily_loss * eq or day_liq.get(d, 0) >= 1:
            continue
        idx = np.arange(s0, s1)
        n_c = crowd[s0]
        if crowd_max is not None and n_c > crowd_max:
            continue
        if crowd_min is not None and n_c < crowd_min:
            continue
        idx = idx[[coin[j] not in openp and (cooldown == 0 or t - last_exit.get(coin[j], -10**9) > cooldown) for j in idx]]
        if len(idx) == 0:
            continue
        order = idx[np.lexsort((-tie[idx], -kv[idx]))]
        opened = 0
        for j in order:
            if opened >= max_new or len(openp) >= maxpos:
                break
            mar = max(eq * pct, 1.0)
            if cash < mar * 1.05:
                break
            cash -= mar
            openp[coin[j]] = (j, mar, px[j], side[j])
            heapq.heappush(exits, (x15[j], j))
            opened += 1
            if record:
                taken.append([j, mar, eq, mar / eq, None])
            else:
                taken.append((j, mar / eq))
    eqc = eq_curve[:b1 - b0]
    eqc = np.append(eqc, cash + sum(v[1] for v in openp.values()))
    mdd = float((1 - eqc / np.maximum.accumulate(eqc)).max())
    tj = np.array([x[0] for x in taken], int)
    mp = np.array([x[1] if not record else x[3] for x in taken])
    res = dict(end=float(eqc[-1]), mdd=mdd, n=len(tj), win=float((m[tj] > 0).mean()) if len(tj) else np.nan,
               avg_m=float(m[tj].mean()) if len(tj) else np.nan, avg_mp=float(mp.mean()) if len(tj) else np.nan,
               liq=int((reason[tj] == 5).sum()) if len(tj) else 0,
               skip_m=float(np.delete(m, tj).mean()) if len(tj) < len(m) else np.nan, n_sig=len(m))
    if record:
        return res, taken, f, eqc
    return res
