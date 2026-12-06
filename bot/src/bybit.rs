//! 바이비트 v5 USDT 무기한 (category=linear). 서명 방식은 공식 SDK(pybit) 와 같음:
//! sign = HMAC_SHA256(timestamp + apiKey + recvWindow + (GET: 쿼리문자열 | POST: JSON 본문))
use std::cell::Cell;
use std::collections::HashMap;

use serde_json::{json, Value};

use crate::binance::now_ms;
use crate::config::tf_ms;
use crate::exchange::{self, err, num, sval, ApiErr, CloseInfo, ExPos, Exchange, R};
use crate::keystore::Creds;
use crate::market::{Kline, Market, SymInfo};

const PUBLIC: &str = "https://api.bybit.com";
const LIVE: &str = "https://api.bybit.com";
const DEMO: &str = "https://api-demo.bybit.com"; // 바이비트 데모 트레이딩

pub struct Bybit {
    base: &'static str,
    c: Creds,
    agent: ureq::Agent,
    offset: i64,
    margin_set: Cell<bool>,
}

fn interval(tf: &str) -> String {
    (tf_ms(tf) / 60_000).to_string() // 15m→15, 1h→60, 4h→240
}

impl Bybit {
    pub fn new(demo: bool, creds: Option<Creds>) -> Bybit {
        Bybit { base: if demo { DEMO } else { LIVE }, c: creds.unwrap_or_default(), agent: exchange::agent(), offset: 0, margin_set: Cell::new(false) }
    }

    fn public(&self, path: &str, q: &[(&str, String)]) -> R<Value> {
        let qs = q.iter().map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join("&");
        let (_, v) = exchange::send(&self.agent, "GET", &format!("{PUBLIC}{path}?{qs}"), &[], None)?;
        check(v)
    }

    fn private(&self, method: &str, path: &str, q: &[(&str, String)], body: Option<Value>) -> R<Value> {
        if !self.has_keys() {
            return Err(err("API 키가 없어요 (대시보드 → 설정 → API 키)"));
        }
        let ts = (now_ms() + self.offset).to_string();
        let recv = "5000";
        let mut q: Vec<(&str, String)> = q.to_vec();
        q.sort_by(|a, b| a.0.cmp(b.0));
        let qs = q.iter().map(|(k, v)| format!("{k}={v}")).collect::<Vec<_>>().join("&");
        let body_s = body.map(|b| b.to_string());
        let payload = if method == "GET" { qs.clone() } else { body_s.clone().unwrap_or_default() };
        let sign = hex::encode(exchange::hmac_sha256(&self.c.secret, &format!("{ts}{}{recv}{payload}", self.c.key)));
        let headers = vec![
            ("X-BAPI-API-KEY".to_string(), self.c.key.clone()),
            ("X-BAPI-SIGN".to_string(), sign),
            ("X-BAPI-SIGN-TYPE".to_string(), "2".to_string()),
            ("X-BAPI-TIMESTAMP".to_string(), ts),
            ("X-BAPI-RECV-WINDOW".to_string(), recv.to_string()),
        ];
        let url = if method == "GET" && !qs.is_empty() { format!("{}{path}?{qs}", self.base) } else { format!("{}{path}", self.base) };
        let (_, v) = exchange::send(&self.agent, method, &url, &headers, body_s.as_deref())?;
        check(v)
    }

    fn order_detail(&self, sym: &str, id: &str) -> R<Option<Value>> {
        for path in ["/v5/order/realtime", "/v5/order/history"] {
            let v = self.private("GET", path, &[("category", "linear".into()), ("symbol", sym.into()), ("orderId", id.into())], None)?;
            if let Some(o) = v["result"]["list"].as_array().and_then(|a| a.first()) {
                return Ok(Some(o.clone()));
            }
        }
        Ok(None)
    }
}

fn check(v: Value) -> R<Value> {
    let code = v["retCode"].as_i64().unwrap_or(-1);
    if code != 0 {
        return Err(ApiErr { code, msg: v["retMsg"].as_str().unwrap_or("응답 없음").to_string() });
    }
    Ok(v)
}

impl Exchange for Bybit {
    fn name(&self) -> &'static str {
        "bybit"
    }
    fn has_keys(&self) -> bool {
        !self.c.key.is_empty() && !self.c.secret.is_empty()
    }
    fn sync_time(&mut self) -> R<()> {
        let v = self.public("/v5/market/time", &[])?;
        let t = v["time"].as_i64().unwrap_or_else(|| num(&v["result"]["timeSecond"]) as i64 * 1000);
        self.offset = t - now_ms();
        Ok(())
    }
    fn balance_usdt(&self) -> R<f64> {
        match self.private("GET", "/v5/account/wallet-balance", &[("accountType", "UNIFIED".into())], None) {
            Ok(v) => Ok(num(&v["result"]["list"][0]["totalAvailableBalance"])),
            Err(_) => {
                // 클래식 계정
                let v = self.private("GET", "/v5/account/wallet-balance", &[("accountType", "CONTRACT".into()), ("coin", "USDT".into())], None)?;
                let coin = &v["result"]["list"][0]["coin"][0];
                Ok(num(&coin["availableToWithdraw"]).max(num(&coin["walletBalance"]) - num(&coin["totalPositionIM"]) - num(&coin["totalOrderIM"])))
            }
        }
    }
    fn positions(&self) -> R<HashMap<String, ExPos>> {
        let v = self.private("GET", "/v5/position/list", &[("category", "linear".into()), ("settleCoin", "USDT".into()), ("limit", "200".into())], None)?;
        let mut out = HashMap::new();
        for p in v["result"]["list"].as_array().into_iter().flatten() {
            let size = num(&p["size"]);
            if size > 0.0 {
                out.insert(
                    sval(&p["symbol"]),
                    ExPos { side: if p["side"] == "Buy" { 1 } else { -1 }, qty: size, mark: num(&p["markPrice"]), liq: num(&p["liqPrice"]) },
                );
            }
        }
        Ok(out)
    }
    fn prepare(&self, sym: &str, lev: u32) -> R<u32> {
        let l = lev.to_string();
        if !self.margin_set.get() {
            // 통합계좌: 계정 전체를 격리 마진으로 / 클래식: 심볼별 격리
            let uta = self.private("POST", "/v5/account/set-margin-mode", &[], Some(json!({ "setMarginMode": "ISOLATED_MARGIN" })));
            if uta.is_ok() {
                self.margin_set.set(true);
            } else {
                match self.private("POST", "/v5/position/switch-isolated", &[], Some(json!({ "category": "linear", "symbol": sym, "tradeMode": 1, "buyLeverage": l, "sellLeverage": l }))) {
                    Ok(_) => {}
                    Err(e) if e.code == 110026 => {} // 이미 격리
                    Err(e) => return Err(err(format!("격리 마진 설정 실패: {e}"))),
                }
            }
        }
        match self.private("POST", "/v5/position/set-leverage", &[], Some(json!({ "category": "linear", "symbol": sym, "buyLeverage": l, "sellLeverage": l }))) {
            Ok(_) => Ok(lev),
            Err(e) if e.code == 110043 => Ok(lev), // 이미 같은 레버리지
            Err(e) => Err(e),
        }
    }
    fn market(&self, sym: &str, side: i32, qty: &str, reduce_only: bool) -> R<(f64, f64)> {
        let v = self.private(
            "POST",
            "/v5/order/create",
            &[],
            Some(json!({ "category": "linear", "symbol": sym, "side": if side > 0 { "Buy" } else { "Sell" }, "orderType": "Market", "qty": qty, "reduceOnly": reduce_only, "positionIdx": 0 })),
        )?;
        let id = sval(&v["result"]["orderId"]);
        for _ in 0..10 {
            std::thread::sleep(std::time::Duration::from_millis(300));
            if let Some(o) = self.order_detail(sym, &id)? {
                if o["orderStatus"] == "Filled" || o["orderStatus"] == "PartiallyFilledCanceled" || o["orderStatus"] == "Cancelled" {
                    return Ok((num(&o["cumExecQty"]), num(&o["avgPrice"])));
                }
            }
        }
        Err(err(format!("{sym} 시장가 주문 {id} 체결 확인 안 됨 (거래소에서 직접 확인하세요)")))
    }
    fn limit_reduce(&self, sym: &str, side: i32, qty: &str, price: &str) -> R<String> {
        let v = self.private(
            "POST",
            "/v5/order/create",
            &[],
            Some(json!({ "category": "linear", "symbol": sym, "side": if side > 0 { "Sell" } else { "Buy" }, "orderType": "Limit",
                         "qty": qty, "price": price, "timeInForce": "GTC", "reduceOnly": true, "positionIdx": 0 })),
        )?;
        Ok(sval(&v["result"]["orderId"]))
    }
    fn cancel_all(&self, sym: &str) -> R<()> {
        self.private("POST", "/v5/order/cancel-all", &[], Some(json!({ "category": "linear", "symbol": sym }))).map(|_| ())
    }
    fn order_filled(&self, sym: &str, id: &str) -> R<bool> {
        Ok(self.order_detail(sym, id)?.map(|o| o["orderStatus"] == "Filled").unwrap_or(false))
    }
    fn open_order_ids(&self, sym: &str) -> R<Vec<String>> {
        let v = self.private("GET", "/v5/order/realtime", &[("category", "linear".into()), ("symbol", sym.into()), ("openOnly", "0".into())], None)?;
        Ok(v["result"]["list"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|o| o["orderStatus"] == "New" || o["orderStatus"] == "PartiallyFilled")
            .map(|o| sval(&o["orderId"]))
            .collect())
    }
    fn close_info(&self, sym: &str, since: i64) -> R<CloseInfo> {
        let v = self.private("GET", "/v5/position/closed-pnl", &[("category", "linear".into()), ("symbol", sym.into()), ("startTime", since.to_string()), ("limit", "100".into())], None)?;
        let list = v["result"]["list"].as_array().cloned().unwrap_or_default();
        let pnl = list.iter().map(|x| num(&x["closedPnl"])).sum();
        let exit = list.first().map(|x| num(&x["avgExitPrice"])).unwrap_or(0.0); // 최신이 앞
        let liq = self
            .private("GET", "/v5/execution/list", &[("category", "linear".into()), ("symbol", sym.into()), ("startTime", since.to_string()), ("execType", "BustTrade".into())], None)
            .map(|v| v["result"]["list"].as_array().map(|a| !a.is_empty()).unwrap_or(false))
            .unwrap_or(false);
        Ok(CloseInfo { pnl, exit, liquidated: liq })
    }
}

impl Market for Bybit {
    fn now_ms(&self) -> i64 {
        now_ms() + self.offset
    }
    fn perps(&mut self) -> Result<Vec<SymInfo>, String> {
        let mut out = vec![];
        let mut cursor = String::new();
        loop {
            let mut q = vec![("category", "linear".to_string()), ("limit", "1000".to_string())];
            if !cursor.is_empty() {
                q.push(("cursor", cursor.clone()));
            }
            let v = self.public("/v5/market/instruments-info", &q).map_err(|e| e.to_string())?;
            for s in v["result"]["list"].as_array().into_iter().flatten() {
                if s["contractType"] != "LinearPerpetual" || s["status"] != "Trading" || s["quoteCoin"] != "USDT" {
                    continue;
                }
                let lot = &s["lotSizeFilter"];
                out.push(SymInfo {
                    symbol: sval(&s["symbol"]),
                    step: sval(&lot["qtyStep"]),
                    tick: sval(&s["priceFilter"]["tickSize"]),
                    min_qty: num(&lot["minOrderQty"]),
                    min_notional: if lot["minNotionalValue"].is_null() { 5.0 } else { num(&lot["minNotionalValue"]) },
                });
            }
            cursor = sval(&v["result"]["nextPageCursor"]);
            if cursor.is_empty() {
                break;
            }
        }
        Ok(out)
    }
    fn quote_volumes(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.public("/v5/market/tickers", &[("category", "linear".into())]).map_err(|e| e.to_string())?;
        Ok(v["result"]["list"].as_array().into_iter().flatten().map(|t| (sval(&t["symbol"]), num(&t["turnover24h"]))).collect())
    }
    fn prices(&mut self) -> Result<HashMap<String, f64>, String> {
        let v = self.public("/v5/market/tickers", &[("category", "linear".into())]).map_err(|e| e.to_string())?;
        Ok(v["result"]["list"].as_array().into_iter().flatten().map(|t| (sval(&t["symbol"]), num(&t["lastPrice"]))).collect())
    }
    fn klines(&mut self, sym: &str, tf: &str, limit: usize) -> Result<Vec<Kline>, String> {
        let v = self
            .public("/v5/market/kline", &[("category", "linear".into()), ("symbol", sym.into()), ("interval", interval(tf)), ("limit", limit.min(1000).to_string())])
            .map_err(|e| e.to_string())?;
        let step = tf_ms(tf);
        let mut ks: Vec<Kline> = v["result"]["list"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|k| {
                let t = num(&k[0]) as i64;
                Kline { open_time: t, open: num(&k[1]), high: num(&k[2]), low: num(&k[3]), close: num(&k[4]), close_time: t + step - 1, volume: num(&k[5]) }
            })
            .collect();
        ks.sort_by_key(|k| k.open_time); // 최신이 앞에 오므로 뒤집기
        Ok(ks)
    }
}
