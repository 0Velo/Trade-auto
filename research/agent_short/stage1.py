"""1단계: 학습 구간만. 숏 진입 7,776개 × 청산 8개. 프로세스 2개 (인자: 0/1).
청산 시뮬은 cons=1 (트레일 봉 안 순서 비관 가정)."""
import itertools
import sys
import time

import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from lib import DEF_SMA, YEARS_TRAIN, Data, PERIODS, i15, label, mask, exits_args, sim_greedy, tstats  # noqa: E402

OUT = '/home/user/bitback-signal/results/agent_short'

TRIGS = [('rsi14', 20, None), ('rsi14', 25, None), ('rsi14', 30, None), ('rsi2', 5, None), ('rsi2', 10, None),
         ('pull', 25, None), ('pull', 30, None), ('bb', 0, None), ('brk', 20, None), ('brk', 50, None),
         ('vbrk', 20, 2.0), ('vbrk', 20, 3.0)]
EXITS = [dict(tp=10, mh=24), dict(tp=20, stop=50, mh=48), dict(tp=30, stop=30, mh=72), dict(tp=50, stop=50, mh=168),
         dict(tp=15, stop=70, mh=72), dict(ts=15, tg=5, stop=50, mh=168), dict(ts=20, tg=10, stop=50, mh=168),
         dict(stop=50, mh=24)]


def entries():
    for tf in ['15m', '1h', '4h']:
        for (trig, lv, vm), trend, cg, bf, dv, r24 in itertools.product(
                TRIGS, ['none', 'ema200'], [None, 0, 5], ['none', ('gap', 0), ('gap', 5), ('sma', DEF_SMA[tf])],
                [None, 3, 5], [None, 8, 0]):
            cfg = dict(tf=tf, trig=trig, level=lv, trend=trend, side=-1, cgap=cg, bf=bf, dvol=dv, r24=r24)
            if vm:
                cfg['vm'] = vm
            yield cfg


def main(part, nparts=2):
    D = Data()
    t0, t1 = i15(PERIODS['train'][0]), i15(PERIODS['train'][1])
    P = D.p
    rows = []
    st = time.time()
    for k, cfg in enumerate(entries()):
        if k % nparts != part:
            continue
        ci, e, sd, q = mask(D, cfg, t0, t1)
        for xi, ex in enumerate(EXITS):
            take, x, m, r = sim_greedy(P[0], P[1], P[2], P[3], ci, e, sd, *exits_args(ex), 1)
            t = pd.DataFrame(dict(ci=ci[take], e=e[take], x=x[take], m=m[take], r=r[take]))
            s = tstats(t, D, YEARS_TRAIN)
            s.update(eid=k, xid=xi, label=label(cfg, ex))
            rows.append(s)
        if k % 200 == part:
            print(k, round(time.time() - st), flush=True)
    pd.DataFrame(rows).to_csv(f'{OUT}/stage1_part{part}.csv.gz', index=False)


if __name__ == '__main__':
    main(int(sys.argv[1]))
