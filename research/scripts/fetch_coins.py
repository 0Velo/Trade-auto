"""바이낸스 현물 1분봉(공개 GitHub 데이터셋) → 15분/1시간/4시간봉. 원본은 처리 후 지워요."""
import subprocess, shutil, sys, time, glob, os
import pandas as pd
COINS = sys.argv[1].split(',')
YEARS = ['2021', '2022', '2023', '2024', '2025', '2026']
RAW, OUT = '/home/user/raw', '/home/user/bitback-signal/data'
AGG = {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum', 'quote_volume': 'sum'}
for c in COINS:
    t = time.time(); sym = f'{c}USDT'; d = f'{RAW}/{sym}'
    if os.path.exists(f'{OUT}/{sym}_1h.csv.gz'):
        print(sym, '이미 있음', flush=True); continue
    shutil.rmtree(d, ignore_errors=True)
    r = subprocess.run(['git', 'clone', '-q', '--depth', '1', '--filter=blob:none', '--no-checkout',
                        f'https://github.com/parshant231234-eng/{sym}-Historical-Data', d], capture_output=True, text=True)
    if r.returncode:
        print(sym, '클론 실패', r.stderr[-200:], flush=True); continue
    subprocess.run(['git', '-C', d, 'sparse-checkout', 'set', '--no-cone'] + [f'/1m/{y}/' for y in YEARS], capture_output=True)
    r = subprocess.run(['git', '-C', d, 'checkout', '-q'], capture_output=True, text=True)
    files = sorted(glob.glob(f'{d}/1m/*/*/*.csv'))
    if not files:
        print(sym, '파일 없음', r.stderr[-200:], flush=True); shutil.rmtree(d, ignore_errors=True); continue
    df = pd.concat(pd.read_csv(f, usecols=['timestamp', 'open', 'high', 'low', 'close', 'volume', 'quote_volume']) for f in files)
    df = df.drop_duplicates('timestamp').sort_values('timestamp')
    # some datasets switched to microseconds in 2025 (Binance Vision change)
    ts = df.timestamp.astype('int64')
    ts = ts.where(ts < 10**14, ts // 1000)
    df.index = pd.to_datetime(ts, unit='ms', utc=True)
    df = df.drop(columns='timestamp')
    for tf, name in (('15min', '15m'), ('1h', '1h'), ('4h', '4h')):
        b = df.resample(tf, label='left', closed='left').agg(AGG).dropna()
        b.to_csv(f'{OUT}/{sym}_{name}.csv.gz')
    gaps = int((df.index.to_series().diff().dt.total_seconds() > 3600).sum())
    print(f'{sym}: {df.index[0]:%Y-%m-%d} ~ {df.index[-1]:%Y-%m-%d} 1분봉 {len(df):,}개, 1시간 넘는 공백 {gaps}개, {time.time() - t:.0f}초', flush=True)
    shutil.rmtree(d, ignore_errors=True)
print('끝', flush=True)
