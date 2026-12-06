"""후보 진단 (학습 구간): 같은 진입 시점·코인에서 방향만 무작위로 바꾼 대조군, 보수적(cons=1) 체결 가정."""
import json
import sys
import numpy as np
import pandas as pd
from core import load_panel, load_path15, period_idx, run, stats
from signals import Ctx
from stage2 import FN, HOLD


def evaluate(ctx, arr, P, t, fam, sig, exs, period, seeds=3):
    ent, hold = FN[fam](ctx, **json.loads(sig))
    ex = json.loads(exs)
    unit = ctx.unit_pct if ex.pop('unit') == 'pct' else ctx.unit_vol
    i0, i1 = period_idx(t, period)
    out = {}
    out['main'] = stats(run(arr, ent, hold, HOLD[fam], unit, ex, i0, i1, path=P), None)
    out['cons1'] = stats(run(arr, ent, hold, HOLD[fam], unit, ex, i0, i1, path=P, cons=1), None)
    nh = stats(run(arr, ent, hold, False, unit, ex, i0, i1, path=P), None)
    rs = []
    for s in range(seeds):
        rng = np.random.default_rng(100 + s)
        flip = rng.choice(np.array([-1, 1], np.int8), size=ent.shape)
        # 방향만 무작위 (롱/숏 둘 다 가능하게): 진입 신호 있는 곳에 ±1
        er = (np.abs(ent) * flip).astype(np.int8)
        rs.append(stats(run(arr, er, hold, False, unit, ex, i0, i1, path=P), None)['avg'])
    out['nohold_avg'] = nh['avg']
    out['randside_avg'] = float(np.mean(rs))
    return out


if __name__ == '__main__':
    arr, t, coins = load_panel(); P = load_path15(); ctx = Ctx(arr, coins)
    c = pd.read_csv('cache/cands.csv')
    rows = []
    for r in c.itertuples():
        o = evaluate(ctx, arr, P, t, r.fam, r.sig, r.exit, 'train')
        rows.append(dict(tag=r.tag, fam=r.fam, sig=r.sig, exit=r.exit, avg=o['main']['avg'], cons1=o['cons1']['avg'],
                         nohold=o['nohold_avg'], randside=o['randside_avg'], dir_edge=o['nohold_avg'] - o['randside_avg']))
    d = pd.DataFrame(rows)
    pd.set_option('display.width', 280); pd.set_option('display.max_colwidth', 95)
    print(d.to_string())
    d.to_csv('cache/diag_train.csv', index=False)
