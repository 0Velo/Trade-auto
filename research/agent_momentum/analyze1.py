import json
import pandas as pd
from core import load_panel, load_path15
from signals import Ctx
from baseline import rand_base
from stage1 import EXITS
arr, t, coins = load_panel(); P = load_path15(); ctx = Ctx(arr, coins)
base = {k: rand_base(arr, P, t, ex, 'train', ctx.unit_pct) for k, ex in EXITS.items()}
print(base)
pd.set_option('display.width', 260); pd.set_option('display.max_colwidth', 100)
d = pd.concat([pd.read_csv(f'cache/stage1_{f}.csv') for f in ['xs', 'tsm', 'brk']])
d['rb'] = [(r.n_long * base[r.exit][0] + r.n_short * base[r.exit][1]) / r.n if r.n else 0 for r in d.itertuples()]
d['edge'] = d.avg - d.rb
d.to_csv('cache/stage1_all.csv', index=False)
print('총 조합', len(d))
v = d[d.n >= 150]
print(v.groupby(['fam', 'exit'])[['avg', 'edge', 'tstat']].median())
for f in ['xs', 'tsm', 'brk']:
    x = v[(v.fam == f) & (v.pf > 1.05) & (v.plus_frac >= .55) & (v.edge > 0)].sort_values('tstat', ascending=False)
    print(f, len(x))
    print(x.head(20)[['sig', 'exit', 'n', 'win', 'avg', 'edge', 'pf', 'tstat', 'plus', 'avg_long', 'avg_short', 'hold_h', 'liq']].to_string())
