"""trainport.py 와 같지만 port2 (auto_pause · 하루 20 USDT 한도 · 봇과 검증 일치 확인) 로 계좌 시뮬."""
import glob
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_freq')
sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from evallib import LONG_B, all_rows  # noqa: E402
from lib import Data  # noqa: E402
from port2 import portfolio2  # noqa: E402
from valpy import cfg_of  # noqa: E402

R = '/home/user/bitback-signal/results/agent_freq'
a = pd.concat([pd.read_csv(f) for f in glob.glob(f'{R}/screen_*.csv.gz')], ignore_index=True)
a['crat'] = a.cpos / a.ctot
f = (a.avg >= 0.01) & (a.t >= 3) & (a.y0 > 0) & (a.y1 > 0) & (a.y2 > 0) & (a.crat >= 0.65) & (a.liq <= 0.03 * a.n) & (a.newdays >= 0.03)
b = a[f].drop_duplicates(subset=['tf', 'side', 'n', 'avg', 'xi']).reset_index(drop=True)
print('candidates', len(b), flush=True)
D = Data(tfs=('4h',))
base = all_rows(LONG_B, 'train', sid=0)
pb, tb = portfolio2(D, base)
ND = len(pd.date_range('2021-03-01', '2024-01-01', inclusive='left'))
bd = len(np.unique((tb[tb.taken].e + 36) // 96))
print('base', pb, bd / ND, flush=True)
out = []
st = time.time()
for i, r in b.iterrows():
    c = cfg_of(r)
    rows = pd.concat([base, all_rows(c, 'train', sid=1)], ignore_index=True)
    p, t = portfolio2(D, rows)
    tk = t[t.taken]
    yrs = [((tk.e >= lo) & (tk.e < hi)) for lo, hi in [(0, 35040), (35040, 70080), (70080, 10**9)]]
    out.append(dict(i=i, p_end=p['end'], p_mdd=p['mdd'], p_n=p['n'], p_days=len(np.unique((tk.e + 36) // 96)) / ND,
                    add_avg=float(tk[tk.sid == 1].m.mean()) if (tk.sid == 1).any() else np.nan, add_pnl=float(tk[tk.sid == 1].pnl.sum()),
                    add_n=int((tk.sid == 1).sum()), base_n=int((tk.sid == 0).sum())))
    if i % 200 == 0:
        print(i, round(time.time() - st), out[-1], flush=True)
o = pd.DataFrame(out).set_index('i')
b.join(o).to_csv(f'{R}/trainport2.csv.gz', index=False)
