"""최종 실행 후 참고 분석(후보 수정 없음): random 순위 50시드 분포 — 순위 규칙 차이가 운의 범위를 넘는지."""
import numpy as np, pandas as pd
from port import simulate
C = 'cache/'; close4 = np.load(C + 'panel.npz')['b4'][3]; f = pd.read_pickle(C + 'sig_c1.pkl')
rows = []
for per in ['val', 'final']:
    for pct, mp, nw in [(0.10, 5, 2), (0.02, 25, 4)]:
        e = np.array([simulate(f, close4, per, key='random', pct=pct, maxpos=mp, max_new=nw, rng=np.random.default_rng(s))['end'] for s in range(50)])
        q = np.percentile(e, [5, 25, 50, 75, 95])
        rows.append(dict(period=per, size=f'{pct}x{mp}', p5=q[0], p25=q[1], p50=q[2], p75=q[3], p95=q[4], frac_below100=(e < 100).mean()))
d = pd.DataFrame(rows); print(d.round(1).to_string())
d.to_csv('/home/user/bitback-signal/results/agent_rank/random_luck.csv', index=False)
