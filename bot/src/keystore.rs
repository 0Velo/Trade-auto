//! API 키 보관. 우선순위: 환경변수(BINANCE_API_KEY/SECRET) → 키 파일(bbot.keys).
//! 윈도우: DPAPI 로 암호화해서 저장 (그 PC · 그 윈도우 계정에서만 풀림).
//! 그 외 OS: 평문 JSON, 파일 권한 600.
use std::sync::OnceLock;

static PATH: OnceLock<String> = OnceLock::new();

pub fn init(path: String) {
    let _ = PATH.set(path);
}

fn path() -> String {
    PATH.get().cloned().unwrap_or_else(|| "bbot.keys".into())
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

pub fn save(key: &str, secret: &str) -> Result<(), String> {
    let ok = |s: &str| !s.is_empty() && s.len() <= 256 && s.chars().all(|c| c.is_ascii_alphanumeric());
    if !ok(key) || !ok(secret) {
        return Err("API 키 / 시크릿은 영문·숫자만 (복사할 때 공백이 들어갔는지 확인)".into());
    }
    let data = serde_json::json!({ "key": key, "secret": secret }).to_string();
    let sealed = prot::seal(data.as_bytes()).ok_or("암호화 실패")?;
    let p = path();
    std::fs::write(&p, sealed).map_err(|e| format!("키 파일 저장 실패: {e}"))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o600));
    }
    Ok(())
}

pub fn delete() {
    let _ = std::fs::remove_file(path());
}

fn from_file() -> Option<(String, String)> {
    let raw = std::fs::read(path()).ok()?;
    let plain = prot::open(&raw)?;
    let v: serde_json::Value = serde_json::from_slice(&plain).ok()?;
    Some((v["key"].as_str()?.to_string(), v["secret"].as_str()?.to_string()))
}

/// (키, 시크릿, 출처)
pub fn load() -> Option<(String, String, &'static str)> {
    let (k, s) = (std::env::var("BINANCE_API_KEY").unwrap_or_default(), std::env::var("BINANCE_API_SECRET").unwrap_or_default());
    if !k.is_empty() && !s.is_empty() {
        return Some((k, s, "env"));
    }
    from_file().map(|(k, s)| (k, s, "file"))
}

/// 화면 표시용: 키 끝 4자리만
pub fn hint() -> serde_json::Value {
    match load() {
        Some((k, _, src)) => serde_json::json!({ "has": true, "source": src, "encrypted": cfg!(windows), "hint": format!("••••{}", &k[k.len().saturating_sub(4)..]) }),
        None => serde_json::json!({ "has": false }),
    }
}
