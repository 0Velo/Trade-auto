"""학습 결과에서 검증 후보를 규칙대로 뽑고 검증 구간(2024-01 ~ 2025-06)에 한 번 적용. 최종 후보 ≤3 선정.

검증 후보 규칙 (고정):
  stage2 + stage2b 에서 학습 기준 통과 → 진입 계열(tf|trigger)별로 t값 최고 1개 + 트레일 없는 청산 중 최고 1개 →
  학습 포트폴리오 (100 USDT, 10%, 5포지션, 스캔당 2개, 일손실 20%, 하루 청산 1회) 자산>100 이고 MDD<60% →
  계열 t값 순 상위 6개 계열.
검증 통과: n>=50, 평균>=+0.5%, PF>=1.1, 강제청산<=2%, 플러스 코인>=50%, 검증 포트폴리오 자산>100.
최종 후보: 검증 통과 중 검증 t값 순, 계열당 1개, 최대 3개.
"""
import ast
import json
import sys

import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from lib import Data, portfolio, run_trades, tstats  # noqa: E402
from stage1 import entries  # noqa: E402
from stage2 import passes  # noqa: E402

OUT = '/home/user/bitback-signal/results/agent_short'


def main():
    s2 = pd.concat([pd.read_csv(f'{OUT}/stage2_all.csv.gz'), pd.read_csv(f'{OUT}/stage2b_all.csv.gz')], ignore_index=True)
    ok = s2[passes(s2)].sort_values('t', ascending=False).copy()
    ok['fam'] = ok.label.str.split('|').str[1] + '|' + ok.label.str.split('|').str[2]
    ok['trail'] = ok.ex.str.contains("'ts'")
    a = ok.groupby('fam').head(1)
    b = ok[~ok.trail].groupby('fam').head(1)
    cand = pd.concat([a, b]).drop_duplicates(['eid', 'xid', 'ex'])
    E = list(entries())
    D = Data()
    rows = []
    for _, r in cand.iterrows():
        cfg = E[int(r.eid)]
        ex = ast.literal_eval(r.ex)
        pr, _, _ = portfolio(D, run_trades(D, cfg, ex, 'train', all_signals=True))
        d = r.to_dict()
        d.update(tp_end=pr['end'], tp_mdd=pr['mdd'], tp_n=pr['n'])
        rows.append(d)
    c = pd.DataFrame(rows)
    c = c[(c.tp_end > 100) & (c.tp_mdd < 0.6)]
    fam_rank = c.groupby('fam').t.max().sort_values(ascending=False)
    fams = list(fam_rank.index[:6])
    c = c[c.fam.isin(fams)].copy()
    print('validation candidates', len(c), fams)
    vrows = []
    for _, r in c.iterrows():
        cfg = E[int(r.eid)]
        ex = ast.literal_eval(r.ex)
        tv = run_trades(D, cfg, ex, 'val')
        s = tstats(tv, D)
        pr, _, _ = portfolio(D, run_trades(D, cfg, ex, 'val', all_signals=True))
        d = dict(label=r.label, fam=r.fam, eid=int(r.eid), ex=r.ex, tr_n=r.n, tr_avg=r.avg, tr_pf=r.pf, tr_t=r.t,
                 tr_pend=r.tp_end, tr_pmdd=r.tp_mdd)
        d.update({f'v_{k}': v for k, v in s.items()})
        d.update(v_pend=pr['end'], v_pmdd=pr['mdd'], v_pn=pr['n'])
        vrows.append(d)
    v = pd.DataFrame(vrows)
    v['v_pass'] = ((v.v_n >= 50) & (v.v_avg >= 0.005) & (v.v_pf >= 1.1) & (v.v_liq <= 0.02 * v.v_n)
                   & (v.v_cpos >= 0.5 * v.v_ctot) & (v.v_pend > 100))
    v.to_csv(f'{OUT}/validation.csv', index=False)
    with pd.option_context('display.width', 250, 'display.max_colwidth', 110):
        print(v.drop(columns=['ex', 'fam', 'eid']).round(3).to_string())
    fin = v[v.v_pass].sort_values('v_t', ascending=False).drop_duplicates('fam').head(3)
    out = [dict(name=f'F{i + 1}', label=r.label, cfg=E[int(r.eid)], ex=ast.literal_eval(r.ex)) for i, (_, r) in enumerate(fin.iterrows())]
    json.dump(out, open(f'{OUT}/finalists.json', 'w'), ensure_ascii=False, indent=1, default=str)
    print(json.dumps(out, ensure_ascii=False, default=str, indent=1))


if __name__ == '__main__':
    main()
