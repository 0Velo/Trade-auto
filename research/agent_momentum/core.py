"""momentum 에이전트 공통 엔진: 1h 경로로 청산을 시뮬레이션 (봇과 같은 청산 규칙).

규칙 (RESEARCH_PROTOCOL.md 준수)
- 신호는 마감된 봉 값으로만, 진입은 다음 1h 봉 시가 (4h/1d 신호도 그 봉 마감 직후 1h 봉 시가).
- 한 1h 봉 안에서 손절과 익절이 둘 다 닿으면 손절.
- 비용: 진입·청산 각 0.07%, 펀딩 시간당 0.00125% (롱·숏 모두 비용).
- 10배 격리: 가격 -9.5% (숏 +9.5%) → 증거금 -100%. 손절은 그보다 안쪽 (≤7%).
- 증거금 수익 = 10 × (가격수익 - 비용), 최저 -100%. 코인당 동시 포지션 1개.

청산 순서 (각 1h 봉):
 1) (진입봉 이후) 신호청산: hold[k] != side 면 그 봉 시가에 청산
 2) 최대보유: 보유 봉수 >= maxh 면 그 봉 시가에 청산
 3) 손절/본절/트레일 스탑: 저가(숏은 고가)가 현재 스탑에 닿으면 스탑가 (갭이면 시가) 에 청산. 시가가 청산가 너머면 강제청산
 4) 익절: 고가가 익절가에 닿으면 익절가
 5) 이 봉 고가로 최고점 갱신 → 본절/트레일 스탑 올림. (보수적, cons=True) 같은 봉 저가가 새 스탑 아래면 새 스탑가에 청산
    cons=0 낙관(종가만 비교), cons=1 보수(같은 봉 저가로 비교), cons=2 봉 모양 가정(양봉 O→L→H→C, 음봉 O→H→L→C:
    롱은 음봉일 때만 고가 뒤 저가가 온 것으로 보고 저가 비교). 경로는 15분봉으로 시뮬레이션해 애매함을 줄임.
    무작위 진입 검사에서 cons=2 가 비용만큼(-1.4%) 손실로 가장 가깝게 맞음 → 기본값 2, 보고서에 cons=1 도 함께.
"""
from __future__ import annotations

import numba as nb
import numpy as np
import pandas as pd

PANEL = '/home/user/bitback-signal/research/agent_momentum/cache/panel_1h.npz'
LEV, COST, FUNDH, LIQ = 10.0, 0.0007, 0.0000125, 0.095
TRAIN8 = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']
PERIODS = {'train': ('2021-03-01', '2024-01-01'), 'val': ('2024-01-01', '2025-07-01'), 'final': ('2025-07-01', None)}


def load_panel():
    z = np.load(PANEL)
    t = pd.date_range('2021-01-01', periods=z['arr'].shape[2], freq='h', tz='UTC')  # panel.py 와 동일
    return z['arr'], t, list(z['coins'])


def period_idx(t, name):
    s, e = PERIODS[name]
    i0 = t.searchsorted(pd.Timestamp(s, tz='UTC'))
    i1 = len(t) if e is None else t.searchsorted(pd.Timestamp(e, tz='UTC'))
    return int(i0), int(i1)


def resample(arr, k):
    """1h 패널 (5, C, N) → k시간 봉 (5, C, N/k). N 은 k 배수, index 0 = 00:00 UTC."""
    f, C, N = arr.shape
    a = arr[:, :, :N - N % k].reshape(f, C, -1, k)
    out = np.empty((f, C, a.shape[2]))
    with np.errstate(all='ignore'):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            out[0] = a[0, :, :, 0]
            out[1] = np.nanmax(a[1], axis=2)
            out[2] = np.nanmin(a[2], axis=2)
            out[3] = a[3, :, :, -1]
            out[4] = np.nansum(a[4], axis=2)
    # 봉 일부만 데이터가 있으면 (상장 첫 봉 등) 무효 처리
    bad = np.isnan(a[3]).any(axis=2)
    out[:, bad] = np.nan
    return out


def to_1h(sig_k, k, N):
    """k시간 봉 m 마감 신호 → 1h index (m+1)*k 에 놓기 (다음 봉 시가 진입)."""
    C, M = sig_k.shape
    out = np.zeros((C, N), np.int8)
    pos = (np.arange(M) + 1) * k
    ok = pos < N
    out[:, pos[ok]] = sig_k[:, ok]
    return out


def hold_1h(tgt_k, k, N):
    """k시간 봉 m 마감 때 정한 목표 방향을 1h [(m+1)k, (m+2)k) 구간 전체에 유지."""
    C, M = tgt_k.shape
    out = np.zeros((C, N), np.int8)
    rep = np.repeat(tgt_k, k, axis=1)[:, :N - k]
    out[:, k:k + rep.shape[1]] = rep
    return out


@nb.njit(cache=True)
def sim(o, h, l, c, ent, hold, use_hold, unit, tp, sl, be_t, be_l, ta, td, maxh, slcap, i0, i1, cons, fpb):
    """한 코인. ent[j]=진입방향(그 봉 시가), hold[j]=유지 허용 방향, unit[j]=거리 단위(가격 비율).
    tp/sl/be_t/be_l/ta/td 는 unit 배수 (0 = 끔). 반환: (진입j, 청산j, 방향, 증거금수익, 이유, 가격수익)
    이유: 0 손절 1 익절 2 본절/트레일 3 신호 4 시간 5 강제청산 6 데이터끝"""
    n = len(o)
    res = np.empty((n + 1, 6))
    nt = 0
    j = i0
    while j < i1:
        s = ent[j]
        if s == 0 or np.isnan(o[j]) or np.isnan(unit[j]):
            j += 1
            continue
        if use_hold and hold[j] != s:
            j += 1
            continue
        side = float(s)
        e = j
        px0 = o[e]
        u = unit[e]
        sld = min(sl * u, slcap)
        stop = px0 * (1.0 - side * sld)
        liq = px0 * (1.0 - side * LIQ)
        tpp = px0 * (1.0 + side * tp * u) if tp > 0 else np.nan
        peak = px0
        exit_px = np.nan
        reason = -1
        k = e
        while True:
            if k >= n or np.isnan(o[k]):
                k -= 1
                exit_px = c[k]
                reason = 6
                break
            if k > e:
                if use_hold and hold[k] != s:
                    exit_px = o[k]
                    reason = 3
                    break
                if k - e >= maxh:
                    exit_px = o[k]
                    reason = 4
                    break
            # 스탑 (갭 포함)
            if side > 0:
                if o[k] <= liq:
                    exit_px = liq
                    reason = 5
                    break
                if l[k] <= stop:
                    exit_px = min(stop, o[k])
                    reason = 0 if stop < px0 else 2
                    if exit_px <= liq:
                        reason = 5
                    break
                if tp > 0 and h[k] >= tpp:
                    exit_px = tpp
                    reason = 1
                    break
                if h[k] > peak:
                    peak = h[k]
                if be_t > 0 and peak >= px0 * (1 + be_t * u):
                    stop = max(stop, px0 * (1 + be_l * u))
                if ta > 0 and peak >= px0 * (1 + ta * u):
                    stop = max(stop, peak * (1 - td * u))
                if (l[k] if (cons == 1 or (cons == 2 and c[k] < o[k])) else c[k]) <= stop:
                    exit_px = stop
                    reason = 2
                    break
            else:
                if o[k] >= liq:
                    exit_px = liq
                    reason = 5
                    break
                if h[k] >= stop:
                    exit_px = max(stop, o[k])
                    reason = 0 if stop > px0 else 2
                    if exit_px >= liq:
                        reason = 5
                    break
                if tp > 0 and l[k] <= tpp:
                    exit_px = tpp
                    reason = 1
                    break
                if l[k] < peak:
                    peak = l[k]
                if be_t > 0 and peak <= px0 * (1 - be_t * u):
                    stop = min(stop, px0 * (1 - be_l * u))
                if ta > 0 and peak <= px0 * (1 - ta * u):
                    stop = min(stop, peak * (1 + td * u))
                if (h[k] if (cons == 1 or (cons == 2 and c[k] > o[k])) else c[k]) >= stop:
                    exit_px = stop
                    reason = 2
                    break
            k += 1
        # 청산 시점: 시가 청산(3,4)은 봉 k 시가, 그 외는 봉 k 안 (종료 = k+1 시가 시점)
        held = (k - e) if (reason == 3 or reason == 4) else (k - e + 1)
        g = side * (exit_px - px0) / px0
        if reason == 5:
            m = -1.0
        else:
            m = max(LEV * (g - 2 * COST - fpb * held), -1.0)
        res[nt, 0] = e
        res[nt, 1] = k if (reason == 3 or reason == 4) else k + 1
        res[nt, 2] = side
        res[nt, 3] = m
        res[nt, 4] = reason
        res[nt, 5] = g
        nt += 1
        if reason == 3 or reason == 4:
            j = k          # 같은 시가에서 재진입 가능 (반대 신호 등)
            if j == e:
                j += 1
        else:
            j = k + 1
    return res[:nt]


def run(arr, ent, hold, use_hold, unit, ex, i0, i1, coins_idx=None, path=None, cons=2):
    """ex: dict(tp, sl, be_t, be_l, ta, td, maxh(시간), slcap). ent/hold/unit/i0/i1 은 1h 기준.
    path: 15분봉 패널을 주면 청산 경로를 15분봉으로 (1h 신호를 15분 index 4j 에 놓음).
    반환 (n,7) [진입(1h단위), 청산(1h단위), 방향, 증거금수익, 이유, 가격수익, 코인]"""
    f = 1 if path is None else 4
    P = arr if path is None else path
    o, h, l, c = P[0], P[1], P[2], P[3]
    out = []
    C = o.shape[0]
    for i in (range(C) if coins_idx is None else coins_idx):
        if f == 1:
            en, ho, un = ent[i], hold[i], unit[i]
        else:
            en = np.zeros(len(o[i]), np.int8)
            en[::4] = ent[i]
            ho = np.repeat(hold[i], 4)
            un = np.repeat(unit[i], 4)
        r = sim(o[i], h[i], l[i], c[i], en, ho, use_hold, un, ex['tp'], ex['sl'], ex.get('be_t', 0.0),
                ex.get('be_l', 0.0), ex.get('ta', 0.0), ex.get('td', 0.0), int(ex['maxh'] * f), ex.get('slcap', 0.07),
                i0 * f, i1 * f, cons, FUNDH / f)
        if len(r):
            r[:, 0] /= f
            r[:, 1] /= f
            out.append(np.column_stack([r, np.full(len(r), i)]))
    if not out:
        return np.empty((0, 7))
    return np.vstack(out)


def load_path15():
    z = np.load(PANEL.replace('1h', '15m'))
    return z['arr'].astype(np.float64)


REASONS = ['손절', '익절', '본절/트레일', '신호청산', '시간청산', '강제청산', '데이터끝']


def stats(tr, coins, w=None):
    """tr: (n,7) [e, x, side, m, reason, g, coin]. w: 거래별 증거금 배수 (변동성 스케일링, 없으면 1)."""
    if len(tr) == 0:
        return dict(n=0, win=np.nan, liq=0, avg=np.nan, pf=np.nan, tstat=np.nan, plus='0/0', plus_frac=np.nan,
                    acct=np.nan, mdd=np.nan, hold_h=np.nan, n_long=0, n_short=0, avg_long=np.nan, avg_short=np.nan)
    order = np.argsort(tr[:, 1], kind='stable')
    tr = tr[order]
    m = tr[:, 3]
    ww = np.ones(len(m)) if w is None else w[order]
    gains, losses = m[m > 0].sum(), -m[m <= 0].sum()
    eq = np.cumprod(1 + 0.05 * ww * m)
    mdd = float((1 - eq / np.maximum.accumulate(eq)).max())
    cid = tr[:, 6].astype(int)
    pos = tot = 0
    for ci in np.unique(cid):
        mm = m[cid == ci]
        if len(mm) >= 5:
            tot += 1
            pos += mm.mean() > 0
    lg = tr[:, 2] > 0
    return dict(n=len(m), win=float((m > 0).mean()), liq=int((tr[:, 4] == 5).sum()), avg=float(m.mean()),
                pf=float(gains / losses) if losses > 0 else np.inf,
                tstat=float(m.mean() / (m.std(ddof=1) / np.sqrt(len(m)))) if len(m) > 2 and m.std() > 0 else np.nan,
                plus=f'{pos}/{tot}', plus_frac=pos / tot if tot else np.nan,
                acct=float(eq[-1] - 1), mdd=mdd, hold_h=float((tr[:, 1] - tr[:, 0]).mean()),
                n_long=int(lg.sum()), n_short=int((~lg).sum()),
                avg_long=float(m[lg].mean()) if lg.any() else np.nan,
                avg_short=float(m[~lg].mean()) if (~lg).any() else np.nan)


def portfolio(tr, arr, frac=0.05, step=24, maxpos=10**9):
    """동시보유를 반영한 계좌 곡선 (포지션당 증거금 = 진입 시점 실현자산 × frac).
    step 시간마다 미실현 손익 포함 평가 (MTM). 반환: (총수익, MDD(MTM), 최대 동시보유, 시계열 index, 자산)"""
    if len(tr) == 0:
        return 0.0, 0.0, 0, np.array([]), np.array([]), 0
    c = arr[3]
    tr = tr[np.argsort(tr[:, 0], kind='stable')]
    t0, t1 = int(tr[:, 0].min()), int(tr[:, 1].max())
    marks = np.arange(t0, t1 + 1, step)
    # 이벤트: 진입(e), 청산(x)
    ev = []
    for k, r in enumerate(tr):
        ev.append((int(r[0]), 1, k))
        ev.append((int(np.ceil(r[1])), 0, k))   # 청산 시각은 올림 (같은 시점이면 청산 먼저)
    ev.sort()
    E = 1.0
    margin = np.zeros(len(tr))
    taken = np.zeros(len(tr), bool)
    openset = set()
    eqs = np.empty(len(marks))
    ei = 0
    maxopen = 0
    for mi, t in enumerate(marks):
        while ei < len(ev) and ev[ei][0] <= t:
            tt, typ, k = ev[ei]
            if typ == 1:
                if len(openset) < maxpos:
                    margin[k] = E * frac
                    openset.add(k)
                    taken[k] = True
                    maxopen = max(maxopen, len(openset))
            elif taken[k]:
                E += margin[k] * tr[k, 3]
                openset.discard(k)
            ei += 1
        unreal = 0.0
        for k in openset:
            e = int(tr[k, 0])
            ci = int(tr[k, 6])
            p0 = arr[0][ci, e]
            pt = c[ci, min(max(t - 1, e), c.shape[1] - 1)]
            if np.isnan(pt):
                continue
            g = tr[k, 2] * (pt - p0) / p0
            unreal += margin[k] * max(LEV * (g - 2 * COST), -1.0)
        eqs[mi] = E + unreal
    while ei < len(ev):
        tt, typ, k = ev[ei]
        if typ == 0 and taken[k]:
            E += margin[k] * tr[k, 3]
        ei += 1
    eqs = np.append(eqs, E)
    mdd = float((1 - eqs / np.maximum.accumulate(eqs)).max())
    return float(E - 1), mdd, maxopen, marks, eqs, int(taken.sum())
