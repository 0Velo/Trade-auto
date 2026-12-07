//! 윈도우 시스템 기능: 절전 방지, 부팅 시 자동 실행, 내 PC 의 같은 와이파이 주소.

/// 봇이 켜져 있는 동안 PC 가 절전(잠자기)으로 들어가지 않게. 화면은 꺼져도 됨.
pub fn prevent_sleep(on: bool) {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::System::Power::{SetThreadExecutionState, ES_CONTINUOUS, ES_SYSTEM_REQUIRED};
        if on {
            SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED);
        } else {
            SetThreadExecutionState(ES_CONTINUOUS);
        }
    }
    #[cfg(not(windows))]
    let _ = on;
}

const RUN_KEY: &str = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run";
const RUN_NAME: &str = "VANTA";

/// 윈도우 로그인할 때 자동 실행 (현재 사용자 시작프로그램 레지스트리)
pub fn set_autostart(on: bool, cfg_abs: &str) -> Result<(), String> {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        let exe = std::env::current_exe().map_err(|e| e.to_string())?;
        let out = if on {
            let cmd = format!("\"{}\" run \"{}\" --no-browser", exe.display(), cfg_abs);
            std::process::Command::new("reg").args(["add", RUN_KEY, "/v", RUN_NAME, "/t", "REG_SZ", "/d", &cmd, "/f"]).creation_flags(0x0800_0000).output()
        } else {
            std::process::Command::new("reg").args(["delete", RUN_KEY, "/v", RUN_NAME, "/f"]).creation_flags(0x0800_0000).output()
        };
        match out {
            Ok(o) if o.status.success() || !on => Ok(()),
            Ok(o) => Err(String::from_utf8_lossy(&o.stderr).to_string()),
            Err(e) => Err(e.to_string()),
        }
    }
    #[cfg(not(windows))]
    {
        let _ = (on, cfg_abs, RUN_KEY, RUN_NAME);
        Ok(())
    }
}

/// 같은 와이파이에서 접속할 주소 (예: 192.168.0.12)
pub fn lan_ip() -> Option<String> {
    let s = std::net::UdpSocket::bind("0.0.0.0:0").ok()?;
    s.connect("8.8.8.8:80").ok()?; // 실제로 보내지는 않음, 경로만 확인
    Some(s.local_addr().ok()?.ip().to_string())
}

/// 암호학적으로 안전한 무작위 문자열 (로그인 토큰 · 비밀번호 소금)
pub fn random_hex(n: usize) -> String {
    let mut b = vec![0u8; n];
    getrandom::getrandom(&mut b).expect("random");
    hex::encode(b)
}

/// 비밀번호 저장용: sha256(소금 + 비밀번호) 를 1만 번 반복
pub fn hash_password(salt: &str, pw: &str) -> String {
    use sha2::{Digest, Sha256};
    let mut h = Sha256::digest(format!("{salt}{pw}").as_bytes()).to_vec();
    for _ in 0..10_000 {
        h = Sha256::digest(&h).to_vec();
    }
    hex::encode(h)
}
