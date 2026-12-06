"""46코인 15분 패널 (o,h,l,c,v,qv) + 4h 패널. 상장 기간 안 공백은 직전 종가로 채움(v=0), 상장 전/후 NaN."""
import glob, os
import numpy as np
import pandas as pd

DATA = '/home/user/bitback-signal/data'
OUT = '/home/user/bitback-signal/research/agent_rank/cache/panel.npz'
COINS = sorted({os.path.basename(p).split('USDT_')[0] for p in glob.glob(f'{DATA}/*USDT_15m.csv.gz')})

if __name__ == '__main__':
    idx = pd.date_range('2021-01-01', '2026-11-29', freq='15min', tz='UTC', inclusive='left')
    arr = np.full((6, len(COINS), len(idx)), np.nan)
    for k, c in enumerate(COINS):
        d = pd.read_csv(f'{DATA}/{c}USDT_15m.csv.gz', index_col=0, parse_dates=True)
        d = d[~d.index.duplicated()].sort_index()
        d = d.reindex(pd.date_range(d.index[0], d.index[-1], freq='15min'))
        cl = d.close.ffill()
        for f in ('open', 'high', 'low'):
            d[f] = d[f].fillna(cl)
        d['close'] = cl
        d['volume'] = d.volume.fillna(0)
        d['quote_volume'] = d.quote_volume.fillna(0)
        d = d.reindex(idx)
        for j, f in enumerate(('open', 'high', 'low', 'close', 'volume', 'quote_volume')):
            arr[j, k] = d[f].to_numpy()
        print(c, d.close.first_valid_index(), d.close.last_valid_index(), flush=True)
    # 4h
    f, C, N = arr.shape
    a = arr.reshape(f, C, N // 16, 16)
    import warnings
    warnings.simplefilter('ignore')
    b = np.empty((6, C, N // 16))
    b[0] = a[0, :, :, 0]; b[1] = np.nanmax(a[1], 2); b[2] = np.nanmin(a[2], 2); b[3] = a[3, :, :, -1]
    b[4] = np.nansum(a[4], 2); b[5] = np.nansum(a[5], 2)
    bad = np.isnan(a[3]).any(axis=2)
    b[:, bad] = np.nan
    np.savez(OUT, p15=arr[:4].astype(np.float64), b4=b, coins=np.array(COINS), t0=np.array([str(idx[0])]))
    print(arr.shape, b.shape)
