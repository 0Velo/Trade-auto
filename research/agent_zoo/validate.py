"""검증 구간(2024-01 ~ 2025-06): 학습 후보 그대로 적용. 기준선(같은 방향·레짐·청산의 매일 00시 진입)과 비교 + 계좌 시뮬.
최종 후보 규칙 (미리 고정): 검증 avg>0, t>=2, 기준선 초과>0, 플러스 코인>=50%, 계좌 끝>100 → 검증 t 순, 계열당 1개, 최대 5개."""
import json
import numpy as np
import pandas as pd
import zoolib as Z
import port as P

R = '/home/user/bitback-signal/results/agent_zoo'
T = Z.Table()
pick = pd.read_csv(f'{R}/train_pick.csv')
pick = pick[~((pick.fam == 'Baseline daily') & (pick.tf != '1h'))]


def pertrade(tf, var, side, reg, cb, period, tm='C'):
    coin, e, sd = T.select(tf, var, side, reg, period)
    if len(e) == 0:
        return dict(n=0, avg=np.nan, t=np.nan, win=np.nan, pf=np.nan, liq=0, coins_pos=0, coins_n=0, hold_h=np.nan)
    G = T.gather(coin, e, sd, tm)
    st, pc, py = Z.eval_combos(np.array([cb], np.int64), coin.astype(np.int64), e.astype(np.int64), T.year[G['g']].astype(np.int64),
                               G['ks'], G['fs'], G['kt'], G['kr'], G['fr'], G['sr'], G['ch'], G['kend'], G['rend'], len(T.coins))
    return Z.summarize(st, pc, py, None).iloc[0].to_dict()


rows = []
for _, r in pick.iterrows():
    cb = (int(r.si), int(r.ti), int(r.tr), int(r.hi))
    v = pertrade(r.tf, r['var'], r.side, r.regime, cb, 'val')
    b = pertrade('1h', 'base_daily', r.side, r.regime, cb, 'val')
    pv = P.run(T, r.tf, r['var'], r.side, r.regime, cb, 'val')
    pt = P.run(T, r.tf, r['var'], r.side, r.regime, cb, 'train')
    rows.append(dict(fam=r.fam, tf=r.tf, var=r['var'], side=r.side, regime=r.regime, exit=r.exit, si=cb[0], ti=cb[1], tr=cb[2], hi=cb[3],
                     tr_n=r.n, tr_avg=r.avg, tr_t=r.t, tr_xt=r.xt, tr_port=pt['end'], tr_mdd=pt['mdd'],
                     v_n=v['n'], v_avg=v['avg'], v_t=v['t'], v_win=v['win'], v_pf=v['pf'], v_liq=v['liq'], v_cpos=v['coins_pos'], v_cn=v['coins_n'],
                     v_base=b['avg'], v_port=pv['end'], v_mdd=pv['mdd'], v_tday=pv['tday']))
    print(rows[-1]['fam'], r.tf, r['var'], r.side, r.regime, r.exit, f"val n={v['n']} avg={v['avg']:+.4f} t={v['t']:.2f} base={b['avg']:+.4f} port={pv['end']:.0f} mdd={pv['mdd']:.2f}", flush=True)
V = pd.DataFrame(rows)
V.to_csv(f'{R}/validate.csv', index=False)
ok = V[(V.fam != 'Baseline daily') & (V.v_avg > 0) & (V.v_t >= 2) & (V.v_avg > V.v_base) & (V.v_cpos >= 0.5 * V.v_cn) & (V.v_port > 100)]
fin = ok.sort_values('v_t', ascending=False).drop_duplicates('fam').head(5)
fin.to_csv(f'{R}/finalists.csv', index=False)
print('\nFINALISTS'); print(fin.round(3).to_string())
