"""봇에 더 가까운 계좌 시뮬: lib.portfolio + (1) 하루 손실 한도 = 고정 20 USDT (KST 일) (2) 하루 강제청산 1회
(3) auto_pause: 전략별 최근 20건 손익비 < 0.9 → 7일 신규 진입 중지 (재개 후 거래만 다시 셈) (4) 스캔당 2개, 최대 5개, 코인당 1개."""
import numba as nb
import numpy as np
import pandas as pd

LEV, COST = 10.0, 0.0014
KST = 36


@nb.njit(cache=True)
def _port2(e, x, ci, m, liqf, sid, Cl, Op, side, frac, maxpos, maxnew, dloss_abs, maxliq, start, mark_step, nstrat,
           ap_n, ap_pf, ap_bars, use_ap):
    n = len(e)
    taken = np.zeros(n, np.bool_)
    marg = np.zeros(n)
    op = np.full(maxpos, -1, np.int64)
    E = start
    day = -10**9
    dpnl = 0.0
    dliq = 0
    hist = np.zeros((nstrat, ap_n))
    hcnt = np.zeros(nstrat, np.int64)
    pause = np.full(nstrat, -1, np.int64)
    t_first = e[0] if n else 0
    t_last = (x.max() + 1) if n else 0
    nm = (t_last - t_first) // mark_step + 2
    mt = np.zeros(nm, np.int64)
    me = np.zeros(nm)
    mi = 0
    nextmark = t_first
    j = 0
    while True:
        tnext = e[j] if j < n else t_last + 1
        while True:
            bx = 10**18
            bk = -1
            for s in range(maxpos):
                if op[s] >= 0 and x[op[s]] + 1 < bx:
                    bx = x[op[s]] + 1
                    bk = s
            if bk >= 0 and bx <= tnext and bx <= nextmark:
                k = op[bk]
                dd = (bx + KST) // 96
                if dd != day:
                    day = dd
                    dpnl = 0.0
                    dliq = 0
                pnl = marg[k] * m[k]
                E += pnl
                dpnl += pnl
                if liqf[k]:
                    dliq += 1
                op[bk] = -1
                st = sid[k]
                if use_ap and e[k] >= 0:
                    hist[st, hcnt[st] % ap_n] = pnl
                    hcnt[st] += 1
                    if hcnt[st] >= ap_n:
                        g = 0.0
                        l = 0.0
                        for q in range(ap_n):
                            if hist[st, q] > 0:
                                g += hist[st, q]
                            else:
                                l -= hist[st, q]
                        pf = g / l if l > 0 else 1e9
                        if pf < ap_pf:
                            pause[st] = bx + ap_bars
                            hcnt[st] = 0
            elif nextmark <= tnext and nextmark <= t_last:
                u = 0.0
                for s in range(maxpos):
                    if op[s] >= 0:
                        k = op[s]
                        p0 = Op[ci[k], e[k]]
                        pt = Cl[ci[k], max(nextmark - 1, e[k])]
                        if not np.isnan(pt):
                            g = side[k] * (pt - p0) / p0
                            u += marg[k] * max(LEV * (g - COST), -1.0)
                if mi < nm:
                    mt[mi] = nextmark
                    me[mi] = E + u
                    mi += 1
                nextmark += mark_step
            else:
                break
        if j >= n:
            break
        t = e[j]
        dd = (t + KST) // 96
        if dd != day:
            day = dd
            dpnl = 0.0
            dliq = 0
        blocked = (dpnl <= -dloss_abs) or (dliq >= maxliq)
        opened = 0
        while j < n and e[j] == t:
            if not blocked and opened < maxnew and not (use_ap and pause[sid[j]] > t):
                cnt = 0
                held = False
                free = -1
                for s in range(maxpos):
                    if op[s] >= 0:
                        cnt += 1
                        if ci[op[s]] == ci[j]:
                            held = True
                    elif free < 0:
                        free = s
                if cnt < maxpos and not held and E > 1e-9:
                    taken[j] = True
                    marg[j] = E * frac
                    op[free] = j
                    opened += 1
            j += 1
    for s in range(maxpos):
        if op[s] >= 0:
            E += marg[op[s]] * m[op[s]]
    eq = me[:mi]
    mdd = 0.0
    pk = -1e18
    for v in eq:
        if v > pk:
            pk = v
        if pk > 0 and 1 - v / pk > mdd:
            mdd = 1 - v / pk
    return E, mdd, taken, marg


def portfolio2(D, tr, use_ap=True, frac=0.10, start=100.0):
    if len(tr) == 0:
        return dict(end=start, mdd=0.0, n=0), tr.assign(taken=False)
    t = tr.sort_values(['e', 'q'], ascending=[True, False]).reset_index(drop=True)
    sid = t['sid'].to_numpy().astype(np.int64) if 'sid' in t else np.zeros(len(t), np.int64)
    E, mdd, taken, marg = _port2(t.e.to_numpy(), t.x.to_numpy(), t.ci.to_numpy(), t.m.to_numpy(), (t.r == 4).to_numpy(),
                                 sid, D.p[3], D.p[0], t.side.to_numpy(), frac, 5, 2, 20.0, 1, start, 16, int(sid.max()) + 1,
                                 20, 0.9, 7 * 96, use_ap)
    t['taken'] = taken
    t['pnl'] = marg * t.m
    tk = t[taken]
    return dict(end=float(E), mdd=float(mdd), n=int(taken.sum()), days=int(len(np.unique((tk.e + 36) // 96)))), t
