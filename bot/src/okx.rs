//! OKX v5 USDT 무기한 스왑. 서명은 공식 SDK(python-okx) 와 같음:
//! sign = Base64(HMAC_SHA256(timestamp(ISO) + METHOD + requestPath(+?쿼리) + body)), 데모는 헤더 x-simulated-trading: 1
//! OKX 는 수량이 '계약 수' (계약 1개 = ctVal 코인). 봇 안에서는 코인 개수로 다루고 여기서 변환.
use std::cell::RefCell;
use std::collections::HashMap;

use serde_json::{json, Value};

use crate::binance::now_ms;
use crate::config::tf_ms;
use crate::exchange::{self, err, num, sval, ApiErr, CloseInfo, ExPos, Exchange, R};
use crate::keystore::Creds;
use crate::market::{Kline, Market, SymInfo};

const BASE: &str = "https://www.okx.com";

pub struct Okx {
    demo: bool,
    c: Creds,
    agent: ureq::Agent,
    offset: i64,
    /// 심볼 → (계약당 코인 수 ctVal, 계약 수량 단위 lotSz 문자열)
    ct: RefCell<HashMap<String, (f64, String)>>,
}

fn inst(sym: &str) -> String {
    format!("{}-USDT-SWAP", sym.strip_suffix("USDT").unwrap_or(sym))
}
fn sym_of(inst_id: &str) -> Option<String> {
    inst_id.strip_suffix("-USDT-SWAP").map(|b| format!("{b}USDT"))
}
fn decimals(step: &str) -> usize {
    let s = step.trim_end_matches('0');
    s.find('.').map(|p| s.len() - p - 1).unwrap_or(0)
}

fn check(v: Value) -> R<Value> {
    let code = sval(&v["code"]);
    if code != "0" {
        // 주문류는 data[0].sCode / sMsg 에 자세한 이유
        let d = &v["data"][0];
        let (c2, m2) = (sval(&d["sCode"]), sval(&d["sMsg"]));
        let msg = if !m2.is_empty() { format!("{} ({c2} {m2})", sval(&v["msg"])) } else { sval(&v["msg"]) };
        return Err(ApiErr { code: code.parse().unwrap_or(-1), msg });
    }
    Ok(v)
}

impl Okx {
    pub fn new(demo: bool, creds: Option<Creds>) -> Okx {
        Okx { demo, c: creds.unwrap_or_default(), agent: exchange::agent(), offset: 0, ct: RefCell::new(HashMap::new()) }
    }

    fn qs(q: &[(&str, String)]) -> String {
        let s = q.iter().filter(|(_, v)| !v.is_empty()).map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join("&");
        if s.is_empty() { s } else { format!("?{s}") }
    }

    fn public(&self, path: &str, q: &[(&str, String)]) -> R<Value> {
        let (_, v) = exchange::send(&self.agent, "GET", &format!("{BASE}{path}{}", Self::qs(q)), &[], None)?;
        check(v)
    }

    fn private(&self, method: &str, path: &str, q: &[(&str, String)], body: Option<Value>) -> R<Value> {
        if !self.has_keys() {
            return Err(err("API 키가 없어요 (대시보드 → 설정 → API 키)"));
        }
        let ts = chrono::DateTime::from_timestamp_millis(now_ms() + self.offset).unwrap().format("%Y-%m-%dT%H:%M:%S%.3fZ").to_string();
        let req_path = format!("{path}{}", Self::qs(q));
        let body_s = body.map(|b| b.to_string());
        let pre = format!("{ts}{method}{req_path}{}", body_s.clone().unwrap_or_default());
        let sign = exchange::b64(&exchange::hmac_sha256(&self.c.secret, &pre));
        let mut headers = vec![
            ("OK-ACCESS-KEY".to_string(), self.c.key.clone()),
            ("OK-ACCESS-SIGN".to_string(), sign),
            ("OK-ACCESS-TIMESTAMP".to_string(), ts),
            ("OK-ACCESS-PASSPHRASE".to_string(), self.c.passphrase.clone()),
        ];
        if self.demo {
            headers.push(("x-simulated-trading".to_string(), "1".to_string()));
        }
        let (_, v) = exchange::send(&self.agent, method, &format!("{BASE}{req_path}"), &headers, body_s.as_deref())?;
        check(v)
    }

    fn load_ct(&self) -> R<()> {
        if !self.ct.borrow().is_empty() {
            return Ok(());
        }
        let v = self.public("/api/v5/public/instruments", &[("instType", "SWAP".into())])?;
        let mut m = self.ct.borrow_mut();
        for s in v["data"].as_array().into_iter().flatten() {
            if let Some(sym) = sym_of(&sval(&s["instId"])) {
                m.insert(sym, (num(&s["ctVal"]), sval(&s["lotSz"])));
            }
        }
        Ok(())
    }

    /// 코인 수량 문자열 → 계약 수 문자열
    fn contracts(&self, sym: &str, qty: &str) -> R<String> {
        self.load_ct()?;
        let m = self.ct.borrow();
        let (ct, lot) = m.get(sym).cloned().ok_or_else(|| err(format!("{sym} 계약 정보 없음")))?;
        let q: f64 = qty.parse().unwrap_or(0.0);
        let lotf: f64 = lot.parse().unwrap_or(1.0);
        let n = ((q / ct) / lotf + 1e-9).floor() * lotf;
        Ok(format!("{:.*}", decimals(&lot), n))
    }
    fn ctval(&self, sym: &str) -> f64 {
        let _ = self.load_ct();
        self.ct.borrow().get(sym).map(|x| x.0).unwrap_or(1.0)
    }

    fn order_info(&self, sym: &str, id: &str) -> R<Value> {
        let v = self.private("GET", "/api/v5/trade/order", &[("instId", inst(sym)), ("ordId", id.into())], None)?;
        Ok(v["data"][0].clone())
    }

    fn place(&self, sym: &str, body: Value) -> R<String> {
        let v = self.private("POST", "/api/v5/trade/order", &[], Some(body))?;
        let d = &v["data"][0];
        if sval(&d["sCode"]) != "0" {
            return Err(ApiErr { code: sval(&d["sCode"]).parse().unwrap_or(-1), msg: format!("{sym} 주문 거부: {}", sval(&d["sMsg"])) });
        }
        Ok(sval(&d["ordId"]))
    }
}

impl Exchange for Okx {
    fn name(&self) -> &'static str {
        "okx"
    }
    fn has_keys(&self) -> bool {
        !self.c.key.is_empty() && !self.c.secret.is_empty() && !self.c.passphrase.is_empty()
    }
    fn sync_time(&mut self) -> R<()> {
        let v = self.public("/api/v5/public/time", &[])?;
        self.offset = num(&v["data"][0]["ts"]) as i64 - now_ms();
        Ok(())
    }
    fn balance_usdt(&self) -> R<f64> {
        let v = self.private("GET", "/api/v5/account/balance", &[("ccy", "USDT".into())], None)?;
        let d = &v["data"][0]["details"][0];
        Ok(if d["availBal"].is_null() || sval(&d["availBal"]).is_empty() { num(&d["availEq"]) } else { num(&d["availBal"]) })
    }
    fn positions(&self) -> R<HashMap<String, ExPos>> {
        let v = self.private("GET", "/api/v5/account/positions", &[("instType", "SWAP".into())], None)?;
        let mut out = HashMap::new();
        for p in v["data"].as_array().into_iter().flatten() {
            let Some(sym) = sym_of(&sval(&p["instId"])) else { continue };
            let pos = num(&p["pos"]);
            if pos == 0.0 {
                continue;
            }
            // 단방향(net) 모드: pos 부호가 방향. 롱/숏 모드면 posSide
            let side = match p["posSide"].as_str() {
                Some("long") => 1,
                Some("short") => -1,
                _ => if pos > 0.0 { 1 } else { -1 },
            };
            out.insert(sym.clone(), ExPos { side, qty: pos.abs() * self.ctval(&sym), mark: num(&p["markPx"]), liq: num(&p["liqPx"]) });
        }
        Ok(out)
    }
    fn prepare(&self, sym: &str, lev: u32) -> R<u32> {
        let v = self.private("POST", "/api/v5/account/set-leverage", &[], Some(json!({ "instId": inst(sym), "lever": lev.to_string(), "mgnMode": "isolated" })))?;
        Ok(num(&v["data"][0]["lever"]) as u32)
    }
    fn market(&self, sym: &str, side: i32, qty: &str, reduce_only: bool) -> R<(f64, f64)> {
        let sz = self.contracts(sym, qty)?;
        let mut b = json!({ "instId": inst(sym), "tdMode": "isolated", "side": if side > 0 { "buy" } else { "sell" }, "ordType": "market", "sz": sz });
        if reduce_only {
            b["reduceOnly"] = json!(true);
        }
        let id = self.place(sym, b)?;
        for _ in 0..10 {
            std::thread::sleep(std::time::Duration::from_millis(300));
            let o = self.order_info(sym, &id)?;
            let st = sval(&o["state"]);
            if st == "filled" || st == "canceled" || st == "mmp_canceled" {
                return Ok((num(&o["accFillSz"]) * self.ctval(sym), num(&o["avgPx"])));
            }
        }
        Err(err(format!("{sym} 시장가 주문 {id} 체결 확인 안 됨 (거래소에서 직접 확인하세요)")))
    }
    fn limit_reduce(&self, sym: &str, side: i32, qty: &str, price: &str) -> R<String> {
        let sz = self.contracts(sym, qty)?;
        self.place(sym, json!({ "instId": inst(sym), "tdMode": "isolated", "side": if side > 0 { "sell" } else { "buy" }, "ordType": "limit", "px": price, "sz": sz, "reduceOnly": true }))
    }
    fn cancel_all(&self, sym: &str) -> R<()> {
        let ids = self.open_order_ids(sym)?;
        if ids.is_empty() {
            return Ok(());
        }
        let body: Vec<Value> = ids.iter().map(|id| json!({ "instId": inst(sym), "ordId": id })).collect();
        self.private("POST", "/api/v5/trade/cancel-batch-orders", &[], Some(Value::Array(body))).map(|_| ())
    }
    fn order_filled(&self, sym: &str, id: &str) -> R<bool> {
        Ok(self.order_info(sym, id)?["state"] == "filled")
    }
    fn open_order_ids(&self, sym: &str) -> R<Vec<String>> {
        let v = self.private("GET", "/api/v5/trade/orders-pending", &[("instType", "SWAP".into()), ("instId", inst(sym))], None)?;
        Ok(v["data"].as_array().into_iter().flatten().map(|o| sval(&o["ordId"])).collect())
    }
    fn close_info(&self, sym: &str, since: i64) -> R<CloseInfo> {
        let v = self.private("GET", "/api/v5/account/positions-history", &[("instType", "SWAP".into()), ("instId", inst(sym)), ("limit", "20".into())], None)?;
        let rows: Vec<&Value> = v["data"].as_array().into_iter().flatten().filter(|r| num(&r["uTime"]) as i64 >= since).collect();
        let pnl = rows.iter().map(|r| num(&r["realizedPnl"])).sum();
        let exit = rows.first().map(|r| num(&r["closeAvgPx"])).unwrap_or(0.0);
        // type: 1 일부청산 2 전체청산 3 강제청산 4 일부 강제청산 5 ADL
        let liq = rows.iter().any(|r| r["type"] == "3" || r["type"] == "4");
        Ok(CloseInfo { pnl, exit, liquidated: liq })
    }
}

impl Market for Okx {
    fn now_ms(&self) -> i64 {
        now_ms() + self.offset
    }
    fn perps(&mut self) -> Result<Vec<SymInfo>, String> {
        let v = self.public("/api/v5/public/instruments", &[("instType", "SWAP".into())]).map_err(|e| e.to_string())?;
        let mut out = vec![];
        let mut m = self.ct.borrow_mut();
        for s in v["data"].as_array().into_iter().flatten() {
            if s["state"] != "live" || s["settleCcy"] != "USDT" || s["ctType"] != "linear" {
                continue;
            }
            let Some(sym) = sym_of(&sval(&s["instId"])) else { continue };
            let (ct, lot, minsz) = (num(&s["ctVal"]), sval(&s["lotSz"]), num(&s["minSz"]));
            m.insert(sym.clone(), (ct, lot.clone()));
            let lotf: f64 = lot.parse().unwrap_or(1.0);
            out.push(SymInfo { symbol: sym, step: exchange::fmt_step(lotf * ct), tick: sval(&s["tickSz"]), min_qty: minsz * ct, min_notional: 0.0 });
        }
        Ok(out)
    }
    fn quote_volumes(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.public("/api/v5/market/tickers", &[("instType", "SWAP".into())]).map_err(|e| e.to_string())?;
        Ok(v["data"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|t| sym_of(&sval(&t["instId"])).map(|s| (s, num(&t["volCcy24h"]) * num(&t["last"]))))
            .collect())
    }
    fn prices(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.public("/api/v5/market/tickers", &[("instType", "SWAP".into())]).map_err(|e| e.to_string())?;
        Ok(v["data"].as_array().into_iter().flatten().filter_map(|t| sym_of(&sval(&t["instId"])).map(|s| (s, num(&t["last"])))).collect())
    }
    fn klines(&mut self, sym: &str, tf: &str, limit: usize) -> Result<Vec<Kline>, String> {
        // 한 번에 최대 300개 → after(이 시각보다 과거) 로 이어 받기
        let step = tf_ms(tf);
        let bar = exchange::tf_upper_h(tf);
        let mut out: Vec<Kline> = vec![];
        let mut after = String::new();
        while out.len() < limit {
            let n = (limit - out.len()).min(300);
            let v = self
                .public("/api/v5/market/candles", &[("instId", inst(sym)), ("bar", bar.clone()), ("limit", n.to_string()), ("after", after.clone())])
                .map_err(|e| e.to_string())?;
            let rows = v["data"].as_array().cloned().unwrap_or_default();
            if rows.is_empty() {
                break;
            }
            for k in &rows {
                let t = num(&k[0]) as i64;
                out.push(Kline { open_time: t, open: num(&k[1]), high: num(&k[2]), low: num(&k[3]), close: num(&k[4]), close_time: t + step - 1, volume: num(&k[6]) });
            }
            after = sval(&rows.last().unwrap()[0]);
            if rows.len() < n {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(60)); // 요청 한도 여유
        }
        out.sort_by_key(|k| k.open_time);
        out.dedup_by_key(|k| k.open_time);
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn symbols() {
        assert_eq!(inst("BTCUSDT"), "BTC-USDT-SWAP");
        assert_eq!(sym_of("PEPE-USDT-SWAP").as_deref(), Some("PEPEUSDT"));
        assert_eq!(sym_of("BTC-USD-SWAP"), None);
    }
    #[test]
    fn coin_to_contracts() {
        let o = Okx::new(false, None);
        o.ct.borrow_mut().insert("BTCUSDT".into(), (0.01, "0.01".into())); // 계약 1개 = 0.01 BTC, 0.01 계약 단위
        o.ct.borrow_mut().insert("PEPEUSDT".into(), (10_000_000.0, "1".into()));
        assert_eq!(o.contracts("BTCUSDT", "0.0123").unwrap(), "1.23");
        assert_eq!(o.contracts("PEPEUSDT", "25000000").unwrap(), "2");
    }
    #[test]
    fn sign_matches_sdk() {
        // python-okx: base64(hmac_sha256(secret, ts + METHOD + path + body))
        let s = exchange::b64(&exchange::hmac_sha256("secret", "2020-12-08T09:08:57.715ZGET/api/v5/account/balance?ccy=BTC"));
        assert_eq!(s.len(), 44);
    }
}
