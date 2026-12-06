//! SQLite 기록: 거래 / 열린 포지션 / 신호(성적표) / 잔고 / 이벤트 / 상태값.
use rusqlite::{params, Connection, OptionalExtension};

const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS trades(
  id INTEGER PRIMARY KEY, open_time INTEGER, close_time INTEGER, symbol TEXT, side INTEGER, lev INTEGER,
  margin REAL, notional REAL, entry REAL, exit REAL, pnl REAL, pct REAL, reason TEXT, strategy TEXT, mode TEXT);
CREATE TABLE IF NOT EXISTS positions(
  symbol TEXT PRIMARY KEY, side INTEGER, qty REAL, qty_str TEXT, entry REAL, lev INTEGER, margin REAL, open_time INTEGER,
  strategy TEXT, tp REAL, liq REAL, peak REAL, tp_order TEXT, last_check INTEGER, fees REAL, mark REAL, exits TEXT);
CREATE TABLE IF NOT EXISTS signals(
  id INTEGER PRIMARY KEY, time INTEGER, symbol TEXT, strategy TEXT, side INTEGER, price REAL, traded INTEGER,
  eval_price REAL, hit INTEGER);
CREATE TABLE IF NOT EXISTS equity(time INTEGER PRIMARY KEY, balance REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, time INTEGER, level TEXT, msg TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE INDEX IF NOT EXISTS sig_eval ON signals(hit, time);
CREATE INDEX IF NOT EXISTS trades_close ON trades(close_time);
";

/// 진입할 때 정해지는 청산 규칙 (증거금 %, 0 = 끔)
#[derive(Clone, Copy, Debug, Default, serde::Serialize, serde::Deserialize)]
pub struct PosExits {
    pub stop: f64,
    pub trail_start: f64,
    pub trail_gap: f64,
    pub be_trig: f64,
    pub be_floor: f64,
    pub max_hold_h: f64,
}

#[derive(Clone, Debug)]
pub struct Position {
    pub symbol: String,
    pub side: i32,
    pub qty: f64,
    pub qty_str: String,
    pub entry: f64,
    pub lev: u32,
    pub margin: f64,
    pub open_time: i64,
    pub strategy: String,
    pub tp: f64,
    pub liq: f64,
    pub peak: f64,
    pub tp_order: String,
    pub last_check: i64,
    pub fees: f64,
    pub mark: f64,
    pub ex: PosExits,
    /// 진입 근거 (조건별 값)
    pub info: String,
}

impl Position {
    /// 증거금 % 가 m 이 되는 가격
    pub fn price_at(&self, m: f64) -> f64 {
        self.entry * (1.0 + self.side as f64 * m / 100.0 / self.lev as f64)
    }
    /// 지금 peak 기준으로 정리해야 하는 최저 증거금 % (없으면 None) 와 사유
    pub fn exit_floor(&self) -> Option<(f64, &'static str)> {
        let e = &self.ex;
        let mut best: Option<(f64, &'static str)> = None;
        let mut take = |lvl: f64, why: &'static str| {
            if best.map(|b| lvl > b.0).unwrap_or(true) {
                best = Some((lvl, why));
            }
        };
        if e.stop > 0.0 {
            take(-e.stop, "손절");
        }
        if e.trail_start > 0.0 && self.peak >= e.trail_start {
            take(self.peak - e.trail_gap, "트레일링 익절");
        }
        if e.be_trig > 0.0 && self.peak >= e.be_trig {
            take(e.be_floor, "본절");
        }
        best
    }
    /// 현재 가격 기준 증거금 수익률 (%)
    pub fn margin_pct(&self, px: f64) -> f64 {
        self.side as f64 * (px - self.entry) / self.entry * self.lev as f64 * 100.0
    }
}

pub struct Db {
    pub c: Connection,
}

impl Db {
    pub fn open(path: &str) -> Db {
        let c = Connection::open(path).expect("DB 열기 실패");
        c.pragma_update(None, "journal_mode", "WAL").ok();
        c.pragma_update(None, "busy_timeout", 5000).ok();
        c.execute_batch(SCHEMA).expect("DB 스키마");
        let _ = c.execute("ALTER TABLE positions ADD COLUMN exits TEXT", []); // 예전 기록 파일 호환
        let _ = c.execute("ALTER TABLE positions ADD COLUMN info TEXT", []);
        let _ = c.execute("ALTER TABLE trades ADD COLUMN info TEXT", []);
        let _ = c.execute("ALTER TABLE signals ADD COLUMN info TEXT", []);
        Db { c }
    }

    pub fn get(&self, k: &str) -> Option<String> {
        self.c.query_row("SELECT v FROM kv WHERE k=?", [k], |r| r.get(0)).optional().ok().flatten()
    }
    pub fn set(&self, k: &str, v: &str) {
        self.c.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", [k, v]).ok();
    }
    pub fn event(&self, t: i64, level: &str, msg: &str) {
        self.c.execute("INSERT INTO events(time,level,msg) VALUES(?,?,?)", params![t, level, msg]).ok();
    }

    pub fn positions(&self) -> Vec<Position> {
        let mut st = self.c.prepare("SELECT symbol,side,qty,qty_str,entry,lev,margin,open_time,strategy,tp,liq,peak,tp_order,last_check,fees,mark,exits,info FROM positions").unwrap();
        st.query_map([], |r| {
            Ok(Position {
                symbol: r.get(0)?,
                side: r.get(1)?,
                qty: r.get(2)?,
                qty_str: r.get(3)?,
                entry: r.get(4)?,
                lev: r.get(5)?,
                margin: r.get(6)?,
                open_time: r.get(7)?,
                strategy: r.get(8)?,
                tp: r.get(9)?,
                liq: r.get(10)?,
                peak: r.get(11)?,
                tp_order: r.get(12)?,
                last_check: r.get(13)?,
                fees: r.get(14)?,
                mark: r.get(15)?,
                ex: r.get::<_, Option<String>>(16)?.and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default(),
                info: r.get::<_, Option<String>>(17)?.unwrap_or_default(),
            })
        })
        .unwrap()
        .filter_map(|x| x.ok())
        .collect()
    }

    pub fn put_position(&self, p: &Position) {
        self.c
            .execute(
                "INSERT OR REPLACE INTO positions(symbol,side,qty,qty_str,entry,lev,margin,open_time,strategy,tp,liq,peak,tp_order,last_check,fees,mark,exits,info) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                params![p.symbol, p.side, p.qty, p.qty_str, p.entry, p.lev, p.margin, p.open_time, p.strategy, p.tp, p.liq, p.peak, p.tp_order, p.last_check, p.fees, p.mark, serde_json::to_string(&p.ex).unwrap(), p.info],
            )
            .unwrap();
    }

    pub fn del_position(&self, sym: &str) {
        self.c.execute("DELETE FROM positions WHERE symbol=?", [sym]).ok();
    }

    #[allow(clippy::too_many_arguments)]
    pub fn add_trade(&self, p: &Position, close_time: i64, exit: f64, pnl: f64, reason: &str, mode: &str) {
        let pct = if p.margin > 0.0 { pnl / p.margin * 100.0 } else { 0.0 };
        self.c
            .execute(
                "INSERT INTO trades(open_time,close_time,symbol,side,lev,margin,notional,entry,exit,pnl,pct,reason,strategy,mode,info) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                params![p.open_time, close_time, p.symbol, p.side, p.lev, p.margin, p.qty * p.entry, p.entry, exit, pnl, pct, reason, p.strategy, mode, p.info],
            )
            .unwrap();
    }

    pub fn sum_pnl_since(&self, t: i64, mode: &str) -> f64 {
        self.c.query_row("SELECT COALESCE(SUM(pnl),0) FROM trades WHERE close_time>=? AND mode=?", params![t, mode], |r| r.get(0)).unwrap_or(0.0)
    }
    pub fn count_reason_since(&self, t: i64, reason: &str, mode: &str) -> i64 {
        self.c.query_row("SELECT COUNT(*) FROM trades WHERE close_time>=? AND reason=? AND mode=?", params![t, reason, mode], |r| r.get(0)).unwrap_or(0)
    }

    pub fn add_signal(&self, t: i64, sym: &str, strat: &str, side: i32, price: f64, traded: bool, info: &str) -> i64 {
        self.c.execute("INSERT INTO signals(time,symbol,strategy,side,price,traded,info) VALUES(?,?,?,?,?,?,?)", params![t, sym, strat, side, price, traded as i32, info]).ok();
        self.c.last_insert_rowid()
    }
    pub fn mark_traded(&self, id: i64) {
        self.c.execute("UPDATE signals SET traded=1 WHERE id=?", [id]).ok();
    }
    /// 1시간 지난 신호의 방향 적중 채점
    pub fn eval_signals(&self, now: i64, prices: &std::collections::HashMap<String, f64>) {
        let rows: Vec<(i64, String, i32, f64)> = {
            let mut st = self.c.prepare("SELECT id,symbol,side,price FROM signals WHERE hit IS NULL AND time<=?").unwrap();
            st.query_map([now - 3_600_000], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))).unwrap().filter_map(|x| x.ok()).collect()
        };
        for (id, sym, side, px) in rows {
            if let Some(&p) = prices.get(&sym) {
                let hit = (side as f64 * (p - px)) > 0.0;
                self.c.execute("UPDATE signals SET eval_price=?, hit=? WHERE id=?", params![p, hit as i32, id]).ok();
            }
        }
    }

    pub fn equity(&self, t: i64, bal: f64) {
        self.c.execute("INSERT OR REPLACE INTO equity VALUES(?,?)", params![t, bal]).ok();
    }
}
