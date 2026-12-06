"""agent_meme 공용: 코인 목록, 특징(펌프/덤프/과열), numba 백테스트 (프로토콜 체결 규칙 그대로).

체결 규칙
- 신호: 마감된 봉 i 값만 사용 (모든 rolling 은 과거~i 까지, 기준값은 shift 로 과거만)
- 진입: i+1 봉 시가
- 한 봉에서 익절·손절 둘 다 닿으면 손절. 손절선 갭 통과 시 그 봉 시가 체결
- 비용 0.07% × 2, 펀딩 0.01%/8h (롱·숏 모두 비용)
- 10배 격리: 가격 -9.5% (숏 +9.5%) 닿거나 넘어서 체결되면 증거금 -100%
- 증거금 수익 = 가격 순수익 × 10, 최저 -100%
- 코인당 동시 1포지션 (청산 봉 다음 봉부터 새 신호)
"""
from __future__ import annotations

import glob
import os

import numba as nb
import numpy as np
import pandas as pd

DATA = '/home/user/bitback-signal/data'
COST = 0.0007
FUND_H = 0.0001 / 8
LEV = 10.0
LIQ = 0.095
TRAIN = ('2021-03-01', '2024-01-01')
VAL = ('2024-01-01', '2025-07-01')
FINAL = ('2025-07-01', '2030-01-01')
TRAIN_COINS = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']
MEME = ['DOGE', 'SHIB', 'PEPE', 'FLOKI', 'BONK', 'WIF', 'BOME', 'MEME', 'NOT']
NEW_ADDED = ['PEPE', 'BOME', 'MEME', 'NOT', 'ORDI', 'WLD', 'JUP', 'PYTH', 'STRK', 'ZK']


def coins() -> list[str]:
    return sorted(os.path.basename(p)[:-len('USDT_1h.csv.gz')] for p in glob.glob(f'{DATA}/*USDT_1h.csv.gz'))


def load(sym: str, tf: str = '1h') -> pd.DataFrame:
    df = pd.read_csv(f'{DATA}/{sym}USDT_{tf}.csv.gz', index_col=0, parse_dates=True)
    return df[['open', 'high', 'low', 'close', 'volume']].astype(float)


NS = (1, 4, 12, 24)
LS = (24, 72, 168)


def features(df: pd.DataFrame) -> dict:
    """모든 값은 봉 i 마감 시점까지의 정보만 사용."""
    c, v = df.close, df.volume
    lr = np.log(c).diff()
    sig = lr.rolling(720, min_periods=240).std().shift(1)          # 과거 30일 1h 변동성 (i 제외)
    vmed = v.rolling(720, min_periods=240).median()                # 과거 30일 중앙 거래량
    f = {'sig': sig.to_numpy()}
    for n in NS:
        r = np.log(c / c.shift(n))
        f[f'r{n}'] = (np.exp(r) - 1).to_numpy()
        f[f'z{n}'] = (r / (sig * np.sqrt(n))).to_numpy()
        f[f'vr{n}'] = (v.rolling(n).sum() / (n * vmed.shift(n))).to_numpy()   # 최근 n봉 거래량 / 직전 30일 중앙값
    pc = c.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    a14 = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    for L in LS:
        f[f'dev{L}'] = ((c - c.rolling(L).mean()) / a14).to_numpy()
    f['red'] = (c < df.open).to_numpy()
    f['green'] = (c > df.open).to_numpy()
    f['ok'] = sig.notna().to_numpy()
    return f


def entry_signal(f: dict, kind: str, side: int, n: int, thr: float, vol: float, confirm: int) -> np.ndarray:
    """kind: 'abs' (n봉 수익률 ±thr%), 'z' (n봉 로그수익/(σ√n) ±thr), 'dev' (종가-SMA_n)/ATR14 ±thr.
    side=-1: 급등 뒤 숏, side=+1: 급락 뒤 롱. confirm=1: 조건은 i-1 봉, i 봉이 반대색(되돌림 시작)."""
    if kind == 'abs':
        x = f[f'r{n}'] * 100
    elif kind == 'z':
        x = f[f'z{n}']
    else:
        x = f[f'dev{n}']
    ext = (x >= thr) if side == -1 else (x <= -thr)
    ext = np.nan_to_num(ext, nan=0).astype(bool)
    if vol > 0:
        vn = n if kind != 'dev' else 4
        vr = np.nan_to_num(f[f'vr{vn}'], nan=0)
        ext &= vr >= vol
    if confirm:
        prev = np.zeros_like(ext)
        prev[1:] = ext[:-1]
        ext = prev & (f['red'] if side == -1 else f['green'])
    return ext & f['ok']


@nb.njit(cache=True)
def sim(o, h, l, c, sig, side, tp, sl, hold, i0, i1):
    """sig 가 True 인 봉 i (i0<=i<i1) 에서 신호 → i+1 시가 진입. tp, sl 은 가격 비율(0.01=1%).
    returns arrays: signal idx, margin return, bars held, reason(0 tp,1 sl,2 liq,3 time)"""
    n = len(o)
    out_i = np.empty(i1 - i0 + 1, np.int64)
    out_r = np.empty(i1 - i0 + 1, np.float64)
    out_b = np.empty(i1 - i0 + 1, np.int64)
    out_x = np.empty(i1 - i0 + 1, np.int64)
    m = 0
    i = i0
    while i < i1:
        if not sig[i]:
            i += 1
            continue
        e = i + 1
        if e + hold > n:
            break
        en = o[e]
        tpp = en * (1 + side * tp)
        slp = en * (1 - side * sl)
        liqp = en * (1 - side * LIQ)
        reason = 3
        px = c[e + hold - 1]
        k = hold - 1
        for j in range(hold):
            b = e + j
            if side == 1:
                hit_s = l[b] <= slp
                hit_t = h[b] >= tpp
            else:
                hit_s = h[b] >= slp
                hit_t = l[b] <= tpp
            if hit_s:
                px = slp
                if j > 0 and (o[b] - slp) * side < 0:
                    px = o[b]
                reason = 1
                k = j
                break
            if hit_t:
                px = tpp
                reason = 0
                k = j
                break
        gross = side * (px - en) / en
        if gross <= -LIQ + 1e-12 or (reason == 1 and sl >= LIQ - 1e-12):
            mr = -1.0
            reason = 2
        else:
            net = gross - 2 * COST - FUND_H * (k + 1)
            mr = max(-1.0, LEV * net)
        out_i[m] = i
        out_r[m] = mr
        out_b[m] = k + 1
        out_x[m] = reason
        m += 1
        i = e + k + 1
    return out_i[:m], out_r[:m], out_b[:m], out_x[:m]


def period_idx(index: pd.DatetimeIndex, p: tuple[str, str]) -> tuple[int, int]:
    return (int(index.searchsorted(pd.Timestamp(p[0], tz='UTC'))), int(index.searchsorted(pd.Timestamp(p[1], tz='UTC'))))


def summarize(tr: pd.DataFrame, frac: float = 0.05) -> dict:
    """tr: columns coin, time(signal), exit_time, ret(margin), bars, reason."""
    if len(tr) == 0:
        return dict(trades=0)
    r = tr.ret.to_numpy()
    g, ls = r[r > 0].sum(), -r[r <= 0].sum()
    pc = tr.groupby('coin').ret.sum()
    t = tr.sort_values('exit_time')
    eq = np.cumprod(1 + frac * t.ret.to_numpy())
    mdd = float((1 - eq / np.maximum.accumulate(eq)).max())
    return dict(trades=len(r), win=float((r > 0).mean()), liq=int((tr.reason == 2).sum()), avg=float(r.mean()),
                pf=float(g / ls) if ls > 0 else np.inf, plus=f'{int((pc > 0).sum())}/{len(pc)}',
                comp=float(eq[-1] - 1), mdd=mdd, hold_h=float(tr.bars.mean()))
