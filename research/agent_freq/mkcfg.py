"""봇 리플레이 설정 만들기: python mkcfg.py NAME strategies.json  → results/agent_freq/cfg_NAME.json
strategies.json = 전략 객체 리스트 (trade:true 로 넣을 것만)."""
import json, sys, copy
R = '/home/user/bitback-signal/results/agent_freq'
BASE = json.load(open('/home/user/bitback-signal/bbot/config.example.json'))
LONG_B = copy.deepcopy(BASE['strategies'][0])


def make(name, strats):
    c = copy.deepcopy(BASE)
    c['strategies'] = strats
    c['db_path'] = f'{R}/rp_{name}.db'
    c['dashboard_port'] = 8100
    p = f'{R}/cfg_{name}.json'
    json.dump(c, open(p, 'w'), ensure_ascii=False, indent=1)
    return p


if __name__ == '__main__':
    print(make(sys.argv[1], json.load(open(sys.argv[2]))))
