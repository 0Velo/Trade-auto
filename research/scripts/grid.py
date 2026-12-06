"""학습 구간(2021~2023)에서만 규칙 후보를 찾아요. 결과: results/grid_{tf}.csv"""
import itertools, sys, os
from multiprocessing import Pool
import pandas as pd, numpy as np
sys.path.insert(0, os.path.dirname(__file__))
from engine import load, indicators, Rule, backtest, stats
TF = sys.argv[1]; COINS = sys.argv[2].split(','); END = '2024-01-01'
DATA = {}
def init():
    for c in COINS:
        df = load(f'{c}USDT', TF); DATA[c] = (df, indicators(df))
TRIG = [('rsi2', 5), ('rsi2', 10), ('rsi2', 15), ('rsi14', 25), ('rsi14', 30), ('rsi14', 35), ('bb', 0)]
GRID = [Rule(t, lv, tr, tp, sl, mb, sd, vc, 'atr') for (t, lv), tr, tp, sl, mb, sd, vc in itertools.product(
    TRIG, ['ema200', 'stack'], [0.5, 0.75, 1.0, 1.5], [2.0, 3.0, 4.0], [24, 48], ['long', 'both'], [1.0, 0.9])]
GRID += [Rule(t, lv, tr, 0, sl, mb, sd, vc, 'mid') for (t, lv), tr, sl, mb, sd, vc in itertools.product(
    TRIG, ['ema200', 'stack', 'none'], [1.5, 2.0, 3.0, 4.0], [24, 48], ['long', 'both'], [1.0, 0.9])]
def run(r):
    ts = [backtest(*DATA[c], r, start='2021-03-01', end=END).assign(coin=c) for c in COINS]
    t = pd.concat(ts)
    s = stats(t, years=2.83 * len(COINS))
    per = [stats(x)['win'] if len(x) else np.nan for x in ts]
    return dict(rule=r.label(), **{k: getattr(r, k) for k in r.__dataclass_fields__}, **s, worst_coin_win=np.nanmin(per))
if __name__ == '__main__':
    with Pool(4, initializer=init) as p:
        rows = p.map(run, GRID, chunksize=8)
    os.makedirs('/home/user/bitback-signal/results', exist_ok=True)
    df = pd.DataFrame(rows); df.to_csv(f'/home/user/bitback-signal/results/grid_{TF}.csv', index=False)
    ok = df[(df.win >= 0.80) & (df.trades >= 100 * len(COINS) / 8)].sort_values('avg', ascending=False)
    pd.set_option('display.width', 250); pd.set_option('display.max_colwidth', 90)
    print(f'[{TF}] 후보 {len(df)}개 중 승률 80%↑ & 거래 충분: {len(ok)}개, 그중 평균수익 플러스: {(ok.avg > 0).sum()}개')
    print(ok.head(12)[['rule', 'trades', 'win', 'avg', 'pf', 'mdd', 'maxloss_streak', 'worst_coin_win']].to_string(index=False))
    print('\n참고: 승률 상관없이 평균수익 상위')
    print(df.sort_values('avg', ascending=False).head(5)[['rule', 'trades', 'win', 'avg', 'pf', 'mdd']].to_string(index=False))
