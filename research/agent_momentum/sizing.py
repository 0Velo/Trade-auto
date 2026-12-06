"""사이징 민감도 (규칙은 그대로, 같은 거래 목록으로 포지션 크기/최대 동시보유만 바꿔 계좌 곡선 계산) + 월별 곡선."""
import json
import numpy as np
import pandas as pd
from core import load_panel, load_path15, period_idx, portfolio, run
from signals import Ctx
from stage2 import FN, HOLD

arr, t, coins = load_panel(); P = load_path15(); ctx = Ctx(arr, coins)
c = pd.read_csv('cache/final_cands.csv')
xs_best = ('xs', '{"L": 7, "skip": 0, "score": "ret", "R": 1, "K": 5, "side": "both", "regime": "align"}',
           '{"unit": "pct", "tp": 0, "sl": 7, "maxh": 336, "be_t": 1, "be_l": 0.2, "ta": 1.5, "td": 0.5}')
items = [(r.name, r.fam, r.sig, r.exit) for r in c.itertuples()] + [('XS', *xs_best)]
rows, monthly = [], {}
for name, fam, sig, exs in items:
    ent, hold = FN[fam](ctx, **json.loads(sig))
    ex = json.loads(exs); ex.pop('unit')
    for per in ['train', 'val', 'final']:
        if name == 'XS' and per == 'final':
            continue   # XS 는 검증 탈락 → 최종 구간 실행 안 함
        i0, i1 = period_idx(t, per)
        tr = run(arr, ent, hold, HOLD[fam], ctx.unit_pct, ex, i0, i1, path=P)
        for frac, mp in [(0.05, 10), (0.02, 10), (0.02, 20), (0.01, 36)]:
            ret, mdd, mx, marks, eqs, tk = portfolio(tr, arr, frac=frac, maxpos=mp)
            rows.append(dict(name=name, period=per, frac=frac, maxpos=mp, ret=ret, mdd=mdd, taken=tk))
            if (frac, mp) == (0.02, 10):
                s = pd.Series(eqs[:-1], index=t[np.minimum(marks, len(t) - 1)])
                monthly[f'{name}_{per}'] = s.resample('QE').last()
d = pd.DataFrame(rows)
pd.set_option('display.width', 200)
print(d.pivot_table(index=['name', 'frac', 'maxpos'], columns='period', values=['ret', 'mdd']).round(3).to_string())
d.to_csv('/home/user/bitback-signal/results/agent_momentum/sizing.csv', index=False)
m = pd.DataFrame(monthly)
m.to_csv('/home/user/bitback-signal/results/agent_momentum/equity_quarterly_2pct.csv')
print(m.round(2).to_string())
