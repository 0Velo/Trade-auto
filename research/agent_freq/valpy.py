"""2단계 (python): 학습 shortlist 후보를 검증 구간(2024-01 ~ 2025-06)에 그대로 적용.
단독 성적 + 현재 전략(LONG_B)과 합친 계좌 시뮬 (100 USDT, 10%/거래, 최대 5, 스캔당 2, 일손실 20%, 하루 청산 1)."""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_freq')
sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from evallib import LONG_B, all_rows, trades, tstat  # noqa: E402
from lib import Data, portfolio  # noqa: E402

R = '/home/user/bitback-signal/results/agent_freq'


def cfg_of(r):
    def f(v):
        if isinstance(v, str):
            return v if v == 'sma' else float(v)
        return None if pd.isna(v) else float(v)
    return dict(tf=r.tf, side=int(r.side), trig=r.trig, L=float(r.L), trend=r.trend, cg=f(r.cg), bg=f(r.bg), dv=f(r.dv),
                r24=f(r.r24), xi=int(r.xi))


def days_of(t):
    return set(((t.e + 36) // 96).tolist())


def main(period='val'):
    D = Data(tfs=('4h',))
    sl = pd.read_csv(f'{R}/' + (sys.argv[3] if len(sys.argv) > 3 else 'shortlist.csv'))
    base_t = trades(LONG_B, period)
    bdays = days_of(base_t)
    base_rows = all_rows(LONG_B, period, sid=0)
    pb, tb, _ = portfolio(D, base_rows)
    taken_b = tb[tb.taken]
    ndays = len(pd.date_range(*{'val': ('2024-01-01', '2025-07-01'), 'train': ('2021-03-01', '2024-01-01')}[period], inclusive='left'))
    print('BASE', tstat(base_t), 'port', {k: round(v, 3) for k, v in pb.items()}, 'port_days', len(days_of(taken_b)) / ndays)
    out = []
    only = sys.argv[2].split(',') if len(sys.argv) > 2 and sys.argv[2] != 'ALL' else None
    for _, r in sl.iterrows():
        if only and r.cid not in only:
            continue
        c = cfg_of(r)
        t = trades(c, period)
        s = tstat(t)
        dd = days_of(t)
        nw = t[~((t.e + 36) // 96).isin(bdays)]
        rows = pd.concat([base_rows, all_rows(c, period, sid=1)], ignore_index=True)
        p, tt, _ = portfolio(D, rows)
        tk = tt[tt.taken]
        s.update(cid=r.cid, fam=r.fam, days_frac=round(len(dd) / ndays, 3), new_frac=round(len(dd - bdays) / ndays, 3),
                 avg_new=round(float(nw.m.mean()), 4) if len(nw) else np.nan,
                 p_end=round(p['end'], 1), p_mdd=round(p['mdd'], 3), p_n=p['n'],
                 p_days=round(len(days_of(tk)) / ndays, 3), p_avg_add=round(float(tk[tk.sid == 1].m.mean()), 4) if (tk.sid == 1).any() else np.nan,
                 tr_avg=r.avg, tr_t=r.t)
        out.append(s)
        print(s, flush=True)
    pd.DataFrame(out).to_csv(f'{R}/val_python_{period}_' + (sys.argv[3] if len(sys.argv) > 3 else 'shortlist.csv'), index=False)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'val')
