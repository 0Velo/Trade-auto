"""사용자 제안 완화안 (사전 지정, 8개): LONG_B 의 RSI/변동성/BTC 이격 완화. 완화안 = LONG_B 의 상위집합이라 '추가' = '교체'.
학습·검증 python (단독 + 계좌)."""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_freq')
sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from evallib import LONG_B, all_rows, trades, tstat  # noqa: E402
from lib import Data, portfolio  # noqa: E402

V = {'R0_base': {}, 'R1_rsi30': dict(L=30), 'R2_vol4': dict(dv=4), 'R3_btc3': dict(bg=3), 'R4_coin3': dict(cg=3),
     'R5_rsi30_vol4': dict(L=30, dv=4), 'R6_rsi30_btc3': dict(L=30, bg=3), 'R7_all': dict(L=30, dv=4, bg=3, cg=3),
     'R8_btc0': dict(bg=0)}
ND = {'train': len(pd.date_range('2021-03-01', '2024-01-01', inclusive='left')),
      'val': len(pd.date_range('2024-01-01', '2025-07-01', inclusive='left'))}
D = Data(tfs=('4h',))
out = []
for per in ['train', 'val']:
    for k, ch in V.items():
        c = dict(LONG_B, **ch)
        t = trades(c, per)
        s = tstat(t)
        p, tt, _ = portfolio(D, all_rows(c, per))
        tk = tt[tt.taken]
        s.update(name=k, per=per, days_frac=round(s['days'] / ND[per], 3), p_end=round(p['end'], 1), p_mdd=round(p['mdd'], 3),
                 p_n=p['n'], p_days=round(len(np.unique((tk.e + 36) // 96)) / ND[per], 3))
        out.append(s)
        print(s, flush=True)
pd.DataFrame(out).to_csv('/home/user/bitback-signal/results/agent_freq/relax_python.csv', index=False)
