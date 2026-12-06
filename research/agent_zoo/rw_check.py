"""랜덤워크(1분 GBM → 15분 OHLC)에서 트레일링 체결 가정의 편향 점검. 기대값은 비용만큼 마이너스여야 함."""
import numpy as np
import build as B
import zoolib as Z
rng = np.random.default_rng(1)
n1 = 96 * 15 * 365 * 2
lr = rng.standard_normal(n1) * 0.0012       # 1분 변동 (일 ~4.5%)
p = 100 * np.exp(np.cumsum(lr))
P = p.reshape(-1, 15)
o = np.r_[100, P[:-1, -1]]; h = np.maximum(P.max(1), o); l = np.minimum(P.min(1), o); c = P[:, -1]
for side in (1, -1):
    ks, fs, kt, krc, frc, src, kro, fro, ch, kend, rend = B.scan(o, h, l, c, side, B.S, B.T, B.HS)
    e = np.arange(0, len(o) - 1400, 37)
    for mode, kr, fr, sr in (('C', krc, frc, src), ('O', kro, fro, np.zeros_like(src))):
        for cb in [(2, 0, 1, 2), (1, 0, 1, 0), (2, 2, 1, 1), (2, 0, 0, 2), (0, 1, 0, 0)]:
            ms = []
            for j in e:
                g, k, r = Z._outcome(*cb, ks[j], fs[j], kt[j], kr[j], fr[j], sr[j], ch[j], kend[j], rend[j])
                ms.append(Z.margin(g, k))
            ms = np.array(ms)
            print(side, mode, Z.combo_label(cb), f'avg {ms.mean():+.4f}  se {ms.std()/np.sqrt(len(ms)):.4f}  (cost-only ≈ {-10*0.0014:.4f})')
