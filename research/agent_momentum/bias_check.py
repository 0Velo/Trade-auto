"""시뮬레이션 체결 편향 점검: 무작위 진입(4h 마다 무작위 방향) + 최종 후보와 같은 청산.
이론상 (가격이 마팅게일이면) 거래당 증거금 ≈ -1.4%(비용) - 펀딩. 이보다 높게 나오는 만큼이 시뮬레이션 낙관 편향(상한)."""
import numpy as np
from core import load_panel, load_path15, period_idx, run, stats
from signals import Ctx, to_1h
arr, t, coins = load_panel(); P = load_path15(); ctx = Ctx(arr, coins)
C, N = arr.shape[1:]
EX = {'A': dict(tp=0, sl=5, maxh=336, ta=1.5, td=0.5), 'B': dict(tp=0, sl=7, maxh=336, ta=1.5, td=0.5)}
for per in ['train', 'val', 'final']:
    i0, i1 = period_idx(t, per)
    for nm, ex in EX.items():
        res = {0: [], 1: [], 2: []}
        for seed in range(3):
            rng = np.random.default_rng(seed)
            ent = to_1h(rng.choice([-1, 1], size=(C, N // 4)).astype(np.int8), 4, N)
            for cons in (0, 1, 2):
                tr = run(arr, ent, np.zeros_like(ent), False, ctx.unit_pct, ex, i0, i1, path=P, cons=cons)
                m = tr[:, 3]; hours = tr[:, 1] - tr[:, 0]
                res[cons].append((m.mean(), (m + 10 * 0.0000125 * hours).mean()))  # 펀딩 제외 값도
        print(per, nm, {k: (round(np.mean([a for a, b in v]) * 100, 2), round(np.mean([b for a, b in v]) * 100, 2)) for k, v in res.items()})
