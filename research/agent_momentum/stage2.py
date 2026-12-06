"""2단계 (학습 구간만): 1단계 상위 신호 × 전체 청산 그리드.
사용: python stage2.py {0|1}  (작업 반으로 나눠 2프로세스)"""
import itertools
import json
import sys
import time

import pandas as pd

from core import load_panel, load_path15, period_idx, run, stats
from signals import Ctx, brk, tsm, xs

FN = {'xs': xs, 'tsm': tsm, 'brk': brk}
HOLD = {'xs': True, 'tsm': True, 'brk': False}

EXITS = []
for tp, sl, be, tr, mh in itertools.product([0, 1, 2, 3, 5], [2, 3, 5, 7], [None, (1, 0.2)],
                                            [None, (1.5, 0.5), (2, 1), (3, 1.5), (5, 2.5)], [24, 72, 168, 336]):
    e = dict(unit='pct', tp=tp, sl=sl, maxh=mh)
    if be:
        e.update(be_t=be[0], be_l=be[1])
    if tr:
        e.update(ta=tr[0], td=tr[1])
    EXITS.append(e)
for tp, sl, tr, mh in itertools.product([0, 1, 2], [1, 1.5, 2], [None, (1, 0.5), (1.5, 0.75)], [72, 168]):
    e = dict(unit='vol', tp=tp, sl=sl, maxh=mh)      # 일변동성 배수 (손절 최대 7%)
    if tr:
        e.update(ta=tr[0], td=tr[1])
    EXITS.append(e)


def top_signals(n_per=6):
    d = pd.read_csv('/home/user/bitback-signal/research/agent_momentum/cache/stage1_all.csv')
    d = d[(d.n >= 150) & (d.pf > 1.05) & (d.plus_frac >= .55) & (d.edge > 0)]
    out = []
    for f in ['xs', 'tsm', 'brk']:
        x = d[d.fam == f].sort_values('tstat', ascending=False).drop_duplicates('sig')
        out += [(f, s) for s in x.sig.head(n_per)]
    return out


if __name__ == '__main__':
    part = int(sys.argv[1])
    sigs = top_signals()[part::2]
    arr, t, coins = load_panel()
    ctx = Ctx(arr, coins)
    P = load_path15()
    i0, i1 = period_idx(t, 'train')
    rows = []
    t0 = time.time()
    for fam, sj in sigs:
        ent, hold = FN[fam](ctx, **json.loads(sj))
        for ex in EXITS:
            unit = ctx.unit_pct if ex['unit'] == 'pct' else ctx.unit_vol
            exx = {k: v for k, v in ex.items() if k != 'unit'}
            tr = run(arr, ent, hold, HOLD[fam], unit, exx, i0, i1, path=P)
            rows.append(dict(fam=fam, sig=sj, exit=json.dumps(ex), **stats(tr, coins)))
        print(fam, sj, f'{time.time() - t0:.0f}s', flush=True)
    pd.DataFrame(rows).to_csv(f'/home/user/bitback-signal/research/agent_momentum/cache/stage2_{part}.csv', index=False)
    print('조합', len(rows))
