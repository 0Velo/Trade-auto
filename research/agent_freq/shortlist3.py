"""3차 shortlist (학습만): port2(봇 일치 계좌 시뮬) 로 LONG_B+후보 학습 계좌: 자산 ≥ 단독×1.2, MDD ≤ 40%, 거래일 +5%p.
(tf, 방향)별 거래일 상위 4 + 자산 상위 3."""
import pandas as pd

R = '/home/user/bitback-signal/results/agent_freq'
b = pd.read_csv(f'{R}/trainport2.csv.gz')
g = b[(b.p_end >= 1.2 * 631.56) & (b.p_mdd <= 0.40) & (b.p_days - 0.168 >= 0.05)]
out = []
for (tf, sd), x in g.groupby(['tf', 'side']):
    out.append(x.sort_values('p_days', ascending=False).head(4))
    out.append(x.sort_values('p_end', ascending=False).head(3))
s = pd.concat(out).drop_duplicates(subset=['tf', 'side', 'n', 'avg', 'xi'])
s['fam'] = s.tf + s.side.map({1: 'L', -1: 'S'})
s['cid'] = [f'E{i:02d}' for i in range(len(s))]
s.to_csv(f'{R}/shortlist3.csv', index=False)
print(len(g), len(s))
