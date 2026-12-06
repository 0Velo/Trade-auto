"""2단계-b (학습 구간만): stage2 의 상위 40개가 거의 같은 진입(4h/1h 돌파) 중복이라, 진입 계열(tf|trigger)마다
1단계 통과 진입 중 서로 다른(거래 수·평균이 다른) 상위 3개씩 골라 같은 청산 그리드를 돌림."""
import glob
import sys

import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from lib import YEARS_TRAIN, Data, PERIODS, exits_args, i15, label, mask, sim_greedy, tstats  # noqa: E402
from stage1 import entries  # noqa: E402
from stage2 import exit_grid, passes  # noqa: E402

OUT = '/home/user/bitback-signal/results/agent_short'


def main():
    s1 = pd.concat([pd.read_csv(p) for p in sorted(glob.glob(f'{OUT}/stage1_part*.csv.gz'))], ignore_index=True)
    done = set(pd.read_csv(f'{OUT}/stage2_all.csv.gz').eid)
    ok = s1[passes(s1)].sort_values('t', ascending=False).copy()
    ok['fam'] = ok.label.str.split('|').str[1] + '|' + ok.label.str.split('|').str[2]
    ok = ok.drop_duplicates('eid')
    ok['sig'] = ok.n.astype(str) + '_' + ok.avg.round(5).astype(str)
    ok = ok.drop_duplicates('sig')
    pick = ok.groupby('fam').head(3)
    pick = pick[~pick.eid.isin(done)]
    print('families', ok.fam.nunique(), 'entries', len(pick))
    E = list(entries())
    D = Data()
    t0, t1 = i15(PERIODS['train'][0]), i15(PERIODS['train'][1])
    P = D.p
    XG = exit_grid()
    rows = []
    for eid in pick.eid:
        cfg = E[int(eid)]
        ci, e, sd, q = mask(D, cfg, t0, t1)
        for xi, ex in enumerate(XG):
            take, x, m, r = sim_greedy(P[0], P[1], P[2], P[3], ci, e, sd, *exits_args(ex), 1)
            t = pd.DataFrame(dict(ci=ci[take], e=e[take], x=x[take], m=m[take], r=r[take]))
            s = tstats(t, D, YEARS_TRAIN)
            s.update(eid=int(eid), xid=xi, ex=str(ex), label=label(cfg, ex))
            rows.append(s)
    s2 = pd.DataFrame(rows)
    s2.to_csv(f'{OUT}/stage2b_all.csv.gz', index=False)
    print('stage2b runs', len(s2))


if __name__ == '__main__':
    main()
