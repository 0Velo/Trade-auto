"""학습 결과 → 계열별 후보 (최대 3개 진입설정, 각자 최고 청산) 선정. 기준은 결과 보기 전에 고정:
자격: 학습 거래 >= 150, 거래당 증거금 평균 > +1%, 3개 연도 중 2개 이상 플러스, 플러스 코인 >= 거래 코인의 50%.
점수: 같은 방향·레짐·청산의 '매일 00시 무조건 진입' 기준선 대비 초과 t = (avg - base_avg) / se.
"""
import numpy as np
import pandas as pd
from fam import fam
import zoolib as Z

R = '/home/user/bitback-signal/results/agent_zoo'
a = pd.read_csv(f'{R}/train_all.csv.gz')
a = a[~((a.ti == 1) & (a.tr == 1))]          # TP10 + trail 은 trail 미발동(+1.5% 전 익절) → 중복 제거
a['fam'] = a['var'].map(fam)
base = a[(a['var'] == 'base_daily') & (a.tf == '1h')][['side', 'regime', 'si', 'ti', 'tr', 'hi', 'avg']].rename(columns={'avg': 'base_avg'})
a = a.merge(base, on=['side', 'regime', 'si', 'ti', 'tr', 'hi'], how='left')
a['se'] = a.avg / a.t.replace(0, np.nan)
a['xt'] = (a.avg - a.base_avg) / a.se.abs()
a['yrs_pos'] = (a[['y2021', 'y2022', 'y2023']] > 0).sum(axis=1)
el = a[(a.n >= 150) & (a.avg > 0.01) & (a.yrs_pos >= 2) & (a.coins_pos >= 0.5 * a.coins_n)].copy()
el['score'] = np.where(el.fam == 'Baseline daily', el.t, el.xt)
el = el.sort_values('score', ascending=False)
best = el.drop_duplicates(['tf', 'var', 'side', 'regime'])
pick = best.groupby('fam').head(3)
pick = pick[(pick.score > 0)]
pick['exit'] = [Z.combo_label(c) for c in pick[['si', 'ti', 'tr', 'hi']].to_numpy()]
pick.to_csv(f'{R}/train_pick.csv', index=False)
# 계열 요약 (리더보드용)
fs = a.groupby('fam').agg(combos=('n', 'size'), pos_share=('avg', lambda x: (x > 0).mean()))
fs['eligible'] = el.groupby('fam').size()
fs['best_train_t'] = el.groupby('fam').t.max()
fs['best_xt'] = el[el.fam != 'Baseline daily'].groupby('fam').xt.max()
fs.to_csv(f'{R}/train_family_summary.csv')
print('combos evaluated (dedup):', len(a))
pd.set_option('display.width', 250)
print(pick[['fam', 'tf', 'var', 'side', 'regime', 'exit', 'n', 'avg', 'base_avg', 't', 'xt', 'win', 'coins_pos', 'coins_n']].round(3).to_string())
