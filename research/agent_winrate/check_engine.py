"""내 시뮬레이터가 engine.backtest 와 같은 거래를 내는지 확인 (학습 구간, BTC/DOGE, RSI14<30 + EMA200, both, TP1% 청산9.5%, 30일)."""
import sys
sys.path.insert(0, '/home/user/bitback-signal/scripts'); sys.path.insert(0, '/home/user/bitback-signal/research/agent_winrate')
import numpy as np
from engine import Rule, backtest, indicators, load
import wrlib as W
a = W.load_all()
for c in ['BTC', 'DOGE']:
    df = load(f'{c}USDT', '15m'); ind = indicators(df)
    r = Rule('rsi14', 30, 'ema200', 1.0, 0, 2880, 'both', 1.0, sl_pct=9.5, funding=0.0000125, tp_mode='pct')
    e = backtest(df, ind, r, cost=0.0007, start='2021-03-01', end='2024-01-01')
    em = np.maximum(e.ret * 10, -1)
    pm = W.period_mask(a, 'train') & (a.coin == c).to_numpy()
    mask = pm & (a.s_rsi14 < 30).to_numpy() & (a.s_dema200 > 0).to_numpy()
    t = W.trades(a, mask, W.outcome(a, 2, 7, 5))
    print(c, 'engine', len(e), (em > 0).mean().round(4), (e.reason == '손절').sum(), em.mean().round(4),
          '| mine', len(t), round((t.m > 0).mean(), 4), (t.reason == 1).sum(), round(t.m.mean(), 4))
