"""1단계: 학습 구간 그리드 (순위 × 사이징 × 한 번에 새로 × 군중 규칙). 사용: python grid.py train [cons] [maxh_tag]"""
import itertools, sys, json
import numpy as np, pandas as pd
from port import simulate

per = sys.argv[1]
cons = sys.argv[2] if len(sys.argv) > 2 else '1'
tag = sys.argv[3] if len(sys.argv) > 3 else ''
z = np.load('/home/user/bitback-signal/research/agent_rank/cache/panel.npz'); close4 = z['b4'][3]
f = pd.read_pickle(f'/home/user/bitback-signal/research/agent_rank/cache/sig_c{cons}{tag}.pkl')
RANK = [('qv24', False), ('qv24', True), ('vr', False), ('vr', True), ('brk_atr', False), ('brk_atr', True),
        ('brk_pct', False), ('atrp', False), ('atrp', True), ('m24', False), ('m7', False), ('m7', True), ('rs7', False),
        ('qvs', False), ('cs', False), ('random', False)]
SIZE = [(0.10, 5), (0.05, 10), (0.04, 12), (0.03, 16), (0.02, 25), (0.01, 50)]
NEW = [2, 4, 99]
CROWD = [(None, None), (3, None), (8, None), (None, 3), (None, 8)]
rows = []
for (k, asc), (pct, mp), nw, (cmax, cmin) in itertools.product(RANK, SIZE, NEW, CROWD):
    if k == 'random':
        rs = [simulate(f, close4, per, key=k, pct=pct, maxpos=mp, max_new=nw, crowd_max=cmax, crowd_min=cmin,
                       rng=np.random.default_rng(s)) for s in range(10)]
        r = {a: float(np.median([x[a] for x in rs])) for a in rs[0]}
    else:
        r = simulate(f, close4, per, key=k, asc=asc, pct=pct, maxpos=mp, max_new=nw, crowd_max=cmax, crowd_min=cmin)
    rows.append(dict(rank=k + ('_asc' if asc else ''), pct=pct, maxpos=mp, max_new=nw, crowd_max=cmax, crowd_min=cmin, **r))
d = pd.DataFrame(rows)
d.to_csv(f'/home/user/bitback-signal/research/agent_rank/cache/grid_{per}_c{cons}{tag}.csv', index=False)
print(len(d))
