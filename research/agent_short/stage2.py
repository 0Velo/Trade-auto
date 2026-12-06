"""2단계 (학습 구간만): 1단계 통과 진입 상위 40개 × 청산 그리드. 그 뒤 학습 포트폴리오로 검증 후보 고르기.

선정 기준 (결과 보기 전에 고정):
  n>=100, 거래당 증거금 평균>=+1.0%, PF>=1.15, 강제청산<=2% , 플러스 코인 비율>=60% (3건 이상 코인),
  학습 연도 3개(2021-03~12, 2022, 2023) 중 2개 이상 플러스이고 어느 해도 -2% 미만 아님,
  BTC 4h 종가 < EMA200 인 때 진입한 비율 >= 60% (약세장 보완 목적). 순위 = t값.
"""
import ast
import glob
import itertools
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from lib import YEARS_TRAIN, Data, PERIODS, exits_args, i15, label, mask, portfolio, run_trades, sim_greedy, tstats  # noqa: E402
from stage1 import EXITS, entries  # noqa: E402

OUT = '/home/user/bitback-signal/results/agent_short'


def passes(df):
    yr = df[['y0', 'y1', 'y2']]
    return ((df.n >= 100) & (df.avg >= 0.01) & (df.pf >= 1.15) & (df.liq <= 0.02 * df.n) & (df.cpos >= 0.6 * df.ctot)
            & ((yr > 0).sum(axis=1) >= 2) & (yr.min(axis=1).fillna(-1) >= -0.02) & (df.btc_weak >= 0.6))


def exit_grid():
    out = []
    for tp, stop, tr, mh in itertools.product([0, 10, 15, 20, 30, 50], [0, 30, 50, 70], [None, (15, 5), (20, 10), (30, 15)],
                                              [24, 72, 168]):
        if tr and tp and tr[0] >= tp:
            continue
        ex = dict(tp=tp, stop=stop, mh=mh)
        if tr:
            ex.update(ts=tr[0], tg=tr[1])
        out.append(ex)
    return out


def main():
    s1 = pd.concat([pd.read_csv(p) for p in sorted(glob.glob(f'{OUT}/stage1_part*.csv.gz'))], ignore_index=True)
    print('stage1 runs', len(s1))
    ok = s1[passes(s1)].sort_values('t', ascending=False)
    print('stage1 pass', len(ok), 'unique entries', ok.eid.nunique())
    ok.head(60).to_csv(f'{OUT}/stage1_top.csv', index=False)
    top_e = list(dict.fromkeys(ok.eid))[:40]
    E = list(entries())
    D = Data()
    t0, t1 = i15(PERIODS['train'][0]), i15(PERIODS['train'][1])
    P = D.p
    XG = exit_grid()
    rows = []
    for eid in top_e:
        cfg = E[eid]
        ci, e, sd, q = mask(D, cfg, t0, t1)
        for xi, ex in enumerate(XG):
            take, x, m, r = sim_greedy(P[0], P[1], P[2], P[3], ci, e, sd, *exits_args(ex), 1)
            t = pd.DataFrame(dict(ci=ci[take], e=e[take], x=x[take], m=m[take], r=r[take]))
            s = tstats(t, D, YEARS_TRAIN)
            s.update(eid=eid, xid=xi, ex=str(ex), label=label(cfg, ex))
            rows.append(s)
    s2 = pd.DataFrame(rows)
    s2.to_csv(f'{OUT}/stage2_all.csv.gz', index=False)
    print('stage2 runs', len(s2), 'exit grid', len(XG))
    ok2 = s2[passes(s2)].sort_values('t', ascending=False)
    print('stage2 pass', len(ok2))
    # 학습 포트폴리오: t값 상위, 진입당 최고 청산 1개씩 상위 25개
    cand = ok2.drop_duplicates('eid').head(25)
    prow = []
    for _, rr in cand.iterrows():
        cfg = E[int(rr.eid)]
        ex = ast.literal_eval(rr.ex)
        tr = run_trades(D, cfg, ex, 'train', all_signals=True)
        pr, _, _ = portfolio(D, tr)
        d = rr.to_dict()
        d.update(p_end=pr['end'], p_mdd=pr['mdd'], p_n=pr['n'], p_avg=pr['avg'])
        prow.append(d)
    pdf = pd.DataFrame(prow)
    pdf.to_csv(f'{OUT}/stage2_train_portfolio.csv', index=False)
    with pd.option_context('display.width', 250, 'display.max_colwidth', 120):
        print(pdf[['label', 'n', 'win', 'avg', 'pf', 'liq', 't', 'cpos', 'ctot', 'btc_weak', 'y0', 'y1', 'y2', 'p_end', 'p_mdd', 'p_n']].round(3).to_string())


if __name__ == '__main__':
    main()
