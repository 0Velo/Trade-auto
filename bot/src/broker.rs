//! 브로커: 페이퍼(가상 체결) / 바이낸스(데모·실전). 봇 로직은 둘을 똑같이 다룸.
use std::collections::HashMap;

use crate::binance::Futures;
use crate::config::tf_ms;
use crate::db::{Db, Position};
use crate::market::{Market, SymInfo};

pub const TAKER: f64 = 0.0005;
pub const MAKER: f64 = 0.0002;
pub const SLIP: f64 = 0.0002;
pub const FUNDING_8H: f64 = 0.0001;
pub const MMR: f64 = 0.005;

pub fn liq_price(entry: f64, side: i32, lev: u32) -> f64 {
    entry * (1.0 - side as f64 * (1.0 / lev as f64 - MMR))
}

pub struct Fill {
    pub qty: f64,
    pub qty_str: String,
    pub entry: f64,
    pub liq: f64,
    pub fees: f64,
}

pub struct Closed {
    pub symbol: String,
    pub exit: f64,
    pub reason: String,
    pub pnl: f64,
    pub time: i64,
}

pub trait Broker {
    fn mode(&self) -> &str;
    fn balance(&mut self, db: &Db) -> Result<f64, String>;
    fn open(&mut self, info: &SymInfo, side: i32, margin: f64, lev: u32, price: f64) -> Result<Option<Fill>, String>;
    /// 익절 지정가 걸기 (페이퍼는 장부에만). 주문번호
    fn set_tp(&mut self, info: &SymInfo, side: i32, qty_str: &str, price: f64) -> Result<i64, String>;
    /// 시장가 청산 → (체결가, 이번 거래 총손익 USDT)
    fn close(&mut self, p: &Position, price: f64, now: i64) -> Result<(f64, f64), String>;
    /// 거래소에서 닫힌 포지션(익절 체결·강제청산·수동) 확인 + 현재가
    fn sync(&mut self, m: &mut dyn Market, db: &Db, pos: &[Position], now: i64) -> Result<(Vec<Closed>, HashMap<String, f64>), String>;
}

// ---------------- 페이퍼 ----------------
pub struct Paper {
    pub start_balance: f64,
    pub check_tf: String,
}

fn paper_pnl(p: &Position, px: f64, exit_fee: f64, t: i64) -> f64 {
    let hours = (t - p.open_time) as f64 / 3_600_000.0;
    let funding = p.qty * p.entry * FUNDING_8H * hours / 8.0;
    p.side as f64 * (px - p.entry) * p.qty - p.fees - p.qty * px * exit_fee - funding
}

impl Broker for Paper {
    fn mode(&self) -> &str {
        "paper"
    }
    fn balance(&mut self, db: &Db) -> Result<f64, String> {
        let realized = db.sum_pnl_since(0, "paper");
        let used: f64 = db.positions().iter().map(|p| p.margin + p.fees).sum();
        Ok(self.start_balance + realized - used)
    }
    fn open(&mut self, info: &SymInfo, side: i32, margin: f64, lev: u32, price: f64) -> Result<Option<Fill>, String> {
        let entry = price * (1.0 + side as f64 * SLIP);
        let (qty, qty_str) = info.qty(margin * lev as f64 / entry);
        if qty < info.min_qty || qty * entry < info.min_notional {
            return Ok(None);
        }
        Ok(Some(Fill { qty, qty_str, entry, liq: liq_price(entry, side, lev), fees: qty * entry * TAKER }))
    }
    fn set_tp(&mut self, _: &SymInfo, _: i32, _: &str, _: f64) -> Result<i64, String> {
        Ok(0)
    }
    fn close(&mut self, p: &Position, price: f64, now: i64) -> Result<(f64, f64), String> {
        let px = price * (1.0 - p.side as f64 * SLIP);
        Ok((px, paper_pnl(p, px, TAKER, now)))
    }
    fn sync(&mut self, m: &mut dyn Market, db: &Db, pos: &[Position], now: i64) -> Result<(Vec<Closed>, HashMap<String, f64>), String> {
        let step = tf_ms(&self.check_tf);
        let mut closed = vec![];
        let mut marks = HashMap::new();
        for p in pos {
            let need = ((now - p.last_check) / step + 2).clamp(2, 1000) as usize;
            let ks = m.klines(&p.symbol, &self.check_tf, need)?;
            let mut last = p.last_check;
            let mut done = false;
            for k in ks.iter() {
                if k.close_time >= now || k.open_time < p.open_time - step || k.close_time <= p.last_check {
                    continue;
                }
                let liq_hit = if p.side > 0 { k.low <= p.liq } else { k.high >= p.liq };
                let tp_hit = p.tp > 0.0 && if p.side > 0 { k.high >= p.tp } else { k.low <= p.tp };
                if liq_hit {
                    // 보수적으로: 같은 봉에서 둘 다 닿으면 청산 먼저
                    closed.push(Closed { symbol: p.symbol.clone(), exit: p.liq, reason: "강제청산".into(), pnl: -p.margin - p.fees, time: k.close_time });
                    done = true;
                    break;
                }
                if tp_hit {
                    closed.push(Closed { symbol: p.symbol.clone(), exit: p.tp, reason: "익절".into(), pnl: paper_pnl(p, p.tp, MAKER, k.close_time), time: k.close_time });
                    done = true;
                    break;
                }
                last = k.close_time;
                marks.insert(p.symbol.clone(), k.close);
            }
            if !done {
                db.c.execute("UPDATE positions SET last_check=? WHERE symbol=?", rusqlite::params![last, p.symbol]).ok();
            }
        }
        Ok((closed, marks))
    }
}

// ---------------- 바이낸스 (데모/실전) ----------------
pub struct Live {
    pub f: Futures,
    pub mode: String,
}

impl Broker for Live {
    fn mode(&self) -> &str {
        &self.mode
    }
    fn balance(&mut self, _: &Db) -> Result<f64, String> {
        self.f.balance_usdt().map_err(|e| e.to_string())
    }
    fn open(&mut self, info: &SymInfo, side: i32, margin: f64, lev: u32, price: f64) -> Result<Option<Fill>, String> {
        let sym = &info.symbol;
        self.f.set_isolated(sym).map_err(|e| e.to_string())?;
        let got = self.f.set_leverage(sym, lev).map_err(|e| e.to_string())?;
        if got != lev {
            return Err(format!("{sym}: {lev}배 불가 (최대 {got}배)"));
        }
        let (qty, qty_str) = info.qty(margin * lev as f64 / price);
        if qty < info.min_qty || qty * price < info.min_notional {
            return Ok(None);
        }
        let (filled, avg) = self.f.market(sym, side, &qty_str, false).map_err(|e| e.to_string())?;
        if filled == 0.0 {
            return Ok(None);
        }
        let (_, filled_str) = info.qty(filled);
        let liq = self.f.positions().ok().and_then(|m| m.get(sym.as_str()).map(|p| p.liq)).filter(|l| *l > 0.0).unwrap_or(liq_price(avg, side, lev));
        Ok(Some(Fill { qty: filled, qty_str: filled_str, entry: avg, liq, fees: filled * avg * TAKER }))
    }
    fn set_tp(&mut self, info: &SymInfo, side: i32, qty_str: &str, price: f64) -> Result<i64, String> {
        let (_, px) = info.price(price, side > 0);
        self.f.limit_reduce(&info.symbol, side, qty_str, &px).map_err(|e| e.to_string())
    }
    fn close(&mut self, p: &Position, price: f64, _now: i64) -> Result<(f64, f64), String> {
        self.f.cancel_all(&p.symbol).ok();
        let (_, avg) = self.f.market(&p.symbol, -p.side, &p.qty_str, true).map_err(|e| e.to_string())?;
        std::thread::sleep(std::time::Duration::from_millis(500));
        let (pnl, _) = self.f.realized_since(&p.symbol, p.open_time - 1000).map_err(|e| e.to_string())?;
        Ok((if avg > 0.0 { avg } else { price }, pnl))
    }
    fn sync(&mut self, _m: &mut dyn Market, db: &Db, pos: &[Position], now: i64) -> Result<(Vec<Closed>, HashMap<String, f64>), String> {
        let ex = self.f.positions().map_err(|e| e.to_string())?;
        let mut closed = vec![];
        let mut marks = HashMap::new();
        let mut liqs: Option<Vec<String>> = None;
        for p in pos {
            if let Some(e) = ex.get(&p.symbol) {
                if e.side == p.side {
                    marks.insert(p.symbol.clone(), e.mark);
                    if (e.qty - p.qty).abs() > 1e-12 {
                        db.c.execute("UPDATE positions SET qty=? WHERE symbol=?", rusqlite::params![e.qty, p.symbol]).ok();
                    }
                    // 익절 주문이 사라졌으면 다시 걸기 (bot 이 처리하도록 표시)
                    if p.tp > 0.0 && p.tp_order != 0 {
                        if let Ok(ids) = self.f.open_order_ids(&p.symbol) {
                            if !ids.contains(&p.tp_order) {
                                db.c.execute("UPDATE positions SET tp_order=0 WHERE symbol=?", [&p.symbol]).ok();
                            }
                        }
                    }
                    continue;
                }
            }
            if liqs.is_none() {
                let since = pos.iter().map(|q| q.open_time).min().unwrap_or(now) - 1000;
                liqs = Some(self.f.liquidated_symbols_since(since).unwrap_or_default());
            }
            let mut reason = "외부 청산(수동)".to_string();
            if liqs.as_ref().unwrap().contains(&p.symbol) {
                reason = "강제청산".into();
            } else if p.tp_order != 0 {
                if let Ok(s) = self.f.order_status(&p.symbol, p.tp_order) {
                    if s == "FILLED" {
                        reason = "익절".into();
                    }
                }
            }
            let (pnl, last) = self.f.realized_since(&p.symbol, p.open_time - 1000).map_err(|e| e.to_string())?;
            self.f.cancel_all(&p.symbol).ok();
            closed.push(Closed { symbol: p.symbol.clone(), exit: last, reason, pnl, time: now });
        }
        Ok((closed, marks))
    }
}
