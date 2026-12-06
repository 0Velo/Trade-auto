"""최종 구간 (2025-07-01 ~ 끝) — 최종 후보 3개를 딱 한 번 실행. 학습/검증 숫자도 같은 코드로 다시 계산해 함께 저장.
이 스크립트 실행 후 규칙 수정 금지."""
import json
import numpy as np
import pandas as pd
from core import load_panel, load_path15, REASONS
from signals import Ctx
from fulleval import full_eval

OUT = '/home/user/bitback-signal/results/agent_momentum'
arr, t, coins = load_panel(); P = load_path15(); ctx = Ctx(arr, coins)
c = pd.read_csv('cache/final_cands.csv')
rows, percoin, curves = [], [], {}
for r in c.itertuples():
    for per in ['train', 'val', 'final']:
        o = full_eval(ctx, arr, P, t, r.fam, r.sig, r.exit, per)
        tr = o['_tr']
        row = dict(name=r.name, period=per)
        for grp in ['all', 'train8', 'others', 'cons1']:
            for k, v in o[grp].items():
                row[f'{grp}_{k}'] = v
        row.update(dir_edge=o['dir_edge'], randside=o['randside'], avg_cost10=o['avg_cost10'],
                   port_ret=o['port']['ret'], port_mdd=o['port']['mdd'], port_taken=o['port']['taken'])
        for i, nm in enumerate(REASONS):
            row[f'reason_{nm}'] = int((tr[:, 4] == i).sum())
        rows.append(row)
        for ci in np.unique(tr[:, 6]).astype(int):
            m = tr[tr[:, 6] == ci, 3]
            percoin.append(dict(name=r.name, period=per, coin=coins[ci], n=len(m), avg=m.mean(), win=(m > 0).mean()))
        marks, eqs = o['_curve']
        curves[f'{r.name}_{per}'] = pd.Series(eqs[:-1], index=t[np.minimum(marks, len(t) - 1)])
        print(r.name, per, o['all']['n'], round(o['all']['avg'], 4), o['all']['plus'], round(o['port']['ret'], 3), flush=True)
pd.DataFrame(rows).to_csv(f'{OUT}/final_metrics.csv', index=False)
pd.DataFrame(percoin).to_csv(f'{OUT}/final_percoin.csv', index=False)
pd.DataFrame(curves).to_csv(f'{OUT}/final_equity_daily.csv')
