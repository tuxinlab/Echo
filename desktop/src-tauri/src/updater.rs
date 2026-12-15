// T50 自动更新: GitHub Releases 清单 + 下载流式 SHA-256 校验 + NSIS 静默安装.
// 参考 KuroCat(MIT) 的自写路线而非 tauri-plugin-updater: 免 minisign 签名体系,
// 完整性靠 GitHub 给 release 资产自动计算的 sha256 digest, 下载时逐块喂哈希、
// 结尾不符即删文件 —— 下载中途损坏/被劫持都装不进来。
//
// 启用方式: 把 UPDATE_REPO 填成发布 NSIS 安装包的 GitHub 仓库("OWNER/REPO");
// 留空 = 更新器禁用(托盘「检查更新」会明确提示, 启动自动检查直接跳过)。
use std::io::{Read, Write};
use std::path::PathBuf;

use sha2::Digest;
use tauri::AppHandle;

use crate::sidecar;

pub const UPDATE_REPO: &str = "tuxinlab/Echo";

const UA: &str = "echo-desktop-updater"; // GitHub API 缺 User-Agent 直接 403
const DOWNLOAD_TIMEOUT_SECS: u64 = 300;

#[derive(serde::Deserialize)]
struct Manifest {
    tag_name: String,
    assets: Vec<Asset>,
}

#[derive(serde::Deserialize)]
struct Asset {
    name: String,
    browser_download_url: String,
    #[serde(default)]
    size: u64,
    /// GitHub 自动算的 "sha256:<hex>"; 缺了就拒绝安装(完整性没有别的来源)
    #[serde(default)]
    digest: String,
}

fn current_version(app: &AppHandle) -> String {
    app.package_info().version.to_string()
}

/// 三段语义版本比较("v0.2.1" vs "0.1.0"); 解析失败按"不比当前新"处理 —— 宁可不升, 不误装
fn parse_v(v: &str) -> Option<[u64; 3]> {
    let v = v.trim().strip_prefix('v').unwrap_or(v.trim());
    let mut it = v.split('.');
    let mut out = [0u64; 3];
    for slot in out.iter_mut() {
        *slot = it.next()?.parse().ok()?;
    }
    if it.next().is_some() {
        return None; // 四段以上(pre-release 后缀等)不认, 交给人工出包
    }
    Some(out)
}

fn is_newer(tag: &str, cur: &str) -> bool {
    match (parse_v(tag), parse_v(cur)) {
        (Some(a), Some(b)) => a > b,
        _ => false,
    }
}

/// 随 Release 托管的清单地址(github.com 下载通道, 不计 API 配额)。
/// 匿名 api.github.com 只有 60 次/小时, 共享出口 IP(国内 NAT)极易打满 → 403,
/// 所以优先读它; 老版本 Release 没有该资产(404)时回退 API。
fn latest_json_url() -> String {
    format!("https://github.com/{UPDATE_REPO}/releases/latest/download/latest.json")
}

fn fetch_json(url: &str) -> Result<Manifest, String> {
    let res = ureq::get(url)
        .set("User-Agent", UA)
        .set("Accept", "application/vnd.github+json, application/json")
        .timeout(std::time::Duration::from_secs(20))
        .call()
        .map_err(describe_err)?;
    res.into_json().map_err(|e| format!("清单解析失败: {e}"))
}

/// 把 GitHub 返回的 message 带出来(限流时是「API rate limit exceeded …」),
/// 否则用户只能看到一个裸状态码, 无从判断是限流还是仓库配置错
fn describe_err(e: ureq::Error) -> String {
    match e {
        ureq::Error::Status(code, resp) => {
            let msg = resp
                .into_string()
                .ok()
                .and_then(|body| serde_json::from_str::<serde_json::Value>(&body).ok())
                .and_then(|v| v.get("message").and_then(|m| m.as_str()).map(str::to_string))
                .unwrap_or_default();
            if msg.is_empty() {
                format!("GitHub 返回 HTTP {code}")
            } else {
                format!("GitHub 返回 HTTP {code}: {msg}")
            }
        }
        other => other.to_string(),
    }
}

fn fetch_manifest() -> Result<Manifest, String> {
    if UPDATE_REPO.is_empty() {
        return Err("未配置更新源(更新器需要 GitHub Releases; 填 updater.rs 里的 UPDATE_REPO)".into());
    }
    match fetch_json(&latest_json_url()) {
        Ok(m) => Ok(m),
        // 404/网络错误一律回退 API: 老 Release 没带 latest.json
        Err(_) => fetch_json(&format!("https://api.github.com/repos/{UPDATE_REPO}/releases/latest")),
    }
}

/// 只认 NSIS 安装包: Echo_<版本>_x64-setup.exe; 注意 "arm64" 里也含 "x64" 字样,
/// 必须按 `_x64-setup.exe` 整段后缀匹配, 否则将来出 arm64 包时更新器会装错架构
fn pick_installer(m: &Manifest) -> Option<&Asset> {
    m.assets.iter().find(|a| a.name.to_ascii_lowercase().ends_with("_x64-setup.exe"))
}

fn sha256_of(digest: &str) -> Option<String> {
    digest.strip_prefix("sha256:").map(|s| s.to_ascii_lowercase())
}

fn hex_lower(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// 流式下载 + 逐块 SHA-256; 校验不符删 .part 拒绝落地
fn download_and_verify(asset: &Asset) -> Result<PathBuf, String> {
    let want = sha256_of(&asset.digest).ok_or("清单缺 sha256 digest, 拒绝安装")?;
    if asset.size > 0 && asset.size < 1_000_000 {
        return Err("安装包体积异常(过小), 疑似不完整".into());
    }
    let tmp = std::env::temp_dir();
    let part = tmp.join("echo-update.part");
    let res = ureq::get(&asset.browser_download_url)
        .set("User-Agent", UA)
        .timeout(std::time::Duration::from_secs(DOWNLOAD_TIMEOUT_SECS))
        .call()
        .map_err(|e| e.to_string())?;
    let mut reader = res.into_reader();
    let mut hasher = sha2::Sha256::new();
    let mut f = std::fs::File::create(&part).map_err(|e| e.to_string())?;
    let mut buf = [0u8; 64 * 1024];
    loop {
        let n = reader.read(&mut buf).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        f.write_all(&buf[..n]).map_err(|e| e.to_string())?;
    }
    let got = hex_lower(&hasher.finalize());
    if got != want {
        let _ = std::fs::remove_file(&part);
        return Err("SHA-256 校验不符(下载损坏或被篡改), 已丢弃".into());
    }
    let exe = tmp.join("echo-update-setup.exe");
    std::fs::rename(&part, &exe).map_err(|e| e.to_string())?;
    Ok(exe)
}

// ---------- 两个入口: 托盘手动检查(对话框逐步确认) / 启动自动检查(只发通知不打断) ----------

/// 在途守卫(T62): 检查在后台线程跑, invoke/托盘点击都是即发即忘 ——
/// 没有这道闸, 连点两次「检查更新」会叠起两串原生对话框, 两个线程还并发写同一个
/// echo-update.part, SHA-256 校验互相打架。启动自动检查共用同一道闸。
static IN_FLIGHT: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

struct InFlightGuard;

impl InFlightGuard {
    fn acquire() -> bool {
        use std::sync::atomic::Ordering;
        IN_FLIGHT
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_ok()
    }
}

impl Drop for InFlightGuard {
    fn drop(&mut self) {
        IN_FLIGHT.store(false, std::sync::atomic::Ordering::SeqCst);
    }
}

pub fn check_from_tray(app: AppHandle) {
    if !InFlightGuard::acquire() {
        return; // 已有一轮检查在跑: 直接早退, 不叠对话框不抢下载文件
    }
    std::thread::spawn(move || {
        let _guard = InFlightGuard;   // 线程的任何退路都要把在途标志清掉
        let m = match fetch_manifest() {
            Ok(m) => m,
            Err(e) => {
                msg_box(&format!("检查更新失败: {e}"));
                return;
            }
        };
        if !is_newer(&m.tag_name, &current_version(&app)) {
            msg_box(&format!("已是最新版本 v{}", current_version(&app)));
            return;
        }
        let Some(asset) = pick_installer(&m) else {
            msg_box(&format!("发布 {} 里没找到 Windows 安装包(*_x64-setup.exe)", m.tag_name));
            return;
        };
        let mb = (asset.size + 512 * 1024) / 1024 / 1024;
        if !ask_box(&format!(
            "发现新版本 {}(当前 v{})\n下载安装包(约 {mb} MB)?",
            m.tag_name,
            current_version(&app)
        )) {
            return;
        }
        let exe = match download_and_verify(asset) {
            Ok(p) => p,
            Err(e) => {
                msg_box(&format!("下载失败: {e}"));
                return;
            }
        };
        if ask_box("安装包已下载并通过 SHA-256 校验。\n现在关闭 Echo 并安装吗?") {
            install_and_exit(&app, &exe);
        }
    });
}

pub fn schedule_startup_check(app: AppHandle) {
    // 启动 8 秒后再查: 避开启动高峰, 也别和 sidecar 探活抢 I/O; 结果只走系统通知
    std::thread::spawn(move || {
        std::thread::sleep(std::time::Duration::from_secs(8));
        if !InFlightGuard::acquire() {
            return; // 用户已经手动在查: 这轮自动检查让路, 免得通知和对话框一起冒出来
        }
        let _guard = InFlightGuard; // 以下任何退路(未配仓库/抓取失败/无新版)都要把在途标志清掉
        if UPDATE_REPO.is_empty() {
            return;
        }
        let Ok(m) = fetch_manifest() else { return };
        if !is_newer(&m.tag_name, &current_version(&app)) {
            return;
        }
        if pick_installer(&m).is_none() {
            return;
        }
        use tauri_plugin_notification::NotificationExt;
        let _ = app
            .notification()
            .builder()
            .title("Echo 有新版本")
            .body(format!(
                "{} 已发布(当前 v{}), 托盘菜单 →「检查更新」安装",
                m.tag_name,
                current_version(&app)
            ))
            .show();
    });
}

/// 静默安装: NSIS /S; 分离 Job 对象(NSIS 默认随父进程 Job 一起被杀), 然后壳退出
fn install_and_exit(app: &AppHandle, exe: &std::path::Path) {
    // 先收掉内置后端整棵进程树: 安装器要覆盖 echo-backend.exe, 子进程还在就跑不过
    sidecar::shutdown_app(app);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        use std::process::Command;
        const CREATE_BREAKAWAY_FROM_JOB: u32 = 0x0100_0000;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let spawn = Command::new(exe)
            .arg("/S")
            .creation_flags(CREATE_BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW)
            .spawn();
        if spawn.is_err() {
            msg_box("无法启动安装程序");
            return;
        }
        app.exit(0);
    }
    #[cfg(not(windows))]
    {
        let _ = (app, exe);
        msg_box("此平台的自动安装尚未支持");
    }
}

// ---------- 原生对话框(不引 dialog 插件, MessageBoxW 三十行就够) ----------

#[cfg(windows)]
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

fn msg_box(text: &str) {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::UI::WindowsAndMessaging::{MessageBoxW, MB_ICONINFORMATION, MB_OK};
        let t = wide(text);
        let c = wide("Echo · 更新");
        MessageBoxW(std::ptr::null_mut(), t.as_ptr(), c.as_ptr(), MB_OK | MB_ICONINFORMATION);
    }
    #[cfg(not(windows))]
    let _ = text;
}

fn ask_box(text: &str) -> bool {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            MessageBoxW, MB_ICONQUESTION, MB_YESNO, IDYES,
        };
        let t = wide(text);
        let c = wide("Echo · 更新");
        MessageBoxW(std::ptr::null_mut(), t.as_ptr(), c.as_ptr(), MB_YESNO | MB_ICONQUESTION) == IDYES
    }
    #[cfg(not(windows))]
    {
        let _ = text;
        false
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 版本比较_三段语义() {
        assert!(is_newer("v0.2.0", "0.1.0"));
        assert!(is_newer("0.10.0", "0.9.9")); // 逐段数值比, 不是字典序
        assert!(is_newer("0.1.1", "0.1.0"));
        assert!(!is_newer("0.1.0", "0.1.0"));
        assert!(!is_newer("v0.0.9", "0.1.0"));
    }

    #[test]
    fn 版本比较_解析失败宁可不升() {
        assert!(!is_newer("0.2.0-beta.1", "0.1.0")); // pre-release 后缀不认
        assert!(!is_newer("", "0.1.0"));
        assert!(!is_newer("abc", "0.1.0"));
        assert!(!is_newer("1.2", "1.2.0")); // 两段不认(出包规范是三段)
        assert!(!is_newer("1.2.3.4", "1.2.3"));
    }

    #[test]
    fn 选包_只认NSIS安装包() {
        let m = Manifest {
            tag_name: "v0.2.0".into(),
            assets: vec![
                Asset {
                    name: "Echo_0.2.0_x64-setup.exe".into(),
                    browser_download_url: "http://x/1".into(),
                    size: 30_000_000,
                    digest: "sha256:aa".into(),
                },
                Asset {
                    name: "latest.json".into(),
                    browser_download_url: "http://x/2".into(),
                    size: 100,
                    digest: String::new(),
                },
            ],
        };
        let a = pick_installer(&m).expect("应选中 setup.exe");
        assert!(a.name.ends_with("-setup.exe"));
        let mut m2 = m;
        m2.assets[0].name = "Echo_0.2.0_arm64-setup.exe".into();
        m2.assets.push(Asset {
            name: "echo_0.2.0_x64_setup.exe".into(), // 下划线不是 Tauri NSIS 命名, 不认
            browser_download_url: "http://x/3".into(),
            size: 1,
            digest: String::new(),
        });
        assert!(pick_installer(&m2).is_none(), "arm64 包不应被 x64 匹配, 命名不对的也不认");
    }

    #[test]
    fn latest_json_优先于API且可解析() {
        assert_eq!(
            latest_json_url(),
            "https://github.com/tuxinlab/Echo/releases/latest/download/latest.json"
        );
        // CI 生成的清单与 API 的子集同构, 必须能直接反序列化成 Manifest
        let body = r#"{"tag_name":"v1.2.3","assets":[{"name":"Echo_1.2.3_x64-setup.exe","browser_download_url":"https://github.com/tuxinlab/Echo/releases/download/v1.2.3/Echo_1.2.3_x64-setup.exe","size":1000000,"digest":"sha256:aa"}]}"#;
        let m: Manifest = serde_json::from_str(body).expect("latest.json 应可直接解析");
        assert!(pick_installer(&m).is_some());
    }

    #[test]
    fn digest_必须带sha256前缀() {
        assert_eq!(sha256_of("sha256:AB12").as_deref(), Some("ab12"));
        assert!(sha256_of("").is_none());
        assert!(sha256_of("md5:xx").is_none());
    }
}
