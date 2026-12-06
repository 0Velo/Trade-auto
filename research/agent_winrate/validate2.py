"""2차 검증 (검증 구간 두 번째 사용 — 보고서에 명시).
사전 규칙: 같은 학습 격자에서 n>=300, 플러스 코인>=60%, 2021·2022·2023 각 연도 평균 증거금 > 0 인 것 중 '최저 연도 평균' 상위 10개.
최종 후보: 1차(20+1개)+2차 후보 전체 중 검증 n>=200, 평균>0, 플러스 코인>=50% → 검증 t-stat 상위 3개.
"""
import json
import sys
sys.path.insert(0, '/home/user/bitback-signal/research/agent_winrate')
import numpy as np
import pandas as pd
import validate as V
import wrlib as W

OUTD = V.OUTD
r = pd.read_csv(f'{OUTD}/train_grid_yr.csv')
v = r[(r.n >= 300) & (r.npos >= 0.6 * r.ncoin)].copy()
v['minyr'] = v[['avg2021', 'avg2022', 'avg2023']].min(axis=1)
cand = v[v.minyr > 0].sort_values('minyr', ascending=False).head(10)
rows = []
for k, (_, c) in enumerate(cand.iterrows()):
    out = dict(id=100 + k, **{x: c[x] for x in ['trig', 't15', 'h4', 'btc', 'vol', 'r24', 'side', 'exit']})
    for p in ['train', 'val']:
        t = V.run(c, p)
        s = W.summ(t)
        for kk in ['n', 'win', 'liq', 'avg', 'pf', 'npos', 'ncoin', 'acct', 'mdd']:
            out[f'{p}_{kk}'] = s.get(kk)
        out[f'{p}_t'] = V.tstat(t)
    rows.append(out)
res2 = pd.DataFrame(rows)
res2.to_csv(f'{OUTD}/val_candidates2.csv', index=False)
pd.set_option('display.width', 300); pd.set_option('display.max_columns', 40)
print(res2.round(4).to_string(index=False))
allc = pd.concat([pd.read_csv(f'{OUTD}/val_candidates.csv'), res2])
ok = allc[(allc.val_n >= 200) & (allc.val_avg > 0) & (allc.val_npos >= 0.5 * allc.val_ncoin)].sort_values('val_t', ascending=False).head(3)
print('\nselected for final:', ok.id.tolist())
print(ok.round(4).to_string(index=False))
json.dump([dict(id=int(x.id), **{k: x[k] for k in ['trig', 't15', 'h4', 'btc', 'vol', 'r24', 'side', 'exit']}) for _, x in ok.iterrows()],
          open(f'{OUTD}/final_selected.json', 'w'), ensure_ascii=False, indent=1)
