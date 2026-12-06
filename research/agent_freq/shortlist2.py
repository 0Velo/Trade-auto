"""2차 shortlist (학습만 사용): 단독 기준(avg≥1%, t≥3, 3년 플러스, 코인 65%, 청산≤3%) 통과 11,375개를 LONG_B 와 합친
학습 계좌 시뮬로 다시 거름: 합친 자산 ≥ LONG_B 단독 ×1.2, MDD ≤ 40%, 거래일 +5%p 이상.
(tf, 방향)별 거래일 상위 4 + 합친 자산 상위 2."""
import pandas as pd

R = '/home/user/bitback-signal/results/agent_freq'
b = pd.read_csv(f'{R}/trainport.csv.gz')
g = b[(b.p_end > 1.2 * 758.18) & (b.p_mdd <= 0.40) & (b.p_days - 0.1805 >= 0.05)]
out = []
for (tf, sd), x in g.groupby(['tf', 'side']):
    out.append(x.sort_values('p_days', ascending=False).head(4))
    out.append(x.sort_values('p_end', ascending=False).head(2))
s = pd.concat(out).drop_duplicates(subset=['tf', 'side', 'n', 'avg', 'xi'])
s['fam'] = s.tf + s.side.map({1: 'L', -1: 'S'})
s['cid'] = [f'D{i:02d}' for i in range(len(s))]
s.to_csv(f'{R}/shortlist2.csv', index=False)
pd.set_option('display.width', 250)
print(len(g), len(s))
print(s[['cid', 'tf', 'side', 'trig', 'L', 'trend', 'cg', 'bg', 'dv', 'r24', 'xi', 'n', 'avg', 't', 'p_end', 'p_mdd', 'p_days']].to_string())
