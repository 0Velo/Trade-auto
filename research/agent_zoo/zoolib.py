"""agent_zoo 공용: 청산 사건 테이블 로드, 청산 조합 72개 평가 커널, 거래 목록 추출."""
import pickle

import numba as nb
import numpy as np
import pandas as pd

Z = '/tmp/claude-0/s/731068033141/scratchpad/zoo'
COST, FUND15 = 0.0014, 0.0001 / 32
STOPS = [3, 5, 7, 9.5]          # 증거금 30/50/70 (+ 청산만)
TPS = [None, 1, 2, 4]            # 증거금 none/10/20/40
HOLDS = [24, 72, 336]
PERIODS = {'train': ('2021-03-01', '2024-01-01'), 'val': ('2024-01-01', '2025-07-01'), 'final': ('2025-07-01', '2027-01-01')}
TRAIN8 = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']


def combos(stops=(0, 1, 2)):
    out = []
    for si in stops:
        for ti in range(4):
            for tr in range(2):
                for hi in range(3):
                    out.append((si, ti, tr, hi))
    return np.array(out, np.int64)


def combo_label(c):
    si, ti, tr, hi = c
    tp = 'none' if ti == 0 else f'{TPS[ti] * 10:g}'
    return f'TP{tp}/SL{STOPS[si] * 10:g}/{"trail" if tr else "notrail"}/{HOLDS[hi]}h'


def mins(s):
    return np.int64(pd.Timestamp(s, tz='UTC').value // 60_000_000_000)


class Table:
    def __init__(self):
        with open(f'{Z}/sig/all.pkl', 'rb') as f:
            d = pickle.load(f)
        self.coins = d['coins']
        self.sig = d['sig']
        parts = [np.load(f'{Z}/out/{c}.npz') for c in self.coins]
        self.n = np.array([len(p['t']) for p in parts])
        self.off = np.concatenate([[0], np.cumsum(self.n)[:-1]])
        self.t = np.concatenate([p['t'] for p in parts])
        self.f = {}
        for sd in 'LS':
            for k in ['ks', 'fs', 'kt', 'krc', 'frc', 'src', 'kro', 'fro', 'ch', 'kend', 'rend']:
                self.f[f'{sd}_{k}'] = np.concatenate([p[f'{sd}_{k}'] for p in parts])
        yr = pd.DatetimeIndex(pd.to_datetime(self.t, unit='m', utc=True)).year.to_numpy()
        self.year = (yr - 2021).astype(np.int8)

    def gather(self, coin, e, side, trail_mode='C'):
        g = self.off[coin] + e
        L = side == 1
        out = {}
        for k in ['ks', 'fs', 'kt', 'ch', 'kend', 'rend']:
            a, b = self.f[f'L_{k}'], self.f[f'S_{k}']
            out[k] = np.where(L[:, None] if a.ndim == 2 else L, a[g], b[g])
        if trail_mode == 'C':
            kr = np.where(L, self.f['L_krc'][g], self.f['S_krc'][g])
            fr = np.where(L, self.f['L_frc'][g], self.f['S_frc'][g])
            sr = np.where(L, self.f['L_src'][g], self.f['S_src'][g])
        else:
            kr = np.where(L, self.f['L_kro'][g], self.f['S_kro'][g])
            fr = np.where(L, self.f['L_fro'][g], self.f['S_fro'][g])
            sr = np.zeros(len(g), bool)
        out['kr'], out['fr'], out['sr'] = kr, fr, sr
        out['g'] = g
        return out

    def select(self, tf, var, side, regime, period):
        """side: 'long'|'short'|'both'; regime: 'none'|'btc'|'coin'|'both'."""
        coin, e, sd, fl = self.sig[(tf, var)]
        m = np.ones(len(e), bool)
        if side == 'long':
            m &= sd == 1
        elif side == 'short':
            m &= sd == -1
        need = {'none': 0, 'btc': 1, 'coin': 2, 'both': 3}[regime]
        m &= (fl & need) == need
        a, b = PERIODS[period]
        t = self.t[self.off[coin] + e]
        m &= (t >= mins(a)) & (t < mins(b))
        coin, e, sd = coin[m], e[m], sd[m]
        if side == 'both' and len(e):
            key = coin.astype(np.int64) * 10**8 + e
            u, cnt = np.unique(key, return_counts=True)
            dup = np.isin(key, u[cnt > 1])
            coin, e, sd = coin[~dup], e[~dup], sd[~dup]
        return coin, e, sd


@nb.njit(cache=True)
def _outcome(si, ti, tr, hi, ks, fs, kt, kr, fr, sr, ch, kend, rend):
    """→ (gross, k, reason) reason 0=tp 1=stop 2=trail 3=time 4=dataend"""
    BIG = 100000
    HS = (96, 288, 1344)
    k_s = ks[si] if ks[si] >= 0 else BIG
    k_t = BIG
    if ti > 0:
        k_t = kt[ti - 1] if kt[ti - 1] >= 0 else BIG
    k_r = BIG
    if tr == 1 and kr >= 0:
        k_r = kr
    kH = HS[hi] - 1
    kmin = min(k_s, min(k_t, k_r))
    if kmin <= kH and kmin < BIG:
        if k_r == kmin and not sr:
            return fr, k_r, 2
        if k_s == kmin:
            return fs[si], k_s, 1
        if k_t == kmin:
            tpv = (0.0, 0.01, 0.02, 0.04)[ti]
            return tpv, k_t, 0
        return fr, k_r, 2
    if kH <= kend:
        return ch[hi], kH, 3
    return rend, kend, 4


@nb.njit(cache=True)
def margin(gross, k):
    if gross <= -0.095 + 1e-6:
        return -1.0
    m = 10.0 * (gross - 0.0014 - 0.0001 / 32 * (k + 1))
    return max(m, -1.0)


@nb.njit(cache=True)
def eval_combos(cmb, coin, e, year, ks, fs, kt, kr, fr, sr, ch, kend, rend, ncoin):
    nc = len(cmb)
    st = np.zeros((nc, 9))       # n, sum, sumsq, wins, gp, gl, liq, holdbars, maxdd(seq)
    pc = np.zeros((nc, ncoin))
    py = np.zeros((nc, 7))
    for c in range(nc):
        si, ti, tr, hi = cmb[c, 0], cmb[c, 1], cmb[c, 2], cmb[c, 3]
        cur = -1
        nxt = -1
        for j in range(len(e)):
            if coin[j] != cur:
                cur = coin[j]
                nxt = -1
            if e[j] < nxt:
                continue
            g, k, rs = _outcome(si, ti, tr, hi, ks[j], fs[j], kt[j], kr[j], fr[j], sr[j], ch[j], kend[j], rend[j])
            m = margin(g, k)
            nxt = e[j] + k + 1
            st[c, 0] += 1
            st[c, 1] += m
            st[c, 2] += m * m
            if m > 0:
                st[c, 3] += 1
                st[c, 4] += m
            else:
                st[c, 5] -= m
            if m <= -0.999:
                st[c, 6] += 1
            st[c, 7] += k + 1
            pc[c, coin[j]] += m
            py[c, year[j]] += m
    return st, pc, py


@nb.njit(cache=True)
def trades_one(si, ti, tr, hi, coin, e, ks, fs, kt, kr, fr, sr, ch, kend, rend):
    n = len(e)
    take = np.zeros(n, np.bool_)
    M = np.zeros(n)
    K = np.zeros(n, np.int64)
    R = np.zeros(n, np.int8)
    G = np.zeros(n)
    cur = -1
    nxt = -1
    for j in range(n):
        if coin[j] != cur:
            cur = coin[j]
            nxt = -1
        g, k, rs = _outcome(si, ti, tr, hi, ks[j], fs[j], kt[j], kr[j], fr[j], sr[j], ch[j], kend[j], rend[j])
        M[j] = margin(g, k)
        K[j] = k
        R[j] = rs
        G[j] = g
        if e[j] < nxt:
            continue
        take[j] = True
        nxt = e[j] + k + 1
    return take, M, K, R, G


def summarize(st, pc, py, active_coins):
    n = st[:, 0]
    mean = st[:, 1] / np.maximum(n, 1)
    var = st[:, 2] / np.maximum(n, 1) - mean ** 2
    tt = mean / np.sqrt(np.maximum(var, 1e-12) / np.maximum(n, 1))
    df = pd.DataFrame(dict(n=n.astype(int), avg=mean, t=tt, win=st[:, 3] / np.maximum(n, 1),
                           pf=st[:, 4] / np.maximum(st[:, 5], 1e-9), liq=st[:, 6].astype(int),
                           hold_h=st[:, 7] / np.maximum(n, 1) / 4))
    traded = (pc != 0)
    df['coins_pos'] = (pc > 0).sum(1)
    df['coins_n'] = traded.sum(1)
    for y in range(py.shape[1]):
        if py[:, y].any():
            df[f'y{2021 + y}'] = py[:, y]
    return df
