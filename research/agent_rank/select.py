"""학습 결과 합치기 → 검증으로 보낼 후보 고르기 (학습 기준만 사용).
기준: 학습 MDD <= 45%, 거래 >= 300 중 Calmar (CAGR/MDD) 상위. 순위·사이징·보유시간 조합이 겹치지 않게 12개 + 비교용(봇 기본, 같은 설정의 qv24/random)."""
import numpy as np, pandas as pd
pd.set_option('display.width', 250); pd.set_option('display.max_rows', 300)
C = '/home/user/bitback-signal/research/agent_rank/cache/'
ds = []
for tag, h in [('', 336), ('_h168', 168), ('_h72', 72), ('_h24', 24)]:
    d = pd.read_csv(f'{C}grid_train_c1{tag}.csv'); d['maxh'] = h; ds.append(d)
d = pd.concat(ds, ignore_index=True)
d['cagr'] = (d.end / 100) ** (1 / 2.83) - 1
d['calmar'] = d.cagr / d.mdd
print('총 조합', len(d))
print(d.pivot_table(index='rank', columns='maxh', values='calmar', aggfunc='median').round(2))
print(d.pivot_table(index='rank', columns='maxh', values='avg_m', aggfunc='median').round(4))
ok = d[(d.mdd <= 0.45) & (d.n >= 300)].sort_values('calmar', ascending=False)
print(ok.head(40).round(3).to_string())
pick = ok.drop_duplicates(['rank', 'maxh', 'pct']).head(12)
d.to_csv(f'{C}train_all.csv', index=False)
pick.to_csv(f'{C}train_pick.csv', index=False)
print(pick.round(3).to_string())
