//! 대시보드 백테스트: 바이낸스 공개 시세로 최근 N일을 받아서 지금 설정 그대로 봇을 돌려봄 (페이퍼 체결).
use std::cell::Cell;
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};

use crate::binance::{now_ms, Futures, LIVE};
use crate::bot::Bot;
use crate::broker::Paper;
use crate::config::{tf_ms, Config};
use crate::db::Db;
use crate::market::Market;

#[derive(Default)]
pub struct State {
    pub running: bool,
    pub phase: String,
    pub progress: f64,
    pub error: String,
    pub params: Value,
    pub finished_at: i64,
}

pub type Shared = Arc<Mutex<State>>;

pub const DB: &str = "backtest.db";

pub fn start(st: Shared, mut cfg: Config, days: i64, top: usize, balance: f64) {
    {
        let mut s = st.lock().unwrap();
        if s.running {
            return;
        }
        *s = State { running: true, phase: "준비 중".into(), params: json!({"days": days, "top": top, "balance": balance}), ..Default::default() };
    }
    std::thread::spawn(move || {
        let r = run(&st, &mut cfg, days, top, balance);
        let mut s = st.lock().unwrap();
        s.running = false;
        s.finished_at = now_ms();
        match r {
            Ok(()) => {
                s.phase = "끝".into();
                s.progress = 1.0;
            }
            Err(e) => {
                s.phase = "실패".into();
                s.error = e;
            }
        }
    });
}

fn set(st: &Shared, phase: String, p: f64) {
    let mut s = st.lock().unwrap();
    s.phase = phase;
    s.progress = p;
}

fn run(st: &Shared, cfg: &mut Config, days: i64, top: usize, balance: f64) -> Result<(), String> {
    // 개발용: VANTA_BT_DATA=폴더 면 내려받은 CSV 로 (인터넷 없이 시험)
    if let Ok(dir) = std::env::var("VANTA_BT_DATA") {
        let end: i64 = std::env::var("VANTA_BT_END").ok().and_then(|v| v.parse().ok()).unwrap_or(now_ms());
        let start = end - days * 86_400_000;
        let coins: Vec<String> = std::fs::read_dir(&dir).map_err(|e| e.to_string())?
            .filter_map(|e| e.ok()?.file_name().into_string().ok())
            .filter_map(|n| n.strip_suffix("USDT_15m.csv.gz").map(String::from)).take(top).collect();
        let tfs = vec!["15m".to_string(), "4h".to_string()];
        set(st, "로컬 데이터 읽는 중".into(), 0.1);
        let clock = Rc::new(Cell::new(start));
        let mk = crate::replay::Replay::load(&dir, &coins, &tfs, clock.clone());
        return simulate(st, cfg, balance, Box::new(mk), clock, start, end);
    }
    let mut f = Futures::new(LIVE, None);
    let infos = f.perps()?;
    let qv = f.quote_volumes()?;
    let mut syms: Vec<(f64, String)> = infos
        .iter()
        .filter(|i| !cfg.exclude.contains(&i.symbol))
        .filter_map(|i| qv.get(&i.symbol).map(|q| (*q, i.symbol.clone())))
        .collect();
    syms.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap());
    let mut list: Vec<String> = syms.into_iter().take(top).map(|x| x.1).collect();
    if !list.contains(&"BTCUSDT".to_string()) {
        list.push("BTCUSDT".into());
    }
    let mut tfs: Vec<String> = cfg.strategies.iter().map(|s| s.tf.clone()).collect();
    tfs.push("15m".into());
    if cfg.strategies.iter().any(|s| s.htf_ema_gap_min_pct.is_some() || s.btc_ema_gap_min_pct.is_some()) {
        tfs.push("4h".into());
    }
    tfs.sort();
    tfs.dedup();
    let end = now_ms();
    let start = end - days * 86_400_000;
    let total = (list.len() * tfs.len()) as f64;
    let mut data = HashMap::new();
    let mut i = 0.0;
    for sym in &list {
        for tf in &tfs {
            set(st, format!("시세 받는 중 {sym} {tf}"), 0.6 * i / total);
            let warm = cfg.kline_limit.max(300) as i64 * tf_ms(tf); // 지표 계산용 앞쪽 여유
            match f.klines_range(sym, tf, start - warm, end) {
                Ok(k) if !k.is_empty() => {
                    data.insert((sym.clone(), tf.clone()), k);
                }
                Ok(_) => {}
                Err(e) => return Err(format!("{sym} {tf} 시세 받기 실패: {e}")),
            }
            i += 1.0;
        }
    }
    let clock = Rc::new(Cell::new(start));
    let mk = crate::replay::Replay::from_data(data, clock.clone());
    simulate(st, cfg, balance, Box::new(mk), clock, start, end)
}

fn simulate(st: &Shared, cfg: &mut Config, balance: f64, mk: Box<dyn Market>, clock: Rc<Cell<i64>>, start: i64, end: i64) -> Result<(), String> {
    // 봇 그대로 돌리기
    cfg.mode = "paper".into();
    cfg.check_tf = "15m".into();
    cfg.paper_start_balance = balance;
    cfg.db_path = DB.into();
    let _ = std::fs::remove_file(DB);
    let _ = std::fs::remove_file(format!("{DB}-wal"));
    let _ = std::fs::remove_file(format!("{DB}-shm"));
    let db = Db::open(DB);
    let ex = cfg.exchange.clone();
    let mut bot = Bot::new(cfg.clone(), db, mk, Box::new(Paper { start_balance: balance, check_tf: "15m".into(), exchange: ex }), "STOP_BACKTEST_UNUSED".into());
    bot.quiet = true;
    let step = tf_ms("15m");
    let mut t = start / step * step;
    let steps = ((end - t) / step).max(1) as f64;
    let mut k = 0.0;
    while t < end - step {
        clock.set(t + 5_000);
        bot.tick();
        t += step;
        k += 1.0;
        if (k as i64) % 96 == 0 {
            set(st, "돌리는 중".into(), 0.6 + 0.4 * k / steps);
        }
    }
    Ok(())
}

/// 결과 (기록 파일에서)
pub fn result() -> Value {
    let Ok(c) = rusqlite::Connection::open_with_flags(DB, rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY) else { return Value::Null };
    let q = |sql: &str| -> Vec<Value> {
        let Ok(mut st) = c.prepare(sql) else { return vec![] };
        let names: Vec<String> = st.column_names().iter().map(|s| s.to_string()).collect();
        st.query_map([], |r| {
            let mut m = serde_json::Map::new();
            for (i, n) in names.iter().enumerate() {
                let v: rusqlite::types::Value = r.get(i)?;
                m.insert(n.clone(), match v {
                    rusqlite::types::Value::Integer(x) => json!(x),
                    rusqlite::types::Value::Real(x) => json!(x),
                    rusqlite::types::Value::Text(x) => json!(x),
                    _ => Value::Null,
                });
            }
            Ok(Value::Object(m))
        })
        .map(|it| it.filter_map(|x| x.ok()).collect())
        .unwrap_or_default()
    };
    json!({
        "summary": q("SELECT COUNT(*) n, COALESCE(SUM(pnl),0) pnl, COALESCE(SUM(pnl>0),0) wins, COALESCE(SUM(reason='강제청산'),0) liqs, COALESCE(AVG(pct),0) avg_pct,
                      COALESCE(SUM(CASE WHEN pnl>0 THEN pnl END),0) gross_win, COALESCE(-SUM(CASE WHEN pnl<0 THEN pnl END),0) gross_loss FROM trades").first().cloned(),
        "by_strategy": q("SELECT strategy, COUNT(*) n, COALESCE(SUM(pnl),0) pnl, COALESCE(AVG(pnl>0),0) win, COALESCE(AVG(pct),0) avg_pct FROM trades GROUP BY strategy"),
        "equity": q("SELECT time t, balance v FROM equity ORDER BY time"),
        "trades": q("SELECT * FROM trades ORDER BY close_time DESC LIMIT 500"),
    })
}
