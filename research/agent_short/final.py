"""최종: finalists.json (≤3개) 을 학습/검증/최종 구간에 한 번 실행. 이후 수정 금지.
출력: results/agent_short/final_*.csv, final_tables.txt"""
import json
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, '/home/user/bitback-signal/research/agent_short')
from lib import LONG_B, LONG_B_EX, TRAIN8, Data, G0, i15, PERIODS, portfolio, run_trades, tstats  # noqa: E402

OUT = '/home/user/bitback-signal/results/agent_short'


def fmt(d):
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}


def main():
    fins = json.load(open(f'{OUT}/finalists.json'))
    for f in fins:
        if isinstance(f['cfg'].get('bf'), list):
            f['cfg']['bf'] = tuple(f['cfg']['bf'])
    D = Data()
    coins = np.array(D.coins)
    lines = []
    rows = []
    prow = []
    monthly = []
    strats = [dict(name='LONG_B', cfg=LONG_B, ex=LONG_B_EX)] + fins
    allsig = {}
    for s in strats:
        for per in PERIODS:
            t = run_trades(D, s['cfg'], s['ex'], per)
            st = tstats(t, D)
            t8 = t[np.isin(coins[t.ci], TRAIN8)]
            to = t[~np.isin(coins[t.ci], TRAIN8)]
            a8, ao = tstats(t8), tstats(to)
            st.update(name=s['name'], period=per, n_train8=a8['n'], avg_train8=a8['avg'], n_other=ao['n'], avg_other=ao['avg'],
                      cpos_train8=f"{a8['cpos']}/{a8['ctot']}", cpos_other=f"{ao['cpos']}/{ao['ctot']}")
            rows.append(st)
            tt = t.copy()
            tt['month'] = (G0 + pd.to_timedelta(tt.e * 15, unit='min')).dt.strftime('%Y-%m')
            g = tt.groupby('month').m.agg(['size', 'mean', 'sum'])
            g['name'] = s['name']
            monthly.append(g.reset_index())
            if per == 'final':
                tt['coin'] = coins[tt.ci]
                tt.to_csv(f"{OUT}/final_trades_{s['name']}.csv.gz", index=False)
                pc = tt.groupby('coin').m.agg(['size', 'mean', 'sum'])
                pc.to_csv(f"{OUT}/final_percoin_{s['name']}.csv")
            sig = run_trades(D, s['cfg'], s['ex'], per, all_signals=True)
            allsig[(s['name'], per)] = sig
            pr, _, curve = portfolio(D, sig)
            prow.append(dict(name=s['name'], period=per, **pr))
    # 기존 롱 B + 숏 후보 결합 포트폴리오
    for f in fins:
        for per in PERIODS:
            a = allsig[('LONG_B', per)].assign(sid=0)
            b = allsig[(f['name'], per)].assign(sid=1)
            pr, tk, curve = portfolio(D, pd.concat([a, b], ignore_index=True))
            k = tk[tk.taken]
            prow.append(dict(name=f"LONG_B+{f['name']}", period=per, **pr, n_long=int((k.sid == 0).sum()),
                             n_short=int((k.sid == 1).sum())))
            if per == 'final':
                curve.to_csv(f"{OUT}/final_curve_LONG_B+{f['name']}.csv")
    R = pd.DataFrame(rows)
    R.to_csv(f'{OUT}/final_pertrade.csv', index=False)
    PR = pd.DataFrame(prow)
    PR.to_csv(f'{OUT}/final_portfolio.csv', index=False)
    MO = pd.concat(monthly)
    # BTC 월간 수익률 + 약세(4h EMA200 아래) 비율
    bc = pd.Series(D.p[3][D.bi], index=G0 + pd.to_timedelta(np.arange(D.N) * 15, unit='min'))
    bm = bc.resample('MS').last().pct_change() * 100
    weak = pd.Series(D.btc_gap15 < 0, index=bc.index).resample('MS').mean()
    piv = MO.pivot_table(index='month', columns='name', values=['size', 'mean'])
    piv.columns = [f'{a}_{b}' for a, b in piv.columns]
    piv['btc_ret%'] = bm.reindex(pd.to_datetime(piv.index).tz_localize('UTC')).to_numpy()
    piv['btc_weak_share'] = weak.reindex(pd.to_datetime(piv.index).tz_localize('UTC')).to_numpy()
    piv = piv[piv.index >= '2021-03']
    piv.to_csv(f'{OUT}/final_monthly.csv')
    with pd.option_context('display.width', 250, 'display.max_columns', 40):
        lines.append('== 거래 단위 (코인당 1포지션, 모든 신호) ==')
        lines.append(R[['name', 'period', 'n', 'win', 'avg', 'pf', 'liq', 'stp', 'tout', 't', 'cpos', 'ctot', 'hold_h', 'btc_weak',
                        'n_train8', 'avg_train8', 'cpos_train8', 'n_other', 'avg_other', 'cpos_other']].round(4).to_string())
        lines.append('\n== 포트폴리오 (100 USDT, 10%/거래, 최대 5, 스캔당 2, 일손실 20%, 하루 청산 1) ==')
        lines.append(PR.round(4).to_string())
        lines.append('\n== 월별 (거래수 size_, 거래당 증거금 mean_) ==')
        lines.append(piv.round(3).to_string())
    txt = '\n'.join(lines)
    open(f'{OUT}/final_tables.txt', 'w').write(txt)
    print(txt)


if __name__ == '__main__':
    main()
