"""BITBACK 시그널 백테스트 엔진 (현실적인 규칙).

- 신호: 마감된 봉 i 의 값으로만 계산 (미래 데이터 사용 안 함)
- 진입: 봉 i+1 시가 + 슬리피지
- 청산: 진입 때 정한 익절가 / 손절가. 한 봉에서 둘 다 닿으면 손절로 처리 (보수적)
        최대 보유 봉 수가 지나면 그 봉 종가에 청산
- 비용: 진입 · 청산 각각 cost (수수료 + 슬리피지)
- 한 코인에 포지션은 한 번에 하나
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

DATA = '/home/user/bitback-signal/data'


def load(sym: str, tf: str) -> pd.DataFrame:
    df = pd.read_csv(f'{DATA}/{sym}_{tf}.csv.gz', index_col=0, parse_dates=True)
    return df[['open', 'high', 'low', 'close', 'volume']].astype(float)


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(x: pd.Series, n: int) -> pd.Series:
    d = x.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100)


def atr(df: pd.DataFrame, n: int) -> pd.Series:
    pc = df.close.shift()
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    c = df.close
    out['ema50'] = ema(c, 50)
    out['ema200'] = ema(c, 200)
    out['rsi2'] = rsi(c, 2)
    out['rsi14'] = rsi(c, 14)
    out['atr'] = atr(df, 14)
    mid = c.rolling(20).mean()
    sd = c.rolling(20).std(ddof=0)
    out['mid'] = mid
    out['bb_lo'] = mid - 2 * sd
    out['bb_hi'] = mid + 2 * sd
    out['atr_pct'] = out['atr'] / c
    # ATR% 백분위 (최근 500봉) — 급변동 구간 걸러내기용
    out['atr_rank'] = out['atr_pct'].rolling(500, min_periods=200).rank(pct=True)
    return out


@dataclass(frozen=True)
class Rule:
    trigger: str = 'rsi2'        # rsi2 | rsi14 | bb
    level: float = 10            # rsi 기준 (bb는 무시)
    trend: str = 'ema200'        # ema200 | stack (ema50>ema200 & close>ema200) | none
    tp_atr: float = 1.0
    sl_atr: float = 3.0
    max_bars: int = 24
    side: str = 'long'           # long | both
    vol_cap: float = 1.0         # atr_rank 가 이 값 넘으면 진입 안 함 (1.0 = 끔)
    sl_pct: float = 0.0          # >0 이면 손절을 가격 % 로 (예: 9.5 = 10배 격리 청산가 근처)
    funding: float = 0.0         # 보유 1시간당 비용 (가격 비율). 펀딩비 근사
    tp_mode: str = 'atr'         # atr: 진입가 ± tp_atr×ATR | mid: 신호 봉의 볼린저 중앙선(20SMA)

    def label(self) -> str:
        t = {'rsi2': f'RSI2<{self.level:g}', 'rsi14': f'RSI14<{self.level:g}', 'bb': '볼린저 하단', 'any': '아무때나',
             'brk': f'{self.level:g}봉 돌파', 'pull': f'눌림 RSI14<{self.level:g}'}[self.trigger]
        tp = '중앙선' if self.tp_mode == 'mid' else f'{self.tp_atr:g}ATR'
        return f'{t} · 추세 {self.trend} · 익절 {tp} · 손절 {self.sl_atr:g}ATR · 최대 {self.max_bars}봉 · {self.side} · 변동성컷 {self.vol_cap:g}'


def signals(df: pd.DataFrame, ind: pd.DataFrame, r: Rule) -> tuple[np.ndarray, np.ndarray]:
    c = df.close
    if r.trigger == 'rsi2':
        lo, hi = ind.rsi2 < r.level, ind.rsi2 > 100 - r.level
    elif r.trigger == 'rsi14':
        lo, hi = ind.rsi14 < r.level, ind.rsi14 > 100 - r.level
    elif r.trigger == 'brk':           # 돌파: 종가가 직전 n봉 최고가 위 (숏은 최저가 아래)
        n = int(r.level)
        lo = c > df.high.rolling(n).max().shift()
        hi = c < df.low.rolling(n).min().shift()
    elif r.trigger == 'pull':          # 추세 눌림: RSI14 가 level 아래로 처음 내려온 봉
        lo = (ind.rsi14 < r.level) & (ind.rsi14.shift() >= r.level)
        hi = (ind.rsi14 > 100 - r.level) & (ind.rsi14.shift() <= 100 - r.level)
    elif r.trigger == 'any':
        lo = hi = pd.Series(True, index=c.index)
    else:
        lo, hi = c < ind.bb_lo, c > ind.bb_hi
    if r.trend == 'ema200':
        up, dn = c > ind.ema200, c < ind.ema200
    elif r.trend == 'stack':
        up = (c > ind.ema200) & (ind.ema50 > ind.ema200)
        dn = (c < ind.ema200) & (ind.ema50 < ind.ema200)
    else:
        up = dn = pd.Series(True, index=c.index)
    calm = ind.atr_rank.fillna(0) <= r.vol_cap
    ok = ind.atr.notna() & ind.ema200.notna()
    long_sig = (lo & up & calm & ok).to_numpy()
    short_sig = (hi & dn & calm & ok).to_numpy() if r.side == 'both' else np.zeros(len(c), bool)
    return long_sig, short_sig


def backtest(df: pd.DataFrame, ind: pd.DataFrame, r: Rule, cost: float = 0.0012,
             start: str | None = None, end: str | None = None) -> pd.DataFrame:
    """Returns one row per trade: entry/exit time, side, net return (fraction), reason, bars held."""
    o, h, l, c = (df[k].to_numpy() for k in ('open', 'high', 'low', 'close'))
    a = ind.atr.to_numpy()
    mid = ind['mid'].to_numpy()
    idx = df.index
    bar_h = (idx[1] - idx[0]).total_seconds() / 3600
    ls, ss = signals(df, ind, r)
    i0 = 0 if start is None else idx.searchsorted(pd.Timestamp(start, tz='UTC'))
    i1 = len(idx) - 1 if end is None else min(len(idx) - 1, idx.searchsorted(pd.Timestamp(end, tz='UTC')))
    trades = []
    i = i0
    n = len(idx)
    while i < i1:
        side = 1 if ls[i] else (-1 if ss[i] else 0)
        if side == 0:
            i += 1
            continue
        e = i + 1                      # next bar open
        if e >= n:
            break
        entry = o[e]
        if r.tp_mode == 'pct':
            tp = entry * (1 + side * r.tp_atr / 100)
        else:
            tp = entry + side * r.tp_atr * a[i] if r.tp_mode == 'atr' else mid[i]
        if (tp - entry) * side <= 0:   # target already reached at the open: no trade
            i += 1
            continue
        sl = entry * (1 - side * r.sl_pct / 100) if r.sl_pct > 0 else entry - side * r.sl_atr * a[i]
        last = min(n - 1, e + r.max_bars - 1)
        hh, ll = h[e:last + 1], l[e:last + 1]
        if side == 1:
            hit_sl, hit_tp = ll <= sl, hh >= tp
        else:
            hit_sl, hit_tp = hh >= sl, ll <= tp
        k_sl = np.argmax(hit_sl) if hit_sl.any() else 10**9
        k_tp = np.argmax(hit_tp) if hit_tp.any() else 10**9
        # gap through the stop at the open of a later bar → fill at that open
        if k_sl <= k_tp and k_sl < 10**9:
            k = k_sl
            px = sl
            if k > 0 and (o[e + k] - sl) * side < 0:
                px = o[e + k]
            reason = '손절'
        elif k_tp < 10**9:
            k = k_tp
            px = tp
            reason = '익절'
        else:
            k = last - e
            px = c[last]
            reason = '시간청산'
        gross = side * (px - entry) / entry
        net = gross - 2 * cost - r.funding * (k + 1) * bar_h
        trades.append((idx[i], idx[e], idx[e + k], side, entry, px, net, reason, k + 1, r.sl_atr * a[i] / entry))
        i = e + k + 1                  # flat again after the exit bar
    return pd.DataFrame(trades, columns=['signal', 'entry_time', 'exit_time', 'side', 'entry', 'exit', 'ret', 'reason', 'bars', 'slpct'])


def stats(t: pd.DataFrame, years: float | None = None) -> dict:
    if len(t) == 0:
        return dict(trades=0, win=np.nan, avg=np.nan, pf=np.nan, mdd=np.nan, maxloss_streak=0, per_month=0)
    r = t.ret.to_numpy()
    w = r > 0
    gains, losses = r[w].sum(), -r[~w].sum()
    eq = np.cumprod(1 + r)
    mdd = float((1 - eq / np.maximum.accumulate(eq)).max())
    streak = mx = 0
    for x in w:
        streak = 0 if x else streak + 1
        mx = max(mx, streak)
    span = years or max((t.exit_time.max() - t.entry_time.min()).days / 365.25, 1e-9)
    return dict(trades=len(r), win=float(w.mean()), avg=float(r.mean()), pf=float(gains / losses) if losses > 0 else np.inf,
                mdd=mdd, maxloss_streak=mx, per_month=len(r) / (span * 12), total=float(eq[-1] - 1),
                avg_win=float(r[w].mean()) if w.any() else np.nan, avg_loss=float(r[~w].mean()) if (~w).any() else np.nan)
