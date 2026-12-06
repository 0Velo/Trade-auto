"""agent_short: 46코인 15분 패널 + 타임프레임별(15m/1h/4h) 지표를 공통 시간축에 계산해 캐시.

- 15m 전역 index G: 2021-01-01 00:00 UTC 부터 15분 간격. 상장 전 / 데이터 끝 이후 NaN.
  상장 기간 안 짧은 공백은 직전 종가로 채움 (o=h=l=c=직전종가, vol=0).
- tf 봉 m (시가 t) 의 지표값은 그 봉 마감 시각 t+tf 에만 사용 가능 → 진입 15m index = (t+tf)/15m.
- 코인/비트 4시간 EMA200 이격: 마지막으로 '마감된' 4시간봉 기준 (tf 봉 마감 시각 T 에서 4h 봉 floor(T/4h)-1).
- 비트 SMA 국면: 같은 tf 의 BTC 종가 > 최근 n 봉 단순평균(현재 봉 포함) → +1, 아니면 -1 (봇 sma_regime 과 동일).
- 하루 변동성: 같은 tf 로그수익률 7일 rolling std(ddof=1, min_periods=ceil(0.446n)) × sqrt(하루 봉 수) × 100 (봇과 동일).
- 24h 등락: close/close[-하루봉수]-1 (%). 24h 거래대금: 15m quote_volume 96봉 합 (현물 기준 근사).
"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/scripts')
from engine import ema, rsi  # noqa: E402

DATA = '/home/user/bitback-signal/data'
CACHE = '/tmp/claude-0/s/731068033141/scratchpad/short'
COINS = ['AAVE', 'ADA', 'APT', 'ARB', 'ATOM', 'AVAX', 'BNB', 'BOME', 'BONK', 'BTC', 'DOGE', 'DOT', 'ENA', 'ETH', 'FET',
         'FIL', 'FLOKI', 'GALA', 'ICP', 'JASMY', 'JUP', 'LDO', 'LINK', 'LTC', 'MEME', 'NEAR', 'NOT', 'OP', 'ORDI',
         'PENDLE', 'PEPE', 'PYTH', 'RUNE', 'SEI', 'SHIB', 'SOL', 'STRK', 'SUI', 'TAO', 'TIA', 'TON', 'TRX', 'WIF', 'WLD',
         'XRP', 'ZK']
T0 = pd.Timestamp('2021-01-01', tz='UTC')
G = pd.date_range('2021-01-01', '2026-11-29', freq='15min', tz='UTC', inclusive='left')
TFS = {'15m': 1, '1h': 4, '4h': 16}       # 15m 봉 몇 개
SMA_DAYS = {'15m': [7], '1h': [20, 40], '4h': [20, 50, 100]}   # 봇 kline_limit 1000 안에 들어가는 값만


def load15(sym):
    d = pd.read_csv(f'{DATA}/{sym}USDT_15m.csv.gz', index_col=0, parse_dates=True)
    d = d[~d.index.duplicated()].sort_index()
    d = d.reindex(pd.date_range(d.index[0], d.index[-1], freq='15min'))
    cl = d.close.ffill()
    for f in ('open', 'high', 'low'):
        d[f] = d[f].fillna(cl)
    d['close'] = cl
    d['volume'] = d.volume.fillna(0)
    d['quote_volume'] = d.quote_volume.fillna(0)
    return d.reindex(G)


def feats(d, k):
    """d: 전역 15m 프레임 (NaN 포함). k: tf 의 15m 봉 수. 반환: tf 프레임의 지표 (tf 전역 index)."""
    if k == 1:
        b = d[['open', 'high', 'low', 'close', 'volume']].copy()
    else:
        g = d.resample(f'{15 * k}min', origin=T0)
        b = pd.DataFrame({'open': g.open.first(), 'high': g.high.max(), 'low': g.low.min(), 'close': g.close.last(),
                          'volume': g.volume.sum()})
        cnt = g.close.count()
        b[cnt < k] = np.nan
    v = b.dropna(subset=['close'])
    c = v.close
    per_day = 96 // k
    out = pd.DataFrame(index=v.index)
    out['close'] = c
    out['ema200'] = ema(c, 200)
    out['ema50'] = ema(c, 50)
    r14 = rsi(c, 14)
    out['rsi14'] = r14
    out['rsi14p'] = r14.shift()
    out['rsi2'] = rsi(c, 2)
    mid = c.rolling(20).mean()
    sd = c.rolling(20).std(ddof=0)
    out['bb_hi'] = mid + 2 * sd
    out['bb_lo'] = mid - 2 * sd
    for n in (20, 50):
        out[f'll{n}'] = v.low.rolling(n).min().shift()
        out[f'hh{n}'] = v.high.rolling(n).max().shift()
    out['vol'] = v.volume
    out['vavg20'] = v.volume.rolling(20).mean().shift()
    lr = np.log(c / c.shift())
    nn = per_day * 7
    out['dvol'] = lr.rolling(nn, min_periods=int(np.ceil(nn * 0.446))).std(ddof=1) * np.sqrt(per_day) * 100
    out['ret24'] = (c / c.shift(per_day) - 1) * 100
    out = out.reindex(b.index)
    return out


def main():
    import os
    os.makedirs(CACHE, exist_ok=True)
    C, N = len(COINS), len(G)
    p15 = np.full((5, C, N), np.nan, np.float64)
    qv24 = np.full((C, N), np.nan, np.float32)
    tfd = {tf: {} for tf in TFS}
    gap4 = None
    for ci, s in enumerate(COINS):
        d = load15(s)
        for j, f in enumerate(('open', 'high', 'low', 'close', 'volume')):
            p15[j, ci] = d[f].to_numpy()
        qv24[ci] = d.quote_volume.rolling(96, min_periods=96).sum().to_numpy()
        for tf, k in TFS.items():
            f = feats(d, k)
            for col in f.columns:
                if col not in tfd[tf]:
                    tfd[tf][col] = np.full((C, len(f)), np.nan, np.float32)
                tfd[tf][col][ci] = f[col].to_numpy()
        print(s, flush=True)
    # 4h EMA200 이격 (%) 전역 4h index
    g4 = (tfd['4h']['close'] / tfd['4h']['ema200'] - 1) * 100
    bi = COINS.index('BTC')
    np.savez(f'{CACHE}/p15.npz', p=p15, qv24=qv24, coins=np.array(COINS))
    for tf, k in TFS.items():
        M = tfd[tf]['close'].shape[1]
        # tf 봉 m 의 마감 시각(15m 단위) = (m+1)k → 마감된 4h 봉 = floor((m+1)k/16) - 1
        cl = (np.arange(M) + 1) * k
        j4 = cl // 16 - 1
        ok = j4 >= 0
        cg = np.full((C, M), np.nan, np.float32)
        cg[:, ok] = g4[:, j4[ok]]
        tfd[tf]['cgap4'] = cg
        tfd[tf]['bgap4'] = cg[bi][None, :].repeat(1, 0)
        # 24h 거래대금: 마감 직전 15m 봉 (index cl-1)
        q = np.full((C, M), np.nan, np.float32)
        ii = np.minimum(cl - 1, N - 1)
        q[:] = qv24[:, ii]
        tfd[tf]['qv24'] = q
        bc = pd.Series(tfd[tf]['close'][bi])
        for days in SMA_DAYS[tf]:
            n = int(round(days * 96 / k))
            m = bc.rolling(n, min_periods=n).mean()
            reg = np.where(m.isna(), 0, np.where(bc > m, 1, -1)).astype(np.int8)
            tfd[tf][f'bsma{days}'] = reg[None, :]
        np.savez(f'{CACHE}/tf_{tf}.npz', **tfd[tf])
        print(tf, M)


if __name__ == '__main__':
    main()
