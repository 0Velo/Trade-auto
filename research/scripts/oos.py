"""아웃샘플 검증: 학습 때 고른 후보 규칙을 2024-01 ~ 끝까지, 전체 코인에 적용."""
import glob
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from engine import Rule, backtest, indicators, load, stats  # noqa: E402

TRAIN8 = {'BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX'}
CANDS = {
    'A 4h RSI14 양방향': ('4h', Rule('rsi14', 30, 'ema200', 0.75, 4, 48, 'both')),
    'B 4h 볼린저 SL3': ('4h', Rule('bb', 0, 'ema200', 0.75, 3, 48, 'long')),
    'C 4h 볼린저 SL4': ('4h', Rule('bb', 0, 'ema200', 0.75, 4, 48, 'long')),
    'D 1h RSI14 롱': ('1h', Rule('rsi14', 30, 'stack', 0.75, 3, 48, 'long')),
    'E 1h RSI14 양방향': ('1h', Rule('rsi14', 30, 'ema200', 0.75, 4, 48, 'both')),
}
coins = sorted(os.path.basename(p).replace('USDT_4h.csv.gz', '') for p in glob.glob('/home/user/bitback-signal/data/*USDT_4h.csv.gz'))
cache = {}


def run(tf, r, cost, start, end=None, only=None):
    allt, per = [], {}
    for c in coins:
        if only is not None and c not in only:
            continue
        if (c, tf) not in cache:
            df = load(f'{c}USDT', tf)
            cache[(c, tf)] = (df, indicators(df))
        df, ind = cache[(c, tf)]
        t = backtest(df, ind, r, cost=cost, start=start, end=end)
        if len(t):
            t['coin'] = c
            allt.append(t)
            per[c] = (len(t), (t.ret > 0).mean(), t.ret.mean())
    t = pd.concat(allt).sort_values('exit_time') if allt else pd.DataFrame()
    return t, per


rows = []
for name, (tf, r) in CANDS.items():
    for label, start, end, only, cost in [
        ('학습(8코인)', '2021-03-01', '2024-01-01', TRAIN8, 0.0012),
        ('검증 학습코인', '2024-01-01', None, TRAIN8, 0.0012),
        ('검증 새코인', '2024-01-01', None, set(coins) - TRAIN8, 0.0012),
        ('검증 전체', '2024-01-01', None, None, 0.0012),
        ('검증 전체 비용↑', '2024-01-01', None, None, 0.0020),
    ]:
        t, per = run(tf, r, cost, start, end, only)
        s = stats(t)
        # 포트폴리오 MDD 대신: 코인별로 같은 비중 1/N 씩 동시에 운용한다고 보고, 거래 수익을 1/N 로 합산
        n = len(only) if only else len(coins)
        eq = np.cumprod(1 + t.ret.to_numpy() / max(n, 1) * 3) if len(t) else np.array([1.0])  # 코인당 자금 3/N (최대 3개 동시 보유 가정)
        pmdd = float((1 - eq / np.maximum.accumulate(eq)).max())
        wins = [w for _, w, _ in per.values() if _ >= 10] if per else []
        rows.append(dict(규칙=name, 구간=label, 거래=s['trades'], 승률=s['win'], 평균=s['avg'], PF=s['pf'],
                         평균익=s.get('avg_win'), 평균손=s.get('avg_loss'), 연속손절=s['maxloss_streak'],
                         포트MDD=pmdd, 포트수익=float(eq[-1] - 1),
                         코인최저승률=min([w for k, w, a in per.values() if k >= 10], default=np.nan),
                         승률80미만코인=f"{sum(1 for k, w, a in per.values() if k >= 10 and w < .8)}/{sum(1 for k, w, a in per.values() if k >= 10)}"))
        if label == '검증 전체':
            pc = pd.DataFrame(per, index=['거래', '승률', '평균']).T.sort_values('평균')
            pc.to_csv(f'/home/user/bitback-signal/results/oos_percoin_{name[0]}.csv')
out = pd.DataFrame(rows)
out.to_csv('/home/user/bitback-signal/results/oos.csv', index=False)
pd.set_option('display.width', 250)
pd.set_option('display.max_columns', 20)
fmt = out.copy()
for k in ['승률', '평균', '평균익', '평균손', '포트MDD', '포트수익', '코인최저승률']:
    fmt[k] = (fmt[k] * 100).map(lambda x: f'{x:.1f}%' if k not in ('평균', '평균익', '평균손') else f'{x:.2f}%')
fmt['PF'] = fmt['PF'].map(lambda x: f'{x:.2f}')
print(f'코인 {len(coins)}개: {" ".join(coins)}')
print(fmt.to_string(index=False))
