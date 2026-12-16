// T50 自动更新: GitHub Releases 清单 + 下载流式 SHA-256 校验 + NSIS 静默安装.
// 参考 KuroCat(MIT) 的自写路线而非 tauri-plugin-updater: 免 minisign 签名体系,
// 完整性靠 GitHub 给 release 资产自动计算的 sha256 digest, 下载时逐块喂哈希、
// 结尾不符即删文件 —— 下载中途损坏/被劫持都装不进来。
//
// 启用方式: 把 UPDATE_REPO 填成发布 NSIS 安装包的 GitHub 仓库("OWNER/REPO");
// 留空 = 更新器禁用(托盘「检查更新」会明确提示, 启动自动检查直接跳过)。
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use sha2::Digest;
use tauri::{AppHandle, Emitter, Manager};

use crate::sidecar;

pub const UPDATE_REPO: &str = "tuxinlab/Echo";

/// 国内镜像(自建服务器): sync-echo.js 每小时把最新 Release 的安装包与 latest.json 同步到
/// https://tuxinlab.cn/echo-update/ —— 更新器优先走这里(国内直连 GitHub Releases CDN
/// 常超时/重置), 镜像未同步到新版时再问 GitHub。
/// 镜像安装包地址前缀(用于判断当前清单是否已来自镜像; 见 update_download 的回退逻辑)
const MIRROR_BASE: &str = "https://tuxinlab.cn/echo-update/";
/// 国内镜像(自建服务器): sync-echo.js 每小时把最新 Release 的安装包与 latest.json 同步到
/// https://tuxinlab.cn/echo-update/ —— GitHub 连不上时作为更新器回退来源。
pub const MIRROR_URL: &str = "https://tuxinlab.cn/echo-update/latest.json";

// ---------- 系统代理: 浏览器能下、壳直连超时(os error 10060)的根因 ----------
// 国内用户普遍走 Clash/V2Ray(系统代理或 TUN); ureq 默认直连, 不认 Windows 代理。
// 环境变量与注册表两路都读; 仍是直连才用直连。

/// 把 "host:port" / "http://host:port" 统一成 ureq::Proxy::new 能吃的形式。
fn proxy_url(v: &str) -> Option<String> {
    let v = v.trim();
    if v.is_empty() {
        return None;
    }
    Some(if v.contains("://") { v.to_string() } else { format!("http://{v}") })
}

/// 注册表 ProxyServer 值可能是 "host:port" 或 "http=a:1;https=b:2" —— 优先 https。
fn parse_proxy_server(s: &str) -> Option<String> {
    let https = s.split(';').find_map(|p| p.strip_prefix("https="));
    let http = s.split(';').find_map(|p| p.strip_prefix("http="));
    proxy_url(https.or(http).unwrap_or(s))
}

/// Windows 系统代理(Internet Settings); ProxyEnable 才生效。
#[cfg(windows)]
fn windows_proxy() -> Option<String> {
    use windows_sys::Win32::System::Registry::{
        RegGetValueW, HKEY_CURRENT_USER, RRF_RT_REG_DWORD, RRF_RT_REG_SZ,
    };
    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }
    unsafe {
        let sub = wide("Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings");
        let name = wide("ProxyEnable");
        let mut enabled: u32 = 0;
        let mut ty: u32 = 0;
        let mut sz: u32 = 4;
        let rc = RegGetValueW(
            HKEY_CURRENT_USER,
            sub.as_ptr(),
            name.as_ptr(),
            RRF_RT_REG_DWORD,
            &mut ty,
            &mut enabled as *mut u32 as *mut std::ffi::c_void,
            &mut sz,
        );
        if rc != 0 || enabled == 0 {
            return None;
        }
        let name2 = wide("ProxyServer");
        let mut buf = [0u16; 512];
        let mut ty2: u32 = 0;
        let mut sz2: u32 = (buf.len() * 2) as u32;
        let rc2 = RegGetValueW(
            HKEY_CURRENT_USER,
            sub.as_ptr(),
            name2.as_ptr(),
            RRF_RT_REG_SZ,
            &mut ty2,
            buf.as_mut_ptr() as *mut std::ffi::c_void,
            &mut sz2,
        );
        if rc2 != 0 {
            return None;
        }
        let used = (sz2 as usize / 2).saturating_sub(1);
        parse_proxy_server(&String::from_utf16_lossy(&buf[..used]))
    }
}

fn env_proxy_present() -> bool {
    ["HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"]
        .iter()
        .any(|k| std::env::var(k).map(|v| !v.trim().is_empty()).unwrap_or(false))
}

/// 带代理的 agent。
/// - 环境变量(HTTPS_PROXY/ALL_PROXY/no_proxy 等)交给 ureq 的 proxy-from-env 原生处理:
///   no_proxy 按主机后缀匹配、大小写两种写法都认, 比手写更全;
/// - 仅当环境变量没配、而 Windows 系统代理开着(Clash 等 GUI 工具常只写注册表)才显式设置
///   —— 显式 proxy() 会关闭环境变量读取, 所以两条路必须互斥;
/// - 超时用「连接 + 单次读写」而不是总时长: 58 MB 包在慢网上下载几分钟是正常的,
///   设总时限会把慢网用户误伤成失败; 卡死由进度停滞 + 用户取消 + 重试兜底。
fn build_agent(connect_secs: u64, io_secs: u64) -> ureq::Agent {
    let mut b = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(connect_secs))
        .timeout_read(Duration::from_secs(io_secs))
        .timeout_write(Duration::from_secs(io_secs));
    if !env_proxy_present() {
        #[cfg(windows)]
        if let Some(p) = windows_proxy() {
            if let Ok(proxy) = ureq::Proxy::new(p) {
                b = b.proxy(proxy);
            }
        }
    }
    b.build()
}

// ---------- 更新状态机: 命令 + 事件(前端渲染进度/立即安装/稍后) ----------
// 旧版走原生 MessageBox: 无属主窗口会藏在主窗后面、没有进度、失败只剩一句错误。

#[derive(Clone, serde::Serialize, Default)]
pub struct UpdateStatus {
    /// idle | checking | available | up_to_date | downloading | ready | installing | error
    pub phase: String,
    pub current: String,
    pub version: Option<String>,
    pub size: Option<u64>,
    pub received: u64,
    pub error: Option<String>,
    #[serde(skip)]
    path: Option<String>,
}

pub struct UpdateManager(pub std::sync::Mutex<UpdateStatus>);

impl Default for UpdateManager {
    fn default() -> Self {
        Self(std::sync::Mutex::new(UpdateStatus::default()))
    }
}

static CANCEL: AtomicBool = AtomicBool::new(false);

fn snapshot(app: &AppHandle) -> UpdateStatus {
    let m = app.state::<UpdateManager>();
    let st = m.0.lock().unwrap().clone();
    st
}

fn status(app: &AppHandle, phase: &str) -> UpdateStatus {
    UpdateStatus { phase: phase.into(), current: current_version(app), ..Default::default() }
}

fn push_status(app: &AppHandle, st: &UpdateStatus) {
    if let Some(m) = app.try_state::<UpdateManager>() {
        *m.0.lock().unwrap() = st.clone();
    }
    let _ = app.emit("update-status", st.clone());
}

const UA: &str = "echo-desktop-updater"; // GitHub API 缺 User-Agent 直接 403

#[derive(Clone, serde::Deserialize)]
struct Manifest {
    tag_name: String,
    assets: Vec<Asset>,
}

#[derive(Clone, serde::Deserialize)]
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

fn api_latest_url() -> String {
    format!("https://api.github.com/repos/{UPDATE_REPO}/releases/latest")
}

/// 清单来源决策(纯函数, 便于单测):
/// 1) GitHub latest.json —— 能连上 GitHub 的用户直接用 GitHub 下载, 不经过自建服务器;
/// 2) GitHub API 兜底(老 Release 无 latest.json 或 latest.json 不可达);
/// 3) 自建国内镜像(https://tuxinlab.cn/echo-update/) —— GitHub 完全连不上时才走。
fn pick_manifest(
    github: Result<Manifest, String>,
    api: Result<Manifest, String>,
    mirror: Result<Manifest, String>,
) -> Result<Manifest, String> {
    match github {
        Ok(m) => Ok(m),
        Err(_) => match api {
            Ok(m) => Ok(m),
            Err(_) => mirror,
        },
    }
}

/// GitHub 下载 CDN 不可用(国内常见: 清单能拉、objects.githubusercontent.com 超时)时的
/// 镜像回退: 必须同 tag 且 sha256 与 GitHub 清单完全一致, 否则不用(防镜像被篡改/滞后)。
fn pick_mirror_fallback(mirror: &Manifest, tag: &str, github_digest: &str) -> Option<Asset> {
    if mirror.tag_name != tag {
        return None;
    }
    let a = pick_installer(mirror)?;
    if sha256_of(&a.digest) != sha256_of(github_digest) {
        return None;
    }
    Some(a.clone())
}

fn mirror_asset_for(tag: &str, github_digest: &str) -> Option<Asset> {
    let m = fetch_json(MIRROR_URL).ok()?;
    pick_mirror_fallback(&m, tag, github_digest)
}

fn fetch_json(url: &str) -> Result<Manifest, String> {
    let res = build_agent(20, 30)
        .get(url)
        .set("User-Agent", UA)
        .set("Accept", "application/vnd.github+json, application/json")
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
    pick_manifest(
        fetch_json(&latest_json_url()),
        fetch_json(&api_latest_url()),
        fetch_json(MIRROR_URL),
    )
}

/// 清单获取重试: 国内到 GitHub 的连接是间歇性的(10060 超时/连接重置), 单次失败不代表没网。
fn fetch_manifest_retry(attempts: u32) -> Result<Manifest, String> {
    let mut last = String::new();
    for i in 1..=attempts {
        match fetch_manifest() {
            Ok(m) => return Ok(m),
            Err(e) => {
                last = e;
                if i < attempts {
                    std::thread::sleep(Duration::from_secs(1 + i as u64));
                }
            }
        }
    }
    Err(last)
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

// ---------- 下载: 进度事件 + 3 次重试 + 可取消 + SHA-256 校验 ----------

fn report_progress(app: &AppHandle, received: u64, total: u64) {
    let Some(m) = app.try_state::<UpdateManager>() else { return };
    let mut st = m.0.lock().unwrap();
    if st.phase != "downloading" {
        return;
    }
    st.received = received;
    if total > 0 {
        st.size = Some(total);
    }
    let snap = st.clone();
    drop(st);
    let _ = app.emit("update-status", snap);
}

fn download_attempt(
    app: &AppHandle,
    agent: &ureq::Agent,
    url: &str,
    part: &std::path::Path,
    want: &str,
) -> Result<(), String> {
    // 不加请求级总时限: agent 的读超时(60s/块)已能识别卡死, 慢网下载不该被总时长腰斩
    let res = agent
        .get(url)
        .set("User-Agent", UA)
        .call()
        .map_err(describe_err)?;
    let total = res
        .header("Content-Length")
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(0);
    let mut reader = res.into_reader();
    let mut hasher = sha2::Sha256::new();
    let mut f = std::fs::File::create(part).map_err(|e| e.to_string())?;
    let mut buf = [0u8; 64 * 1024];
    let mut received = 0u64;
    let mut last_emit = std::time::Instant::now();
    loop {
        if CANCEL.load(Ordering::SeqCst) {
            return Err("已取消".into());
        }
        let n = reader.read(&mut buf).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        f.write_all(&buf[..n]).map_err(|e| e.to_string())?;
        received += n as u64;
        if last_emit.elapsed() >= Duration::from_millis(200) {
            report_progress(app, received, total);
            last_emit = std::time::Instant::now();
        }
    }
    let got = hex_lower(&hasher.finalize());
    if got != want {
        return Err("SHA-256 校验不符(下载损坏或被篡改), 已丢弃".into());
    }
    report_progress(app, received, if total > 0 { total } else { received });
    Ok(())
}

/// 下载 + 校验 + 3 次重试; 返回临时目录里的安装包路径。
fn download_with_progress(app: &AppHandle, asset: &Asset) -> Result<PathBuf, String> {
    let want = sha256_of(&asset.digest)
        .ok_or("清单缺 sha256 digest, 拒绝安装")?
        .to_string();
    if asset.size > 0 && asset.size < 1_000_000 {
        return Err("安装包体积异常(过小), 疑似不完整".into());
    }
    let tmp = std::env::temp_dir();
    let part = tmp.join("echo-update.part");
    let exe = tmp.join("echo-update-setup.exe");
    let agent = build_agent(20, 60);
    let mut last = String::new();
    for attempt in 1..=3u32 {
        if CANCEL.load(Ordering::SeqCst) {
            let _ = std::fs::remove_file(&part);
            return Err("已取消".into());
        }
        match download_attempt(app, &agent, &asset.browser_download_url, &part, &want) {
            Ok(()) => {
                let _ = std::fs::remove_file(&exe);
                std::fs::rename(&part, &exe).map_err(|e| e.to_string())?;
                return Ok(exe);
            }
            Err(e) => {
                let _ = std::fs::remove_file(&part);
                if e == "已取消" {
                    return Err(e);
                }
                last = e;
                if attempt < 3 {
                    std::thread::sleep(Duration::from_secs(1 + u64::from(attempt) * 2));
                }
            }
        }
    }
    Err(format!("下载失败(已重试 3 次): {last}"))
}

// ---------- 命令: 前端(设置页「本机」卡片)按事件渲染各阶段 ----------

#[tauri::command]
pub fn update_status(app: AppHandle) -> UpdateStatus {
    let mut st = snapshot(&app);
    st.current = current_version(&app);
    st
}

#[tauri::command]
pub fn update_check(app: AppHandle) -> Result<(), String> {
    let st = snapshot(&app);
    if matches!(st.phase.as_str(), "checking" | "downloading") {
        return Err("更新进行中, 请稍候".into());
    }
    if UPDATE_REPO.is_empty() {
        return Err("未配置更新源".into());
    }
    push_status(&app, &status(&app, "checking"));
    std::thread::spawn(move || match fetch_manifest_retry(3) {
        Ok(man) => {
            let cur = current_version(&app);
            if !is_newer(&man.tag_name, &cur) {
                push_status(&app, &status(&app, "up_to_date"));
                return;
            }
            match pick_installer(&man) {
                Some(a) => {
                    let tag = man.tag_name.clone();
                    let size = a.size;
                    let mut s = status(&app, "available");
                    s.version = Some(tag);
                    s.size = Some(size);
                    push_status(&app, &s);
                }
                None => {
                    let mut s = status(&app, "error");
                    s.error = Some(format!("发布 {} 里没找到 Windows 安装包", man.tag_name));
                    push_status(&app, &s);
                }
            }
        }
        Err(e) => {
            let mut s = status(&app, "error");
            s.error = Some(e);
            push_status(&app, &s);
        }
    });
    Ok(())
}

fn push_ready(app: &AppHandle, tag: &str, size: u64, path: PathBuf) {
    let mut s = status(app, "ready");
    s.version = Some(tag.to_string());
    s.size = Some(size);
    s.received = size;
    s.path = Some(path.to_string_lossy().to_string());
    push_status(app, &s);
}

#[tauri::command]
pub fn update_download(app: AppHandle) -> Result<(), String> {
    let st = snapshot(&app);
    if st.phase != "available" {
        return Err("当前没有可下载的更新".into());
    }
    CANCEL.store(false, Ordering::SeqCst);
    let mut s = status(&app, "downloading");
    s.version = st.version.clone();
    s.size = st.size;
    push_status(&app, &s);
    std::thread::spawn(move || {
        let man = match fetch_manifest_retry(3) {
            Ok(m) => m,
            Err(e) => {
                let mut s = status(&app, "error");
                s.error = Some(e);
                push_status(&app, &s);
                return;
            }
        };
        let Some(asset) = pick_installer(&man) else {
            let mut s = status(&app, "error");
            s.error = Some("发布里没有 Windows 安装包".into());
            push_status(&app, &s);
            return;
        };
        // 先取走需要的值: 下载期间 asset 仍借 man, 结束后才能移动 tag_name
        let tag = man.tag_name.clone();
        let size = asset.size;
        let from_mirror = asset.browser_download_url.starts_with(MIRROR_BASE);
        let github_digest = asset.digest.clone();
        let result = match download_with_progress(&app, asset) {
            Ok(path) => Ok(path),
            Err(e) if e == "已取消" => Err(e),
            Err(primary_err) => {
                // GitHub 下载 CDN 不通(国内常见: 清单能拉但 CDN 超时) → 回退自建镜像的同版本包;
                // 必须同 tag 且 sha256 与 GitHub 清单一致(见 pick_mirror_fallback), 否则不用
                let fallback = if from_mirror { None } else { mirror_asset_for(&tag, &github_digest) };
                match fallback {
                    Some(m_asset) => download_with_progress(&app, &m_asset).map_err(|e2| {
                        if e2 == "已取消" {
                            e2
                        } else {
                            format!("{primary_err}; 镜像回退也失败: {e2}")
                        }
                    }),
                    None => Err(primary_err),
                }
            }
        };
        match result {
            Ok(path) => push_ready(&app, &tag, size, path),
            Err(e) if e == "已取消" => push_status(&app, &status(&app, "available")),
            Err(e) => {
                let mut s = status(&app, "error");
                s.error = Some(e);
                push_status(&app, &s);
            }
        }
    });
    Ok(())
}

#[tauri::command]
pub fn update_cancel(app: AppHandle) {
    CANCEL.store(true, Ordering::SeqCst);
    if snapshot(&app).phase == "downloading" {
        push_status(&app, &status(&app, "available"));
    }
}

#[tauri::command]
pub fn update_install(app: AppHandle) -> Result<(), String> {
    let st = snapshot(&app);
    if st.phase != "ready" {
        return Err("安装包尚未就绪".into());
    }
    let Some(path) = st.path else {
        return Err("安装包路径缺失, 请重新下载".into());
    };
    push_status(&app, &status(&app, "installing"));
    match install_and_exit(&app, &PathBuf::from(path)) {
        Ok(()) => Ok(()),
        Err(e) => {
            let mut s = status(&app, "error");
            s.error = Some(e.clone());
            push_status(&app, &s);
            Err(e)
        }
    }
}

/// 托盘「检查更新」: 唤出主窗并经事件让前端切到更新卡片, 再发起检查
pub fn open_from_tray(app: AppHandle) {
    let _ = app.emit("update-open", ());
    let _ = update_check(app);
}

/// 启动 8 秒后自动检查: 只更新状态并补系统通知, 不打断
pub fn schedule_startup_check(app: AppHandle) {
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_secs(8));
        let st = snapshot(&app);
        if matches!(st.phase.as_str(), "checking" | "downloading") || UPDATE_REPO.is_empty() {
            return;
        }
        push_status(&app, &status(&app, "checking"));
        let man = match fetch_manifest_retry(3) {
            Ok(m) => m,
            Err(_) => {
                push_status(&app, &status(&app, "idle"));
                return;
            }
        };
        let cur = current_version(&app);
        if !is_newer(&man.tag_name, &cur) {
            push_status(&app, &status(&app, "up_to_date"));
            return;
        }
        let Some(a) = pick_installer(&man) else {
            push_status(&app, &status(&app, "idle"));
            return;
        };
        let mut s = status(&app, "available");
        s.version = Some(man.tag_name.clone());
        s.size = Some(a.size);
        push_status(&app, &s);
        use tauri_plugin_notification::NotificationExt;
        let _ = app
            .notification()
            .builder()
            .title("Echo 有新版本")
            .body(format!(
                "{} 已发布(当前 v{cur}), 打开 Echo 设置 →「本机」→ 下载并安装",
                man.tag_name
            ))
            .show();
    });
}

/// 静默安装: NSIS /S; 分离 Job 对象(NSIS 默认随父进程 Job 一起被杀), 然后壳退出,
/// 安装器走完后**自动重新打开新版本**(/S 静默模式不会触发 NSIS 完成页的"运行"勾选,
/// 没人拉起的话用户看到的就是"更新完应用消失了")。
fn install_and_exit(app: &AppHandle, exe: &std::path::Path) -> Result<(), String> {
    // 先收掉内置后端整棵进程树: 安装器要覆盖 echo-backend.exe, 子进程还在就跑不过
    sidecar::shutdown_app(app);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        use std::process::Command;
        const CREATE_BREAKAWAY_FROM_JOB: u32 = 0x0100_0000;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        // 升级沿用原安装目录 → 重启的就是当前 exe 路径; cmd 顺序执行(& 会等安装器退出)
        let current = std::env::current_exe()
            .map(|p| p.to_string_lossy().to_string())
            .unwrap_or_default();
        let line = if current.is_empty() {
            format!("\"{}\" /S", exe.display())
        } else {
            format!("\"{}\" /S & start \"\" \"{}\"", exe.display(), current)
        };
        Command::new("cmd")
            .raw_arg("/C")
            .raw_arg(format!("\"{line}\""))
            .creation_flags(CREATE_BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW)
            .spawn()
            .map_err(|e| format!("无法启动安装程序: {e}"))?;
        app.exit(0);
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = (app, exe);
        Err("此平台的自动安装尚未支持".into())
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
    fn 系统代理值解析_覆盖常见写法() {
        // sytem proxy / 环境变量里 host:port 与带协议两种写法都要认
        assert_eq!(proxy_url("127.0.0.1:7890").as_deref(), Some("http://127.0.0.1:7890"));
        assert_eq!(proxy_url("http://127.0.0.1:7890").as_deref(), Some("http://127.0.0.1:7890"));
        assert_eq!(proxy_url("socks5://127.0.0.1:7891").as_deref(), Some("socks5://127.0.0.1:7891"));
        assert_eq!(proxy_url("  "), None);
        // 注册表 ProxyServer 的 "http=a;https=b" 形式: https 优先
        assert_eq!(
            parse_proxy_server("http=127.0.0.1:7890;https=127.0.0.1:7891").as_deref(),
            Some("http://127.0.0.1:7891")
        );
        assert_eq!(parse_proxy_server("127.0.0.1:7890").as_deref(), Some("http://127.0.0.1:7890"));
    }

    fn sample_manifest(tag: &str) -> Manifest {
        Manifest {
            tag_name: tag.into(),
            assets: vec![Asset {
                name: "Echo_x_x64-setup.exe".into(),
                browser_download_url: format!("https://x/{tag}"),
                size: 58_000_000,
                digest: "sha256:aa".into(),
            }],
        }
    }

    #[test]
    fn 清单来源_github优先其次镜像() {
        assert!(
            MIRROR_URL.starts_with("https://tuxinlab.cn/echo-update/"),
            "镜像清单地址变了: 改服务器 sync-echo.js 的 BASE_URL 时要同步"
        );
        assert!(sample_manifest("v1.2.6").assets[0]
            .browser_download_url
            .starts_with(MIRROR_BASE)
            == false);
        // 1) GitHub 可达 → 用 GitHub 清单(哪怕镜像也有 → 不经过自建服务器)
        let m = pick_manifest(
            Ok(sample_manifest("v1.2.6")),
            Ok(sample_manifest("v1.2.5")),
            Ok(sample_manifest("v1.2.4")),
        );
        assert_eq!(m.unwrap().tag_name, "v1.2.6");
        // 2) GitHub latest.json 不可达 → GitHub API
        let m = pick_manifest(Err("g".into()), Ok(sample_manifest("v1.2.6")), Ok(sample_manifest("v1.2.4")));
        assert_eq!(m.unwrap().tag_name, "v1.2.6");
        // 3) GitHub 两个源都不可达 → 自建镜像兜底
        let m = pick_manifest(Err("g".into()), Err("a".into()), Ok(sample_manifest("v1.2.6")));
        assert_eq!(m.unwrap().tag_name, "v1.2.6");
        // 4) 全部失败 → 返回错误
        assert!(pick_manifest(Err("g".into()), Err("a".into()), Err("m".into())).is_err());
    }

    #[test]
    fn 镜像下载回退_必须同版本同摘要() {
        let mut gh = sample_manifest("v1.2.6");
        gh.assets[0].digest = "sha256:deadbeef".into();
        let mut mirror = sample_manifest("v1.2.6");
        mirror.assets[0].digest = "sha256:deadbeef".into();
        mirror.assets[0].browser_download_url = format!("{MIRROR_BASE}Echo_1.2.6_x64-setup.exe");
        // 同 tag + sha256 一致 → 可用(且 URL 指向镜像)
        let a = pick_mirror_fallback(&mirror, "v1.2.6", "sha256:deadbeef").expect("应允许同摘要回退");
        assert!(a.browser_download_url.starts_with(MIRROR_BASE));
        // 镜像滞后(旧 tag) → 不用
        let stale = sample_manifest("v1.2.5");
        assert!(pick_mirror_fallback(&stale, "v1.2.6", "sha256:deadbeef").is_none());
        // 同 tag 但摘要不一致 → 不用(防镜像被篡改)
        let mut tampered = mirror.clone();
        tampered.assets[0].digest = "sha256:evil".into();
        assert!(pick_mirror_fallback(&tampered, "v1.2.6", "sha256:deadbeef").is_none());
    }

    #[test]
    fn digest_必须带sha256前缀() {
        assert_eq!(sha256_of("sha256:AB12").as_deref(), Some("ab12"));
        assert!(sha256_of("").is_none());
        assert!(sha256_of("md5:xx").is_none());
    }
}
