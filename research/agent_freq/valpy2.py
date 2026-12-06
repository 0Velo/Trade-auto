"""검증(python, port2): shortlistN 후보 단독 + LONG_B 와 합친 계좌. python valpy2.py PERIOD FILE"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_freq')
sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from evallib import LONG_B, all_rows, trades, tstat  # noqa: E402
from lib import Data  # noqa: E402
from port2 import portfolio2  # noqa: E402
from valpy import cfg_of  # noqa: E402

R = '/home/user/bitback-signal/results/agent_freq'
per, fn = sys.argv[1], sys.argv[2]
ND = {'val': 547, 'train': 1036}[per]
D = Data(tfs=('4h',))
base = all_rows(LONG_B, per, 0)
pb, tb = portfolio2(D, base)
print('BASE', pb, round(pb['days'] / ND, 3))
out = []
for _, r in pd.read_csv(f'{R}/{fn}').iterrows():
    c = cfg_of(r)
    t = trades(c, per)
    s = tstat(t)
    p, tt = portfolio2(D, pd.concat([base, all_rows(c, per, 1)], ignore_index=True))
    tk = tt[tt.taken]
    s.update(cid=r.cid, fam=r.fam, p_end=round(p['end'], 1), p_mdd=round(p['mdd'], 3), p_days=round(p['days'] / ND, 3),
             add_pnl=round(float(tk[tk.sid == 1].pnl.sum()), 1), add_n=int((tk.sid == 1).sum()))
    out.append(s)
    print({k: s.get(k) for k in ['cid', 'fam', 'n', 'win', 'avg', 't', 'liq', 'cpos', 'p_end', 'p_mdd', 'p_days', 'add_pnl', 'add_n']}, flush=True)
pd.DataFrame(out).to_csv(f'{R}/val2_{per}_{fn}', index=False)
