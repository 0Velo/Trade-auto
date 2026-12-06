"""후보 하나를 한 기간에 대해 보고서용 지표 전부 계산."""
import json
import numpy as np
from core import TRAIN8, period_idx, portfolio, run, stats
from stage2 import FN, HOLD


def full_eval(ctx, arr, P, t, fam, sig, exs, period, seeds=3, maxpos=10):
    coins = ctx.coins
    ent, hold = FN[fam](ctx, **json.loads(sig))
    ex = json.loads(exs)
    unit = ctx.unit_pct if ex.pop('unit') == 'pct' else ctx.unit_vol
    i0, i1 = period_idx(t, period)
    tr = run(arr, ent, hold, HOLD[fam], unit, ex, i0, i1, path=P)
    o = {'all': stats(tr, coins)}
    t8 = np.isin(tr[:, 6], [coins.index(c) for c in TRAIN8])
    o['train8'] = stats(tr[t8], coins)
    o['others'] = stats(tr[~t8], coins)
    o['cons1'] = stats(run(arr, ent, hold, HOLD[fam], unit, ex, i0, i1, path=P, cons=1), coins)
    nh = stats(run(arr, ent, hold, False, unit, ex, i0, i1, path=P), coins)['avg']
    rs = []
    for s in range(seeds):
        rng = np.random.default_rng(100 + s)
        er = (np.abs(ent) * rng.choice(np.array([-1, 1], np.int8), size=ent.shape)).astype(np.int8)
        rs.append(stats(run(arr, er, hold, False, unit, ex, i0, i1, path=P), coins)['avg'])
    o['dir_edge'] = nh - float(np.mean(rs))
    o['randside'] = float(np.mean(rs))
    ret, mdd, mx, marks, eqs, ntk = portfolio(tr, arr, frac=0.05, maxpos=maxpos)
    o['port'] = dict(ret=ret, mdd=mdd, maxopen=mx, taken=ntk)
    o['_curve'] = (marks, eqs)
    # 비용 민감도: 거래당 증거금에서 왕복 추가 0.06% ×10 = -0.6%p
    o['avg_cost10'] = o['all']['avg'] - 10 * 2 * 0.0003 if o['all']['n'] else np.nan
    o['_tr'] = tr
    return o
