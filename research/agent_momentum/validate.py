"""3단계: 학습에서 고른 후보 전부를 검증 구간(2024-01 ~ 2025-06, 36코인)에 그대로 적용.
최종 후보(≤3) 고르는 규칙 (검증 결과 보기 전에 정함):
  검증 평균>0, 보수체결(cons1) 평균>0, 방향엣지>0, 플러스코인 비율≥0.6 → 검증 t값 순, 계열당 1개, 최대 3개."""
import json
import pandas as pd
from core import load_panel, load_path15
from signals import Ctx
from fulleval import full_eval

arr, t, coins = load_panel(); P = load_path15(); ctx = Ctx(arr, coins)
c = pd.read_csv('cache/cands.csv')
rows = []
for r in c.itertuples():
    for per in ['train', 'val']:
        o = full_eval(ctx, arr, P, t, r.fam, r.sig, r.exit, per)
        a = o['all']
        rows.append(dict(tag=r.tag, fam=r.fam, sig=r.sig, exit=r.exit, period=per, n=a['n'], win=a['win'], liq=a['liq'],
                         avg=a['avg'], pf=a['pf'], tstat=a['tstat'], plus=a['plus'], plus_frac=a['plus_frac'],
                         acct=a['acct'], mdd=a['mdd'], hold_h=a['hold_h'], avg_long=a['avg_long'], avg_short=a['avg_short'],
                         n_long=a['n_long'], n_short=a['n_short'],
                         t8_avg=o['train8']['avg'], oth_avg=o['others']['avg'], cons1=o['cons1']['avg'],
                         dir_edge=o['dir_edge'], port_ret=o['port']['ret'], port_mdd=o['port']['mdd']))
d = pd.DataFrame(rows)
d.to_csv('cache/validate.csv', index=False)
pd.set_option('display.width', 300); pd.set_option('display.max_colwidth', 70)
v = d[d.period == 'val'].copy()
print(v.drop(columns=['exit']).to_string())
sel = v[(v.avg > 0) & (v.cons1 > 0) & (v.dir_edge > 0) & (v.plus_frac >= 0.6)].sort_values('tstat', ascending=False)
final = sel.drop_duplicates('fam').head(3)
print('\n통과', len(sel), '\n최종 후보:')
print(final[['tag', 'fam', 'sig', 'exit', 'n', 'avg', 'tstat', 'plus']].to_string())
# 최종 후보 확정은 pick_final.py (다양성 + 사용자 선호 TP1 포함)
