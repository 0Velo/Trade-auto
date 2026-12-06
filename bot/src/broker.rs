//! 브로커: 페이퍼(가상 체결) / 바이낸스(데모·실전). 봇 로직은 둘을 똑같이 다룸.
use std::collections::HashMap;

use crate::exchange::{fees, Exchange};
use crate::config::tf_ms;
use crate::db::{Db, Position};
use crate::market::{Market, SymInfo};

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
    fn set_tp(&mut self, info: &SymInfo, side: i32, qty_str: &str, price: f64) -> Result<String, String>;
    /// 시장가 청산 → (체결가, 이번 거래 총손익 USDT)
    fn close(&mut self, p: &Position, price: f64, now: i64) -> Result<(f64, f64), String>;
    /// 거래소에서 닫힌 포지션(익절 체결·강제청산·수동) 확인 + 현재가
    fn sync(&mut self, m: &mut dyn Market, db: &Db, pos: &[Position], now: i64) -> Result<(Vec<Closed>, HashMap<String, f64>), String>;
    /// 주기 관리: 시계 다시 맞추기 등. 경고할 내용이 있으면 돌려줌
    fn maintain(&mut self, _db: &Db, _now: i64) -> Vec<String> {
        vec![]
    }
}

// ---------------- 페이퍼 ----------------
pub struct Paper {
    pub start_balance: f64,
    pub check_tf: String,
    /// 어느 거래소 수수료로 계산할지
    pub exchange: String,
    /// "paper" 또는 "signal" (신호만 받기: 주문 없이 가상으로 성적만 기록)
    pub label: &'static str,
}

fn paper_pnl(p: &Position, px: f64, exit_fee: f64, t: i64) -> f64 {
    let hours = (t - p.open_time) as f64 / 3_600_000.0;
    let funding = p.qty * p.entry * FUNDING_8H * hours / 8.0;
    p.side as f64 * (px - p.entry) * p.qty - p.fees - p.qty * px * exit_fee - funding
}

impl Broker for Paper {
    fn mode(&self) -> &str {
        self.label
    }
    fn balance(&mut self, db: &Db) -> Result<f64, String> {
        let realized = db.sum_pnl_since(0, self.label);
        let used: f64 = db.positions().iter().map(|p| p.margin + p.fees).sum();
        Ok(self.start_balance + realized - used)
    }
    fn open(&mut self, info: &SymInfo, side: i32, margin: f64, lev: u32, price: f64) -> Result<Option<Fill>, String> {
        let entry = price * (1.0 + side as f64 * SLIP);
        let (qty, qty_str) = info.qty(margin * lev as f64 / entry);
        if qty < info.min_qty || qty * entry < info.min_notional {
            return Ok(None);
        }
        Ok(Some(Fill { qty, qty_str, entry, liq: liq_price(entry, side, lev), fees: qty * entry * fees(&self.exchange).0 }))
    }
    fn set_tp(&mut self, _: &SymInfo, _: i32, _: &str, _: f64) -> Result<String, String> {
        Ok(String::new())
    }
    fn close(&mut self, p: &Position, price: f64, now: i64) -> Result<(f64, f64), String> {
        let px = price * (1.0 - p.side as f64 * SLIP);
        Ok((px, paper_pnl(p, px, fees(&self.exchange).0, now)))
    }
    fn sync(&mut self, m: &mut dyn Market, db: &Db, pos: &[Position], now: i64) -> Result<(Vec<Closed>, HashMap<String, f64>), String> {
        let step = tf_ms(&self.check_tf);
        let mut closed = vec![];
        let mut marks = HashMap::new();
        for p0 in pos {
            let mut p = p0.clone();
            let need = ((now - p.last_check) / step + 2).clamp(2, 1000) as usize;
            let ks = m.klines(&p.symbol, &self.check_tf, need)?;
            let mut last = p.last_check;
            let mut done = false;
            let (tk, mk) = fees(&self.exchange);
            for k in ks.iter() {
                if k.close_time >= now || k.open_time < p.open_time - step || k.close_time <= p.last_check {
                    continue;
                }
                let (adv, fav) = if p.side > 0 { (k.low, k.high) } else { (k.high, k.low) };
                let sym = p.symbol.clone();
                // 1) 손절 · 트레일링 · 본절: 이 봉 전까지의 최고점 기준 (보수적: 같은 봉에서 최고점 갱신 후 바로 정리 안 함)
                if let Some((lvl, why)) = p.exit_floor() {
                    if p.margin_pct(adv) <= lvl {
                        // 봉이 이미 그 아래에서 시작했으면(갭) 시가에 체결
                        let px = if p.margin_pct(k.open) <= lvl { k.open } else { p.price_at(lvl) };
                        let liq_first = if p.side > 0 { px <= p.liq } else { px >= p.liq };
                        if !liq_first {
                            let px = px * (1.0 - p.side as f64 * SLIP);
                            closed.push(Closed { symbol: sym, exit: px, reason: why.into(), pnl: paper_pnl(&p, px, tk, k.close_time), time: k.close_time });
                            done = true;
                            break;
                        }
                    }
                }
                // 2) 강제청산
                if (p.side > 0 && k.low <= p.liq) || (p.side < 0 && k.high >= p.liq) {
                    closed.push(Closed { symbol: sym, exit: p.liq, reason: "강제청산".into(), pnl: -p.margin - p.fees, time: k.close_time });
                    done = true;
                    break;
                }
                // 3) 익절 지정가
                if p.tp > 0.0 && ((p.side > 0 && k.high >= p.tp) || (p.side < 0 && k.low <= p.tp)) {
                    closed.push(Closed { symbol: sym, exit: p.tp, reason: "익절".into(), pnl: paper_pnl(&p, p.tp, mk, k.close_time), time: k.close_time });
                    done = true;
                    break;
                }
                // 4) 보유시간
                if p.ex.max_hold_h > 0.0 && (k.close_time - p.open_time) as f64 / 3_600_000.0 >= p.ex.max_hold_h {
                    let px = k.close * (1.0 - p.side as f64 * SLIP);
                    closed.push(Closed { symbol: sym, exit: px, reason: "보유시간 초과".into(), pnl: paper_pnl(&p, px, tk, k.close_time), time: k.close_time });
                    done = true;
                    break;
                }
                p.peak = p.peak.max(p.margin_pct(fav));
                last = k.close_time;
                marks.insert(p.symbol.clone(), k.close);
            }
            if !done {
                db.c.execute("UPDATE positions SET last_check=?, peak=? WHERE symbol=?", rusqlite::params![last, p.peak, p.symbol]).ok();
            }
        }
        Ok((closed, marks))
    }
}

/// 거래소 손익 기록을 못 받았을 때 추정 손익 (수수료 포함)
fn est_pnl(p: &Position, px: f64, fee: f64) -> f64 {
    p.side as f64 * (px - p.entry) * p.qty - p.fees - p.qty * px * fee
}

// ---------------- 실거래 (거래소 데모/실전) ----------------
pub struct Live {
    pub x: Box<dyn Exchange>,
    pub mode: String,
    pub synced_at: i64,
    pub orphan_at: i64,
}

impl Broker for Live {
    fn mode(&self) -> &str {
        &self.mode
    }
    fn maintain(&mut self, db: &Db, now: i64) -> Vec<String> {
        let mut warn = vec![];
        // 1시간마다 거래소 시계에 다시 맞추기 (PC 시계가 밀리면 주문이 거부됨)
        if now - self.synced_at > 3_600_000 {
            self.synced_at = now;
            if let Err(e) = self.x.sync_time() {
                warn.push(format!("거래소 시계 맞추기 실패: {e}"));
            }
        }
        // 봇 기록에 없는 포지션 (봇이 주문 직후 꺼졌거나, 직접 연 포지션) 알려주기 — 30분마다
        if now - self.orphan_at > 1_800_000 {
            self.orphan_at = now;
            if let Ok(ex) = self.x.positions() {
                let mine: Vec<String> = db.positions().into_iter().map(|p| p.symbol).collect();
                let other: Vec<String> = ex.keys().filter(|s| !mine.contains(s)).cloned().collect();
                if !other.is_empty() {
                    warn.push(format!("봇 기록에 없는 포지션 {}개: {} — 봇은 관리하지 않아요. 직접 연 게 아니면 거래소에서 확인·정리하세요", other.len(), other.join(", ")));
                }
            }
        }
        warn
    }
    fn balance(&mut self, _: &Db) -> Result<f64, String> {
        self.x.balance_usdt().map_err(|e| e.to_string())
    }
    fn open(&mut self, info: &SymInfo, side: i32, margin: f64, lev: u32, price: f64) -> Result<Option<Fill>, String> {
        let sym = &info.symbol;
        let got = self.x.prepare(sym, lev).map_err(|e| e.to_string())?;
        if got != lev {
            return Err(format!("{sym}: {lev}배 불가 (설정된 레버리지 {got}배)"));
        }
        let (qty, qty_str) = info.qty(margin * lev as f64 / price);
        if qty < info.min_qty || qty * price < info.min_notional {
            return Ok(None);
        }
        let (filled, avg) = self.x.market(sym, side, &qty_str, false).map_err(|e| e.to_string())?;
        if filled == 0.0 || avg == 0.0 {
            return Ok(None);
        }
        let (_, filled_str) = info.qty(filled);
        let liq = self.x.positions().ok().and_then(|m| m.get(sym.as_str()).map(|p| p.liq)).filter(|l| *l > 0.0).unwrap_or(liq_price(avg, side, lev));
        Ok(Some(Fill { qty: filled, qty_str: filled_str, entry: avg, liq, fees: filled * avg * fees(self.x.name()).0 }))
    }
    fn set_tp(&mut self, info: &SymInfo, side: i32, qty_str: &str, price: f64) -> Result<String, String> {
        let (_, px) = info.price(price, side > 0);
        self.x.limit_reduce(&info.symbol, side, qty_str, &px).map_err(|e| e.to_string())
    }
    fn close(&mut self, p: &Position, price: f64, _now: i64) -> Result<(f64, f64), String> {
        self.x.cancel_all(&p.symbol).ok();
        let (_, avg) = self.x.market(&p.symbol, -p.side, &p.qty_str, true).map_err(|e| e.to_string())?;
        let px = if avg > 0.0 { avg } else { price };
        // 주문은 이미 체결됨 → 여기서부터는 실패해도 '청산됨' 으로 기록. 거래소 손익 기록이 늦게 생길 수 있어 몇 번 확인
        for wait in [800u64, 1500, 3000] {
            std::thread::sleep(std::time::Duration::from_millis(wait));
            if let Ok(ci) = self.x.close_info(&p.symbol, p.open_time - 1000) {
                if ci.pnl != 0.0 || ci.exit > 0.0 {
                    return Ok((px, ci.pnl));
                }
            }
        }
        Ok((px, est_pnl(p, px, fees(self.x.name()).0)))
    }
    fn sync(&mut self, _m: &mut dyn Market, db: &Db, pos: &[Position], now: i64) -> Result<(Vec<Closed>, HashMap<String, f64>), String> {
        let ex = self.x.positions().map_err(|e| e.to_string())?;
        let mut closed = vec![];
        let mut marks = HashMap::new();
        for p in pos {
            if let Some(e) = ex.get(&p.symbol) {
                if e.side == p.side {
                    marks.insert(p.symbol.clone(), e.mark);
                    if (e.qty - p.qty).abs() > 1e-12 {
                        db.c.execute("UPDATE positions SET qty=? WHERE symbol=?", rusqlite::params![e.qty, p.symbol]).ok();
                    }
                    // 익절 주문이 사라졌으면 표시 → bot 이 다시 걸음
                    if p.tp > 0.0 && !p.tp_order.is_empty() {
                        if let Ok(ids) = self.x.open_order_ids(&p.symbol) {
                            if !ids.contains(&p.tp_order) && !self.x.order_filled(&p.symbol, &p.tp_order).unwrap_or(false) {
                                db.c.execute("UPDATE positions SET tp_order='' WHERE symbol=?", [&p.symbol]).ok();
                            }
                        }
                    }
                    continue;
                }
            }
            // 거래소에서 포지션이 사라짐 → 왜 닫혔는지 확인 (손익 기록이 늦게 생기면 최대 1분 기다림)
            let key = format!("gone:{}", p.symbol);
            let first = db.get(&key).and_then(|v| v.parse::<i64>().ok()).unwrap_or_else(|| {
                db.set(&key, &now.to_string());
                now
            });
            let mut ci = self.x.close_info(&p.symbol, p.open_time - 1000).map_err(|e| e.to_string())?;
            if ci.pnl == 0.0 && ci.exit == 0.0 {
                if now - first < 60_000 {
                    continue; // 다음 확인 때 다시
                }
                let px = if p.mark > 0.0 { p.mark } else { p.entry };
                ci = crate::exchange::CloseInfo { pnl: est_pnl(p, px, fees(self.x.name()).0), exit: px, liquidated: false };
            }
            db.c.execute("DELETE FROM kv WHERE k=?", [&key]).ok();
            let tp_filled = !p.tp_order.is_empty() && self.x.order_filled(&p.symbol, &p.tp_order).unwrap_or(false);
            let reason = if ci.liquidated || (!tp_filled && ci.pnl <= -0.9 * p.margin) {
                "강제청산"
            } else if tp_filled {
                "익절"
            } else {
                "외부 청산(수동)"
            };
            self.x.cancel_all(&p.symbol).ok();
            closed.push(Closed { symbol: p.symbol.clone(), exit: ci.exit, reason: reason.into(), pnl: ci.pnl, time: now });
        }
        Ok((closed, marks))
    }
}
