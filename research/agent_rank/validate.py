"""2단계: 학습에서 정한 짧은 목록을 검증 구간에 (학습 값도 같이 출력).
순위: 학습 상위 4개 (m24, brk_atr, brk_pct, vr) + 봇 현재(qv24) + random(10시드 중앙값)
사이징: 봇 현재 10%x5 새로2, 5%x10 새로4, 4%x12 새로4, 2%x25 새로4. 최대보유 336h / 72h. 군중 규칙 없음 (학습에서 모두 악화)."""
import itertools
import numpy as np, pandas as pd
from port import simulate
C = '/home/user/bitback-signal/research/agent_rank/cache/'
close4 = np.load(C + 'panel.npz')['b4'][3]
F = {336: pd.read_pickle(C + 'sig_c1.pkl'), 72: pd.read_pickle(C + 'sig_c1_h72.pkl')}
RANK = ['qv24', 'm24', 'brk_atr', 'brk_pct', 'vr', 'random']
SIZE = [(0.10, 5, 2), (0.05, 10, 4), (0.04, 12, 4), (0.02, 25, 4)]
rows = []
for per in ['train', 'val']:
    for k, (pct, mp, nw), h in itertools.product(RANK, SIZE, [336, 72]):
        if k == 'random':
            rs = [simulate(F[h], close4, per, key=k, pct=pct, maxpos=mp, max_new=nw, rng=np.random.default_rng(s)) for s in range(10)]
            r = {a: float(np.median([x[a] for x in rs])) for a in rs[0]}
        else:
            r = simulate(F[h], close4, per, key=k, pct=pct, maxpos=mp, max_new=nw)
        rows.append(dict(period=per, rank=k, pct=pct, maxpos=mp, max_new=nw, maxh=h, **r))
d = pd.DataFrame(rows)
d.to_csv(C + 'validate.csv', index=False)
pd.set_option('display.width', 250); pd.set_option('display.max_rows', 300)
v = d[d.period == 'val']
print(v.round(4).to_string())
print(v.pivot_table(index='rank', columns=['pct', 'maxh'], values='end').round(0))
print(v.pivot_table(index='rank', columns=['pct', 'maxh'], values='mdd').round(2))
