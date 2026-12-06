"""학습 결과 → 검증 보낼 후보 목록 (규칙은 검증 결과 보기 전에 고정).
공통 통과: 거래당 증거금 ≥ +1.5%, t ≥ 4, 학습 3년 모두 플러스, 플러스 코인 ≥ 70%, 강제청산 ≤ 3%, 새 거래일(현재 전략 없는 날) ≥ 5%.
점수 = t × sqrt(newdays). (tf, 방향)별로 진입 설정당 최고 청산 1개만 남기고, 같은 결과(n, avg) 중복 제거, 점수 상위 6개.
추가로 '현재 전략 완화' 계열 (15m 롱 rsi14<25/30, 추세 none, cg 3/5, bg 0/3/5, dv 3/4/4.75): 같은 기준 상위 6개."""
import glob
import json

import numpy as np
import pandas as pd

R = '/home/user/bitback-signal/results/agent_freq'
a = pd.concat([pd.read_csv(f) for f in glob.glob(f'{R}/screen_*.csv.gz')], ignore_index=True)
a['crat'] = a.cpos / a.ctot
f = (a.avg >= 0.015) & (a.t >= 4) & (a.y0 > 0) & (a.y1 > 0) & (a.y2 > 0) & (a.crat >= 0.7) & (a.liq <= 0.03 * a.n) & (a.newdays >= 0.05)
b = a[f].copy()
b['score'] = b.t * np.sqrt(b.newdays)
keys = ['tf', 'side', 'trig', 'L', 'trend', 'cg', 'bg', 'dv', 'r24']
b = b.sort_values('score', ascending=False)
b = b.drop_duplicates(subset=[k for k in keys], keep='first')
b = b.drop_duplicates(subset=['tf', 'side', 'n', 'avg'], keep='first')
out = []
for (tf, sd), g in b.groupby(['tf', 'side']):
    out.append(g.head(6).assign(fam=f'{tf}{"L" if sd > 0 else "S"}'))
rel = b[(b.tf == '15m') & (b.side == 1) & (b.trig == 'rsi14') & b.L.isin([25, 30]) & (b.trend == 'none') & b.cg.isin([3, 5])
      & b.bg.isin(['0', '3', '5', '0.0', '3.0', '5.0']) & b.dv.isin([3, 4, 4.75])]
out.append(rel.head(6).assign(fam='relax'))
s = pd.concat(out).drop_duplicates(subset=keys + ['xi'])
s['cid'] = [f'C{i:02d}' for i in range(len(s))]
cols = ['cid', 'fam'] + keys + ['xi', 'n', 'win', 'avg', 't', 'liq', 'y0', 'y1', 'y2', 'cpos', 'ctot', 'days', 'newdays', 'avg_new', 'score']
s[cols].to_csv(f'{R}/shortlist.csv', index=False)
pd.set_option('display.width', 250)
print('screened combos (n>=30):', len(a), ' pass:', int(f.sum()))
print(s[cols].to_string())
