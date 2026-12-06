"""현재 실전 전략 (agent_winrate B '강세장 눌림 롱') 신호를 zoo 프레임으로 재구성.
롱. 15m RSI14<25, 코인 4h 종가 >= 4h EMA200 +5%, BTC 4h >= EMA200 +5%, 0.095/일변동성(28일) <= 2.0, 24h 등락 > -8%. 익절 +1%, 손절 없음(청산 -9.5%), 24h."""
import numpy as np
import pandas as pd
import zoolib as Z

WR = '/tmp/claude-0/s/731068033141/scratchpad/wr'
COMBO = (3, 1, 0, 0)


def signals(T, period):
    cs, es = [], []
    for ci, c in enumerate(T.coins):
        try:
            x = pd.read_pickle(f'{WR}/{c}.pkl')
        except FileNotFoundError:
            continue
        x = x[x.side == 1]
        m = (x.rsi14 < 25) & (x.h4_dema200 > 0.05) & (x.btc_h4_dema200 > 0.05) & (0.095 / x.dsig <= 2.0) & (x.r24h > -0.08)
        x = x[m]
        cs.append(np.full(len(x), ci, np.int16)); es.append((x.i.to_numpy() + 1).astype(np.int32))
    coin, e = np.concatenate(cs), np.concatenate(es)
    a, b = Z.PERIODS[period]
    t = T.t[T.off[coin] + e]
    k = (t >= Z.mins(a)) & (t < Z.mins(b)) & (e < T.n[coin])
    coin, e = coin[k], e[k]
    o = np.lexsort((e, coin))
    return coin[o], e[o], np.ones(len(e), np.int8)
