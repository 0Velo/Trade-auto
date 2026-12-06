"""engine.backtest (15m, pct TP/SL) 와 zoo 커널의 거래 단위 비교."""
import sys
import numpy as np, pandas as pd
sys.path.insert(0, '/home/user/bitback-signal/scripts')
import engine as E
import zoolib as Z
T = Z.Table()
ci = T.coins.index('SOLUSDT')
df = E.load('SOLUSDT', '15m'); ind = E.indicators(df)
for tp, sl, si, ti in [(2, 5, 1, 2), (1, 3, 0, 1), (4, 7, 2, 3)]:
    r = E.Rule(trigger='rsi2', level=10, trend='ema200', tp_mode='pct', tp_atr=tp, sl_pct=sl, max_bars=96, side='both', funding=0.0001/8)
    bt = E.backtest(df, ind, r, cost=0.0007, start='2022-01-01', end='2023-01-01')
    # 같은 신호를 zoo 커널로: 진입 15m index
    ls, ss = E.signals(df, ind, r)
    ix = np.arange(len(df)); t = df.index
    m = (t >= '2022-01-01') & (t < '2023-01-01')
    eL = ix[ls & m] + 1; eS = ix[ss & m] + 1
    e = np.concatenate([eL, eS]); sd = np.concatenate([np.ones(len(eL)), -np.ones(len(eS))]).astype(np.int8)
    o = np.argsort(e, kind='stable'); e, sd = e[o], sd[o]
    coin = np.full(len(e), ci, np.int16)
    G = T.gather(coin, e, sd)
    take, M, K, R, Gr = Z.trades_one(si, ti, 0, 0, coin, e, G['ks'], G['fs'], G['kt'], G['kr'], G['fr'], G['sr'], G['ch'], G['kend'], G['rend'])
    # engine 기준 entry index 로 매칭
    be = df.index.get_indexer(bt.entry_time)
    pos = np.searchsorted(e, be)
    ok = (pos < len(e)) & (e[np.minimum(pos, len(e)-1)] == be)
    gz = Gr[pos[ok]]; ge = (bt.side * (bt.exit - bt.entry) / bt.entry).to_numpy()[ok]
    print(f'TP{tp} SL{sl}: engine {len(bt)} zoo-take {take.sum()} matched {ok.sum()} gross maxdiff {np.abs(gz-ge).max():.2e}',
          'bars diff', int(np.abs(K[pos[ok]] + 1 - bt.bars.to_numpy()[ok]).max()))
