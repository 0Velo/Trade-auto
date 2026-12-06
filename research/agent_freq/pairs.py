"""조합 (LONG_B + 추가 2개) 학습·검증 python port2."""
import itertools
import sys

import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_freq')
sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from evallib import LONG_B, all_rows  # noqa: E402
from lib import Data  # noqa: E402
from port2 import portfolio2  # noqa: E402
from valpy import cfg_of  # noqa: E402

R = '/home/user/bitback-signal/results/agent_freq'
sl = pd.read_csv(f'{R}/shortlist3.csv').set_index('cid')
D = Data(tfs=('4h',))
ND = {'train': 1036, 'val': 547}
pool = ['E18', 'E14', 'E31', 'E01', 'E17', 'E29']
out = []
for per in ['train', 'val']:
    base = all_rows(LONG_B, per, 0)
    for k in [1, 2]:
        for combo in itertools.combinations(pool, k):
            if 'E18' not in combo:
                continue
            rows = [base] + [all_rows(cfg_of(sl.loc[c]), per, i + 1) for i, c in enumerate(combo)]
            p, t = portfolio2(D, pd.concat(rows, ignore_index=True))
            tk = t[t.taken]
            s = dict(per=per, combo='+'.join(combo), end=round(p['end'], 1), mdd=round(p['mdd'], 3), days=round(p['days'] / ND[per], 3),
                     **{f'pnl{i}': round(float(tk[tk.sid == i].pnl.sum()), 1) for i in range(k + 1)})
            out.append(s)
            print(s, flush=True)
pd.DataFrame(out).to_csv(f'{R}/pairs_python.csv', index=False)
