"""최종 구간(2025-07-01 ~ 2026-11-28) — finalists.csv 후보만, 딱 한 번. 결과를 보고 고치지 않음.
학습/검증/최종 × (거래 단위, 학습8/나머지, 5%복리, 현실 계좌) + 최종 민감도(트레일 낙관 체결, 손절·트레일 체결 추가 슬리피지 0.1%)
+ 기준선(매일 00시 진입, 같은 방향·레짐·청산) + 현재 전략(B) 와 같은 계좌에서 합친 결과."""
import numpy as np
import pandas as pd

import current as C
import port as P
import zoolib as Z

R = '/home/user/bitback-signal/results/agent_zoo'
T = Z.Table()
fin = pd.read_csv(f'{R}/finalists.csv')
T8 = {i for i, c in enumerate(T.coins) if c.replace('USDT', '') in Z.TRAIN8}


def pertrade(coin, e, sd, M, K, take):
    m = M[take]
    c = coin[take]
    if len(m) == 0:
        return dict(n=0)
    tx = (T.t[T.off[coin] + e] + (K + 1) * 15)[take]
    o = np.argsort(tx)
    eq = np.cumprod(1 + 0.05 * m[o])
    pc = pd.Series(m).groupby(c).sum()
    return dict(n=len(m), win=(m > 0).mean(), liq=int((m <= -0.999).sum()), avg=m.mean(), t=m.mean() / (m.std() / np.sqrt(len(m))),
                pf=m[m > 0].sum() / max(-m[m < 0].sum(), 1e-9), coins=f'{(pc > 0).sum()}/{len(pc)}', acct5=eq[-1] - 1,
                mdd5=(1 - eq / np.maximum.accumulate(eq)).max(), hold_h=(K[take] + 1).mean() / 4)


def greedy(coin, e, K):
    take = np.zeros(len(e), bool)
    cur, nxt = -1, -1
    for j in range(len(e)):
        if coin[j] != cur:
            cur, nxt = coin[j], -1
        if e[j] >= nxt:
            take[j] = True
            nxt = e[j] + K[j] + 1
    return take


rows, prow = [], []
for k, r in fin.iterrows():
    cb = (int(r.si), int(r.ti), int(r.tr), int(r.hi))
    name = f'F{k + 1} {r.tf} {r["var"]} {r.side} reg={r.regime} {r.exit}'
    for per in ('train', 'val', 'final'):
        coin, e, sd = T.select(r.tf, r['var'], r.side, r.regime, per)
        variants = [('C', 0.0)] + ([('O', 0.0), ('C', 0.001)] if per == 'final' else [])
        for tm, slip in variants:
            M, K, Rr = P.outcomes(T, coin, e, sd, cb, tm, slip)
            take = greedy(coin, e, K)
            lab = 'base' if (tm, slip) == ('C', 0.0) else ('trail_optimistic' if tm == 'O' else 'slip0.1%')
            is8 = np.isin(coin, list(T8))
            for grp, msk in (('all', np.ones(len(e), bool)), ('train8', is8), ('rest', ~is8)):
                if grp != 'all' and lab != 'base':
                    continue
                rows.append(dict(cand=f'F{k + 1}', period=per, variant=lab, grp=grp, **pertrade(coin, e, sd, M, K, take & msk)))
            pr = P.run_arrays(T, coin, e, sd, M, K, Rr, per)
            prow.append(dict(cand=f'F{k + 1}', period=per, variant=lab, **pr))
        if per == 'final':
            bc, be, bs = T.select('1h', 'base_daily', r.side, r.regime, per)
            M, K, Rr = P.outcomes(T, bc, be, bs, cb)
            rows.append(dict(cand=f'F{k + 1}', period=per, variant='baseline_daily_same_exit', grp='all',
                             **pertrade(bc, be, bs, M, K, greedy(bc, be, K))))
    print(name, flush=True)

# 현재 전략 B 와 합치기 (같은 계좌, 같은 한도)
for per in ('val', 'final'):
    bc, be, bs = C.signals(T, per)
    bM, bK, bR = P.outcomes(T, bc, be, bs, C.COMBO)
    pr, btr, beq = P.run_arrays(T, bc, be, bs, bM, bK, bR, per, record=True)
    prow.append(dict(cand='CUR_B', period=per, variant='base', **pr))
    bd = btr.groupby(btr.exit.dt.floor('D')).pnl.sum()
    for k, r in fin.iterrows():
        cb = (int(r.si), int(r.ti), int(r.tr), int(r.hi))
        coin, e, sd = T.select(r.tf, r['var'], r.side, r.regime, per)
        M, K, Rr = P.outcomes(T, coin, e, sd, cb)
        _, ftr, feq = P.run_arrays(T, coin, e, sd, M, K, Rr, per, record=True)
        fd = ftr.groupby(ftr.exit.dt.floor('D')).pnl.sum()
        dd = pd.concat([bd, fd], axis=1).fillna(0)
        corr = dd.corr().iloc[0, 1]
        cc = np.concatenate([bc, coin]); ce = np.concatenate([be, e]); cs = np.concatenate([bs, sd])
        cM = np.concatenate([bM, M]); cK = np.concatenate([bK, K]); cR = np.concatenate([bR, Rr])
        pr = P.run_arrays(T, cc, ce, cs, cM, cK, cR, per)
        prow.append(dict(cand=f'CUR_B+F{k + 1}', period=per, variant=f'daily_pnl_corr={corr:.2f}', **pr))

A = pd.DataFrame(rows)
B = pd.DataFrame(prow)
A.to_csv(f'{R}/final_pertrade.csv', index=False)
B.to_csv(f'{R}/final_portfolio.csv', index=False)
pd.set_option('display.width', 250)
pd.set_option('display.max_rows', 500)
print(A.round(4).to_string())
print(B.round(3).to_string())
