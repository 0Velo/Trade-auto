//! API 키 보관. 우선순위: 환경변수(BINANCE_API_KEY/SECRET) → 키 파일(vanta.keys).
//! 윈도우: DPAPI 로 암호화해서 저장 (그 PC · 그 윈도우 계정에서만 풀림).
//! 그 외 OS: 평문 JSON, 파일 권한 600.
use std::sync::OnceLock;

static PATH: OnceLock<String> = OnceLock::new();

pub fn init(path: String) {
    let _ = PATH.set(path);
}

fn path() -> String {
    PATH.get().cloned().unwrap_or_else(|| "vanta.keys".into())
}

#[cfg(windows)]
mod prot {
    use windows_sys::Win32::Foundation::LocalFree;
    use windows_sys::Win32::Security::Cryptography::{CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB};

    fn take(out: CRYPT_INTEGER_BLOB) -> Vec<u8> {
        let v = unsafe { std::slice::from_raw_parts(out.pbData, out.cbData as usize).to_vec() };
        unsafe { LocalFree(out.pbData as _) };
        v
    }
    pub fn seal(data: &[u8]) -> Option<Vec<u8>> {
        let inp = CRYPT_INTEGER_BLOB { cbData: data.len() as u32, pbData: data.as_ptr() as *mut u8 };
        let mut out = CRYPT_INTEGER_BLOB { cbData: 0, pbData: std::ptr::null_mut() };
        let ok = unsafe { CryptProtectData(&inp, std::ptr::null(), std::ptr::null(), std::ptr::null(), std::ptr::null(), CRYPTPROTECT_UI_FORBIDDEN, &mut out) };
        if ok == 0 {
            return None;
        }
        Some(take(out))
    }
    pub fn open(data: &[u8]) -> Option<Vec<u8>> {
        let inp = CRYPT_INTEGER_BLOB { cbData: data.len() as u32, pbData: data.as_ptr() as *mut u8 };
        let mut out = CRYPT_INTEGER_BLOB { cbData: 0, pbData: std::ptr::null_mut() };
        let ok = unsafe { CryptUnprotectData(&inp, std::ptr::null_mut(), std::ptr::null(), std::ptr::null(), std::ptr::null(), CRYPTPROTECT_UI_FORBIDDEN, &mut out) };
        if ok == 0 {
            return None;
        }
        Some(take(out))
    }
}

#[cfg(not(windows))]
mod prot {
    pub fn seal(data: &[u8]) -> Option<Vec<u8>> {
        Some(data.to_vec())
    }
    pub fn open(data: &[u8]) -> Option<Vec<u8>> {
        Some(data.to_vec())
    }
}

#[derive(Clone, Debug, Default)]
pub struct Creds {
    pub key: String,
    pub secret: String,
    pub passphrase: String,
}

fn read_all() -> serde_json::Map<String, serde_json::Value> {
    let Ok(raw) = std::fs::read(path()) else { return Default::default() };
    let Some(plain) = prot::open(&raw) else { return Default::default() };
    let v: serde_json::Value = serde_json::from_slice(&plain).unwrap_or_default();
    // 예전 형식 {key, secret} → 바이낸스 키로 취급
    if v.get("key").is_some() {
        let mut m = serde_json::Map::new();
        m.insert("binance".into(), v);
        return m;
    }
    v.as_object().cloned().unwrap_or_default()
}

fn write_all(m: &serde_json::Map<String, serde_json::Value>) -> Result<(), String> {
    let p = path();
    if m.is_empty() {
        let _ = std::fs::remove_file(&p);
        return Ok(());
    }
    let data = serde_json::Value::Object(m.clone()).to_string();
    let sealed = prot::seal(data.as_bytes()).ok_or("암호화 실패")?;
    std::fs::write(&p, sealed).map_err(|e| format!("키 파일 저장 실패: {e}"))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o600));
    }
    Ok(())
}

pub fn save(ex: &str, key: &str, secret: &str, passphrase: &str) -> Result<(), String> {
    let ok = |s: &str| !s.is_empty() && s.len() <= 300 && s.chars().all(|c| c.is_ascii_graphic());
    if ex == "discord" {
        if !crate::notify::valid_discord(key) {
            return Err("디스코드 웹훅 주소는 https://discord.com/api/webhooks/ 로 시작해야 해요".into());
        }
    } else if !ok(key) || !ok(secret) {
        return Err("API 키 / 시크릿 확인 (복사할 때 공백이 들어갔는지)".into());
    }
    if (ex == "okx" || ex == "bitget") && !ok(passphrase) {
        return Err("이 거래소는 API 만들 때 정한 패스프레이즈(Passphrase)도 필요해요".into());
    }
    let mut m = read_all();
    m.insert(ex.into(), serde_json::json!({ "key": key, "secret": secret, "passphrase": passphrase }));
    write_all(&m)
}

pub fn delete(ex: &str) {
    let mut m = read_all();
    m.remove(ex);
    let _ = write_all(&m);
}

fn env_prefix(ex: &str) -> String {
    ex.to_uppercase()
}

/// (키, 출처)
pub fn load(ex: &str) -> Option<(Creds, &'static str)> {
    let p = env_prefix(ex);
    let get = |k: &str| std::env::var(format!("{p}_{k}")).unwrap_or_default();
    let c = Creds { key: get("API_KEY"), secret: get("API_SECRET"), passphrase: get("API_PASSPHRASE") };
    if !c.key.is_empty() && !c.secret.is_empty() {
        return Some((c, "env"));
    }
    let m = read_all();
    let v = m.get(ex)?;
    let c = Creds {
        key: v["key"].as_str()?.to_string(),
        secret: v["secret"].as_str()?.to_string(),
        passphrase: v["passphrase"].as_str().unwrap_or("").to_string(),
    };
    Some((c, "file"))
}

/// 화면 표시용: 키 끝 4자리만
pub fn hint(ex: &str) -> serde_json::Value {
    match load(ex) {
        Some((c, src)) => serde_json::json!({ "has": true, "source": src, "encrypted": cfg!(windows), "env_prefix": env_prefix(ex),
                                              "hint": format!("••••{}", &c.key[c.key.len().saturating_sub(4)..]) }),
        None => serde_json::json!({ "has": false, "env_prefix": env_prefix(ex) }),
    }
}
