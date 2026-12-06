"""최종 후보 A/B/C 를 보수 체결(cons=1: 트레일 올린 봉의 반대쪽 극값이 새 스탑에 닿으면 청산)로 다시 계산.
무작위 진입 점검(bias_check.py)에서 검증·최종 구간의 cons=1 결과가 이론값(-1.4%)과 가장 가까워서 이것을 '현실 추정'으로 씀."""
import json
import numpy as np
import pandas as pd
from core import TRAIN8, load_panel, load_path15, period_idx, portfolio, run, stats
from signals import Ctx
from stage2 import FN, HOLD

arr, t, coins = load_panel(); P = load_path15(); ctx = Ctx(arr, coins)
c = pd.read_csv('cache/final_cands.csv')
rows, q = [], {}
for r in c.itertuples():
    ent, hold = FN[r.fam](ctx, **json.loads(r.sig))
    ex = json.loads(r.exit); ex.pop('unit')
    for per in ['train', 'val', 'final']:
        i0, i1 = period_idx(t, per)
        tr = run(arr, ent, hold, HOLD[r.fam], ctx.unit_pct, ex, i0, i1, path=P, cons=1)
        s = stats(tr, coins)
        t8 = np.isin(tr[:, 6], [coins.index(x) for x in TRAIN8])
        a8, ao = stats(tr[t8], coins), stats(tr[~t8], coins)
        p5 = portfolio(tr, arr, frac=0.05, maxpos=10)
        p2 = portfolio(tr, arr, frac=0.02, maxpos=10)
        q[f'{r.name}_{per}'] = pd.Series(p2[4][:-1], index=t[np.minimum(p2[3], len(t) - 1)]).resample('QE').last()
        rows.append(dict(name=r.name, period=per, n=s['n'], win=s['win'], liq=s['liq'], avg=s['avg'], pf=s['pf'], plus=s['plus'],
                         acct=s['acct'], mdd=s['mdd'], hold=s['hold_h'], t8_avg=a8['avg'], t8_plus=a8['plus'], oth_avg=ao['avg'],
                         oth_plus=ao['plus'], avg_long=s['avg_long'], avg_short=s['avg_short'],
                         p5=p5[0], p5mdd=p5[1], p2=p2[0], p2mdd=p2[1]))
d = pd.DataFrame(rows)
d.to_csv('/home/user/bitback-signal/results/agent_momentum/final_metrics_cons1.csv', index=False)
pd.DataFrame(q).to_csv('/home/user/bitback-signal/results/agent_momentum/equity_quarterly_2pct_cons1.csv')
pn = {'train': '학습', 'val': '검증', 'final': '최종'}
print('| 후보 | 기간 | 거래수 | 승률 | 강제청산 | 거래당 증거금 평균 | PF | 플러스 코인 | 5%씩 순차복리 / MDD | 계좌 5%×최대10 / MDD | 계좌 2%×최대10 / MDD | 평균 보유 | 학습8코인 평균(플러스) | 나머지 평균(플러스) |')
print('|' + '---|' * 14)
for x in d.itertuples():
    print(f'| {x.name} | {pn[x.period]} | {x.n} | {x.win*100:.1f}% | {x.liq} | {x.avg*100:+.2f}% | {x.pf:.2f} | {x.plus} | {x.acct*100:+,.0f}% / {x.mdd*100:.0f}% | {x.p5*100:+,.0f}% / {x.p5mdd*100:.0f}% | {x.p2*100:+,.0f}% / {x.p2mdd*100:.0f}% | {x.hold:.1f}h | {x.t8_avg*100:+.2f}% ({x.t8_plus}) | {x.oth_avg*100:+.2f}% ({x.oth_plus}) |')
print(pd.DataFrame(q).round(2).to_string())
