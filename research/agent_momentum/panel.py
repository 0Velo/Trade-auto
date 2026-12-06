"""1h 패널 만들기: 36코인 (프로토콜 고정 목록) 을 공통 1시간 index 로 정렬.
결측 봉(상장 전/상폐 후)은 NaN, 상장 기간 안의 짧은 공백은 직전 종가로 채움 (o=h=l=c=직전종가, vol=0).
"""
import numpy as np
import pandas as pd

DATA = '/home/user/bitback-signal/data'
OUT = '/home/user/bitback-signal/research/agent_momentum/cache/panel_1h.npz'
COINS = ['AAVE', 'ADA', 'APT', 'ARB', 'ATOM', 'AVAX', 'BNB', 'BONK', 'BTC', 'DOGE', 'DOT', 'ENA', 'ETH', 'FET', 'FIL',
         'FLOKI', 'GALA', 'ICP', 'JASMY', 'LDO', 'LINK', 'LTC', 'NEAR', 'OP', 'PENDLE', 'RUNE', 'SEI', 'SHIB', 'SOL',
         'SUI', 'TAO', 'TIA', 'TON', 'TRX', 'WIF', 'XRP']
TRAIN8 = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX']

import sys

if __name__ == '__main__':
    TF = sys.argv[1] if len(sys.argv) > 1 else '1h'
    FQ = {'1h': 'h', '15m': '15min'}[TF]
    OUT = OUT.replace('1h', TF)
    idx = pd.date_range('2021-01-01', '2026-11-29', freq=FQ, tz='UTC', inclusive='left')
    arr = np.full((5, len(COINS), len(idx)), np.nan)
    for k, c in enumerate(COINS):
        d = pd.read_csv(f'{DATA}/{c}USDT_{TF}.csv.gz', index_col=0, parse_dates=True)
        d = d[~d.index.duplicated()]
        d = d.reindex(pd.date_range(d.index[0], d.index[-1], freq=FQ))
        cl = d.close.ffill()
        for f in ('open', 'high', 'low'):
            d[f] = d[f].fillna(cl)
        d['close'] = cl
        d['volume'] = d.volume.fillna(0)
        d = d.reindex(idx)
        for j, f in enumerate(('open', 'high', 'low', 'close', 'volume')):
            arr[j, k] = d[f].to_numpy()
    np.savez(OUT, arr=arr.astype(np.float32) if TF == '15m' else arr, coins=np.array(COINS))
    print(arr.shape, np.isfinite(arr[3]).sum(1))
