"""최종 후보(finalists.json, 최종 구간 보기 전에 고정)를 학습/검증/최종 3구간에 한 번 돌림.
비교용 기준선: 같은 청산 규칙으로 '아무 봉에서나 롱' (조건 없음) — 상승장 베타인지 확인용."""
import json
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_meme')
from common import (FINAL, NEW_ADDED, MEME, TRAIN, TRAIN_COINS, VAL, coins, entry_signal, features, load,  # noqa: E402
                    period_idx, sim, summarize)

OUT = '/home/user/bitback-signal/results/agent_meme'
FIN = json.load(open(f'{OUT}/finalists.json'))
PER = {'학습': TRAIN, '검증': VAL, '최종': FINAL}


def run(cfg, baseline=False):
    rows = []
    for s in coins():
        df = load(s)
        f = features(df)
        o, h, l, c = (df[k].to_numpy() for k in ('open', 'high', 'low', 'close'))
        side = -1 if cfg['side'] == 'short' else 1
        sg = f['ok'].copy() if baseline else entry_signal(f, cfg['kind'], side, cfg['n'], cfg['thr'], cfg['vol'], cfg['conf'])
        first = df.index[0]
        for pn, p in PER.items():
            i0, i1 = period_idx(df.index, p)
            if i1 <= i0:
                continue
            ii, r, b, x = sim(o, h, l, c, sg, side, cfg['tp'], cfg['sl'], cfg['hold'], i0, i1)
            for a, rr, bb, xx in zip(ii, r, b, x):
                rows.append((s, pn, df.index[a], df.index[min(a + bb, len(df) - 1)], rr, bb, xx,
                             (df.index[a] - first).days))
    return pd.DataFrame(rows, columns=['coin', 'period', 'time', 'exit_time', 'ret', 'bars', 'reason', 'age_days'])


def table(tr):
    out = []
    first = {s: load(s).index[0] for s in coins()}
    oos = [s for s, t in first.items() if t >= pd.Timestamp('2024-01-01', tz='UTC')]
    groups = {'전체': None, '학습코인8': lambda d: d.coin.isin(TRAIN_COINS), '나머지': lambda d: ~d.coin.isin(TRAIN_COINS),
              '밈코인': lambda d: d.coin.isin(MEME), '신규추가10': lambda d: d.coin.isin(NEW_ADDED),
              '학습데이터없는코인': lambda d: d.coin.isin(oos), '상장 90일 이내': lambda d: d.age_days < 90}
    for pn in PER:
        d = tr[tr.period == pn]
        for g, fn in groups.items():
            dd = d if fn is None else d[fn(d)]
            out.append(dict(period=pn, group=g, **summarize(dd)))
    return pd.DataFrame(out), oos


def main():
    lines = []
    for cfg in FIN:
        tr = run(cfg)
        tr.to_csv(f'{OUT}/final_trades_{cfg["name"]}.csv.gz', index=False)
        t, oos = table(tr)
        base = run(cfg, baseline=True)
        b = pd.DataFrame([dict(period=pn, group='기준선(아무때나 롱)', **summarize(base[base.period == pn])) for pn in PER])
        t = pd.concat([t, b])
        t.to_csv(f'{OUT}/final_{cfg["name"]}.csv', index=False)
        pc = tr[tr.period == '최종'].groupby('coin').ret.agg(['count', 'sum', 'mean'])
        pc.to_csv(f'{OUT}/final_percoin_{cfg["name"]}.csv')
        lines.append(f'## {cfg["name"]} {cfg}\n' + t.to_string(index=False, float_format=lambda v: f'{v:.4f}'))
        lines.append(f'학습데이터 없는 코인: {oos}')
    open(f'{OUT}/final_tables.txt', 'w').write('\n\n'.join(lines) + '\n')
    print('\n\n'.join(lines))


if __name__ == '__main__':
    main()
