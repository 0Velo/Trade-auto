"""agent_short 공용: 캐시 로드, 봇 규칙 → 신호 마스크, 15분봉 청산 시뮬레이션, 통계, 봇과 같은 계좌 시뮬레이션.

체결 규칙 (RESEARCH_PROTOCOL.md):
- 신호 = 마감된 tf 봉. 진입 = 그 마감 시각의 15m 봉 시가.
- 청산은 15m 봉으로. 각 봉 순서: (1) 직전까지의 최고점 기준 손절/트레일 바닥 (갭이면 시가, 청산가 너머면 강제청산)
  (2) 강제청산 (가격 9.5% 역행) (3) 익절 (4) 최대 보유 (봉 마감 종가) (5) 최고점 갱신 후, 봉 모양 가정
  (양봉 O→L→H→C, 음봉 O→H→L→C) 으로 같은 봉 안에서 새 트레일 바닥 아래로 되돌아왔는지 검사 (보수적).
- 같은 봉에서 익절·손절 둘 다 닿으면 손절 (순서상 (1)/(2) 가 (3) 보다 먼저).
- 비용: 편도 0.07% ×2, 펀딩 8시간 0.01% (15분봉당 0.0003125%). 증거금 수익 = 10×(가격수익-비용), 최저 -100%.
"""
from __future__ import annotations

import numba as nb
import numpy as np
import pandas as pd

CACHE = '/tmp/claude-0/s/731068033141/scratchpad/short'
LEV, COST, FPB, LIQ = 10.0, 0.0014, 0.0001 / 32, 0.095
TFK = {'15m': 1, '1h': 4, '4h': 16}
G0 = pd.Timestamp('2021-01-01', tz='UTC')
PERIODS = {'train': ('2021-03-01', '2024-01-01'), 'val': ('2024-01-01', '2025-07-01'), 'final': ('2025-07-01', '2027-01-01')}
TRAIN8 = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']
DEF_SMA = {'15m': 7, '1h': 20, '4h': 50}


def i15(ts):
    return int((pd.Timestamp(ts, tz='UTC') - G0) / pd.Timedelta('15min'))


class Data:
    def __init__(self, tfs=('15m', '1h', '4h')):
        z = np.load(f'{CACHE}/p15.npz')
        self.p = z['p']
        self.coins = list(z['coins'])
        self.tf = {}
        for tf in tfs:
            zz = np.load(f'{CACHE}/tf_{tf}.npz')
            self.tf[tf] = {k: zz[k] for k in zz.files}
        self.N = self.p.shape[2]
        self.bi = self.coins.index('BTC')
        # BTC 4h EMA200 이격, 15m index 별 (마감된 4h 기준) — 기간 분석용
        g4 = (self.tf['4h']['close'][self.bi] / self.tf['4h']['ema200'][self.bi] - 1) * 100 if '4h' in self.tf else None
        if g4 is not None:
            j4 = np.arange(self.N) // 16 - 1
            self.btc_gap15 = np.where(j4 >= 0, g4[np.maximum(j4, 0)], np.nan)


def mask(D: Data, cfg: dict, t0: int, t1: int):
    """cfg → (coin, entry15 index, side, qv24) 배열. t0/t1 = 진입 15m index 범위 [t0, t1)."""
    tf = cfg['tf']
    k = TFK[tf]
    F = D.tf[tf]
    M = F['close'].shape[1]
    m0 = max(0, t0 // k - 1)
    m1 = min(M, t1 // k)
    sl = slice(m0, m1)
    sd = cfg['side']
    c = F['close'][:, sl]
    trig, L = cfg['trig'], cfg.get('level', 0)
    with np.errstate(invalid='ignore'):
        if trig in ('rsi14', 'rsi2'):
            r = F[trig][:, sl]
            s = r < L if sd > 0 else r > 100 - L
        elif trig == 'pull':
            r, rp = F['rsi14'][:, sl], F['rsi14p'][:, sl]
            s = (r < L) & (rp >= L) if sd > 0 else (r > 100 - L) & (rp <= 100 - L)
        elif trig == 'bb':
            s = c < F['bb_lo'][:, sl] if sd > 0 else c > F['bb_hi'][:, sl]
        elif trig in ('brk', 'vbrk'):
            n = int(L)
            s = c > F[f'hh{n}'][:, sl] if sd > 0 else c < F[f'll{n}'][:, sl]
            if trig == 'vbrk':
                s &= F['vol'][:, sl] > cfg['vm'] * F['vavg20'][:, sl]
        elif trig == 'any':
            s = np.isfinite(c) & ((np.arange(m0, m1) % cfg.get('every', 1)) == 0)[None, :]
        else:
            raise ValueError(trig)
        e200 = F['ema200'][:, sl]
        s &= np.isfinite(e200)
        tr = cfg.get('trend', 'none')
        if tr == 'ema200':
            s &= (c - e200) * sd > 0
        elif tr == 'stack':
            s &= ((c - e200) * sd > 0) & ((F['ema50'][:, sl] - e200) * sd > 0)
        if cfg.get('cgap') is not None:
            s &= sd * F['cgap4'][:, sl] >= cfg['cgap']
        bf = cfg.get('bf', 'none')
        if bf != 'none':
            kind, x = bf
            if kind == 'gap':
                s &= (sd * F['bgap4'][:, sl] >= x)
            else:
                s &= (F[f'bsma{x}'][:, sl] == sd)
        if cfg.get('dvol') is not None:
            s &= F['dvol'][:, sl] >= cfg['dvol']
        if cfg.get('r24') is not None:
            s &= sd * F['ret24'][:, sl] > sd * cfg['r24']
        q = F['qv24'][:, sl]
        s &= q >= cfg.get('qvmin', 5e6)
    ci, mi = np.nonzero(s)
    e = (mi + m0 + 1) * k
    ok = (e >= t0) & (e < t1) & (e < D.N)
    ci, e = ci[ok], e[ok]
    order = np.lexsort((e, ci))
    ci, e = ci[order], e[order]
    qq = q[ci, (e // k - 1) - m0]
    return ci.astype(np.int64), e.astype(np.int64), np.full(len(e), sd, np.int64), qq.astype(np.float64)


@nb.njit(cache=True)
def _one(o, h, l, c, e, side, tp, stop, ts, tg, mh, cons):
    """한 거래. 반환 (청산 봉 index, 증거금 수익, 이유). 이유 0익절 1손절 2트레일 3시간 4강제청산 5데이터끝"""
    n = len(o)
    p0 = o[e]
    sdf = float(side)
    liq = p0 * (1.0 - sdf * LIQ)
    tpp = p0 * (1.0 + sdf * tp / 1000.0) if tp > 0 else np.nan
    peak = 0.0
    k = e
    last = e + mh - 1
    while True:
        if k >= n or np.isnan(o[k]):
            k -= 1
            while k > e and np.isnan(c[k]):
                k -= 1
            g = sdf * (c[k] - p0) / p0
            return k, max(LEV * (g - COST - FPB * (k - e + 1)), -1.0), 5
        adv = l[k] if side > 0 else h[k]
        fav = h[k] if side > 0 else l[k]
        # (1) 바닥 (손절 / 트레일)
        fl = -1e9
        why = -1
        if stop > 0:
            fl = -stop
            why = 1
        if ts > 0 and peak >= ts and peak - tg > fl:
            fl = peak - tg
            why = 2
        if why >= 0:
            am = sdf * (adv - p0) / p0 * LEV * 100.0
            if am <= fl:
                om = sdf * (o[k] - p0) / p0 * LEV * 100.0
                px = o[k] if om <= fl else p0 * (1.0 + sdf * fl / 100.0 / LEV)
                if sdf * (px - liq) <= 0:
                    return k, -1.0, 4
                g = sdf * (px - p0) / p0
                return k, max(LEV * (g - COST - FPB * (k - e + 1)), -1.0), why
        # (2) 강제청산
        if sdf * (adv - liq) <= 0:
            return k, -1.0, 4
        # (3) 익절
        if tp > 0 and sdf * (fav - tpp) >= 0:
            g = tp / 1000.0
            return k, max(LEV * (g - COST - FPB * (k - e + 1)), -1.0), 0
        # (4) 시간
        if k >= last:
            g = sdf * (c[k] - p0) / p0
            return k, max(LEV * (g - COST - FPB * (k - e + 1)), -1.0), 3
        # (5) 최고점 갱신 + 같은 봉 되돌림 (봉 모양 가정)
        fm = sdf * (fav - p0) / p0 * LEV * 100.0
        if fm > peak:
            peak = fm
            if ts > 0 and peak >= ts:
                nf = peak - tg
                if stop > 0 and -stop > nf:
                    nf = -stop
                bull = c[k] > o[k]
                if side > 0:
                    after = c[k] if (bull and cons == 2) else l[k]
                else:
                    after = h[k] if (bull or cons == 1) else c[k]
                am2 = sdf * (after - p0) / p0 * LEV * 100.0
                if am2 <= nf:
                    px = p0 * (1.0 + sdf * nf / 100.0 / LEV)
                    g = sdf * (px - p0) / p0
                    return k, max(LEV * (g - COST - FPB * (k - e + 1)), -1.0), 2
        k += 1


@nb.njit(cache=True)
def sim_greedy(O, H, L, C, ci, e, sd, tp, stop, ts, tg, mh, cons):
    """코인별로 순서대로, 포지션 있는 동안 신호 무시 (코인당 1개). ci/e 는 (coin, e) 정렬."""
    n = len(e)
    take = np.zeros(n, np.bool_)
    xs = np.zeros(n, np.int64)
    ms = np.zeros(n)
    rs = np.zeros(n, np.int64)
    cur = -1
    nxt = -1
    for j in range(n):
        if ci[j] != cur:
            cur = ci[j]
            nxt = -1
        if e[j] <= nxt:
            continue
        x, m, r = _one(O[cur], H[cur], L[cur], C[cur], e[j], sd[j], tp, stop, ts, tg, mh, cons)
        take[j] = True
        xs[j] = x
        ms[j] = m
        rs[j] = r
        nxt = x
    return take, xs, ms, rs


@nb.njit(cache=True)
def sim_all(O, H, L, C, ci, e, sd, tp, stop, ts, tg, mh, cons):
    n = len(e)
    xs = np.zeros(n, np.int64)
    ms = np.zeros(n)
    rs = np.zeros(n, np.int64)
    for j in range(n):
        x, m, r = _one(O[ci[j]], H[ci[j]], L[ci[j]], C[ci[j]], e[j], sd[j], tp, stop, ts, tg, mh, cons)
        xs[j] = x
        ms[j] = m
        rs[j] = r
    return xs, ms, rs


def exits_args(ex):
    """ex: tp(증거금%), stop(증거금%,0=없음), ts/tg(트레일 시작/간격 증거금%), mh(시간). tp 는 내부에서 ‰ 가격단위로."""
    return (float(ex.get('tp', 0)), float(ex.get('stop', 0)), float(ex.get('ts', 0)), float(ex.get('tg', 0)),
            int(round(ex['mh'] * 4)))


def run_trades(D, cfg, ex, period, all_signals=False, cons=1):
    t0, t1 = i15(PERIODS[period][0]), min(i15(PERIODS[period][1]), D.N)
    ci, e, sd, q = mask(D, cfg, t0, t1)
    P = D.p
    a = exits_args(ex)
    if all_signals:
        x, m, r = sim_all(P[0], P[1], P[2], P[3], ci, e, sd, *a, cons)
        return pd.DataFrame(dict(ci=ci, e=e, x=x, side=sd, m=m, r=r, q=q))
    take, x, m, r = sim_greedy(P[0], P[1], P[2], P[3], ci, e, sd, *a, cons)
    return pd.DataFrame(dict(ci=ci[take], e=e[take], x=x[take], side=sd[take], m=m[take], r=r[take], q=q[take]))


YEARS_TRAIN = [('2021-03-01', '2022-01-01'), ('2022-01-01', '2023-01-01'), ('2023-01-01', '2024-01-01')]


def tstats(t: pd.DataFrame, D=None, years=None):
    n = len(t)
    if n == 0:
        return dict(n=0, win=np.nan, avg=np.nan, pf=np.nan, liq=0, t=np.nan, cpos=0, ctot=0, hold_h=np.nan)
    m = t.m.to_numpy()
    g, l = m[m > 0].sum(), -m[m < 0].sum()
    pc = t.groupby('ci').m.agg(['mean', 'size'])
    pc = pc[pc['size'] >= 3]
    out = dict(n=n, win=float((m > 0).mean()), avg=float(m.mean()), pf=float(g / l) if l > 0 else np.inf,
               liq=int((t.r == 4).sum()), stp=int((t.r == 1).sum()), tout=int((t.r == 3).sum()),
               t=float(m.mean() / (m.std(ddof=1) / np.sqrt(n))) if n > 2 and m.std() > 0 else np.nan,
               cpos=int((pc['mean'] > 0).sum()), ctot=len(pc), hold_h=float((t.x - t.e + 1).mean() / 4))
    if D is not None:
        out['btc_weak'] = float((D.btc_gap15[t.e.to_numpy()] < 0).mean())
    if years:
        for k, (a, b) in enumerate(years):
            mm = m[(t.e >= i15(a)).to_numpy() & (t.e < i15(b)).to_numpy()]
            out[f'y{k}'] = float(mm.mean()) if len(mm) else np.nan
            out[f'ny{k}'] = len(mm)
    return out


KST = 36  # 9시간 = 36개 15m 봉


@nb.njit(cache=True)
def _port(e, x, ci, m, liqf, pr, sid, Cl, Op, side, frac, maxpos, maxnew, dloss, maxliq, start, mark_step, nstrat):
    """봇 계좌 시뮬. 입력은 (e, -우선순위) 정렬. 반환: 자산, MDD(MTM), taken 표시, 시점·자산 곡선."""
    n = len(e)
    taken = np.zeros(n, np.bool_)
    marg = np.zeros(n)
    op = np.full(maxpos, -1, np.int64)
    E = start
    day = -10**9
    dstart = E
    dpnl = 0.0
    dliq = 0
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
        # 시점 tnext 까지의 청산들(청산 시각 = x+1) + 평가 시점들 처리 (시간순)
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
                    dstart = E
                    dpnl = 0.0
                    dliq = 0
                pnl = marg[k] * m[k]
                E += pnl
                dpnl += pnl
                if liqf[k]:
                    dliq += 1
                op[bk] = -1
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
            dstart = E
            dpnl = 0.0
            dliq = 0
        blocked = (dpnl <= -dloss * dstart) or (dliq >= maxliq)
        opened = 0
        while j < n and e[j] == t:
            if not blocked and opened < maxnew:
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
    # 남은 포지션 정리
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
    return E, mdd, taken, mt[:mi], eq


def portfolio(D, tr: pd.DataFrame, frac=0.10, maxpos=5, maxnew=2, dloss=0.20, maxliq=1, start=100.0, mark_step=16):
    """tr: 모든 신호의 결과 (run_trades all_signals=True) — 여러 전략 concat 가능 (열 sid)."""
    if len(tr) == 0:
        return dict(end=start, mdd=0.0, n=0), tr.assign(taken=False), None
    t = tr.sort_values(['e', 'q'], ascending=[True, False]).reset_index(drop=True)
    sid = t['sid'].to_numpy() if 'sid' in t else np.zeros(len(t), np.int64)
    E, mdd, taken, mt, eq = _port(t.e.to_numpy(), t.x.to_numpy(), t.ci.to_numpy(), t.m.to_numpy(),
                                  (t.r == 4).to_numpy(), t.q.to_numpy(), sid, D.p[3], D.p[0], t.side.to_numpy(),
                                  frac, maxpos, maxnew, dloss, maxliq, start, mark_step, 1)
    t['taken'] = taken
    curve = pd.Series(eq, index=G0 + pd.to_timedelta(mt * 15, unit='min'))
    tk = t[t.taken]
    return dict(end=float(E), mdd=float(mdd), n=int(taken.sum()), win=float((tk.m > 0).mean()) if len(tk) else np.nan,
                avg=float(tk.m.mean()) if len(tk) else np.nan, liq=int((tk.r == 4).sum())), t, curve


def label(cfg, ex):
    side = {1: 'L', -1: 'S'}[cfg['side']]
    trig = cfg['trig'] + (f"{cfg.get('level', 0):g}" if cfg['trig'] != 'bb' else '') + (f"x{cfg['vm']:g}" if cfg['trig'] == 'vbrk' else '')
    bf = cfg.get('bf', 'none')
    bfs = 'none' if bf == 'none' else f'{bf[0]}{bf[1]:g}'
    return (f"{side}|{cfg['tf']}|{trig}|tr={cfg.get('trend', 'none')}|cg={cfg.get('cgap')}|bf={bfs}|dv={cfg.get('dvol')}|r24={cfg.get('r24')}"
            f"||tp={ex.get('tp', 0)}|st={ex.get('stop', 0)}|tr={ex.get('ts', 0)}/{ex.get('tg', 0)}|mh={ex['mh']}")


LONG_B = dict(tf='15m', trig='rsi14', level=25, trend='none', side=1, cgap=5, bf=('gap', 5), dvol=4.75, r24=-8)
LONG_B_EX = dict(tp=10, stop=0, ts=0, tg=0, mh=24)
