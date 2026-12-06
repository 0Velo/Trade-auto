import numpy as np, pandas as pd, time
from port import simulate
z = np.load('/home/user/bitback-signal/research/agent_rank/cache/panel.npz'); close4 = z['b4'][3]
f = pd.read_pickle('/home/user/bitback-signal/research/agent_rank/cache/sig_c1.pkl')
t = time.time()
for per in ['train', 'val']:
    print(per, 'bot', simulate(f, close4, per))
    print(per, 'uncapped 1%', simulate(f, close4, per, pct=0.01, maxpos=999, max_new=999))
print(time.time() - t)
