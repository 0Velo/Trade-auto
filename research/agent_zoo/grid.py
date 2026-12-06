"""agent_zoo 1단계: 학습 구간(2021-03 ~ 2023-12) 전체 격자. 진입 설정 × 청산 72개. 보수적 트레일링 체결."""
import sys
import time

import numpy as np
import pandas as pd

import zoolib as Z

OUTF = '/home/user/bitback-signal/results/agent_zoo/train_all.csv.gz'


def run(period='train', keys=None, sides=('long', 'short', 'both'), regimes=('none', 'btc', 'coin', 'both'), trail_mode='C'):
    T = Z.Table()
    cmb = Z.combos()
    keys = keys or sorted(T.sig.keys())
    rows = []
    t0 = time.time()
    for ki, (tf, var) in enumerate(keys):
        for side in sides:
            for reg in regimes:
                coin, e, sd = T.select(tf, var, side, reg, period)
                if len(e) < 30:
                    continue
                G = T.gather(coin, e, sd, trail_mode)
                yr = T.year[G['g']]
                st, pc, py = Z.eval_combos(cmb, coin.astype(np.int64), e.astype(np.int64), yr.astype(np.int64), G['ks'], G['fs'], G['kt'],
                                           G['kr'], G['fr'], G['sr'], G['ch'], G['kend'], G['rend'], len(T.coins))
                df = Z.summarize(st, pc, py, None)
                df['tf'], df['var'], df['side'], df['regime'] = tf, var, side, reg
                df['si'], df['ti'], df['tr'], df['hi'] = cmb[:, 0], cmb[:, 1], cmb[:, 2], cmb[:, 3]
                df['nsig'] = len(e)
                rows.append(df)
        if ki % 10 == 0:
            print(ki, len(keys), tf, var, f'{time.time() - t0:.0f}s', flush=True)
    return pd.concat(rows, ignore_index=True)


if __name__ == '__main__':
    a = run()
    a.to_csv(OUTF, index=False)
    print('rows', len(a))
