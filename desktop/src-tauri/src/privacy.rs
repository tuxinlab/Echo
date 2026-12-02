// T49 密码防偷窥: 检测到用户正在输密码 → 广播 `pet-privacy`, 桌宠 🙈 且停下一切动作.
// 思路参考 KuroCat(MIT) privacy.rs, 简化为两层:
//   1. 快速路径(每次必跑, 零 COM): 前台线程焦点 HWND 是 Edit/RichEdit 类 + ES_PASSWORD 位
//      或 EM_GETPASSWORDCHAR 有密码字符 —— 覆盖系统凭证框/RDP 等原生控件;
//   2. UIA 兜底(快速路径未命中才跑): GetFocusedElement().CurrentIsPassword —— 覆盖浏览器等
//      自绘控件。UIA 调用可能被卡死的 UI 线程拖住, 配简化熔断器(慢一次该进程罚 15/30/60 分钟),
//      宁可漏报不可把前台应用拖卡。
// 检测在壳、表现在前端; 轮询只在宠物窗可见时跑(pet 隐藏 = 没有观众, 白烧 CPU).
use std::collections::HashMap;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Manager};

#[cfg(windows)]
use windows_sys::Win32::Foundation::HWND;

/// 轮询周期: 输密码是秒级动作, 400ms 足够跟手, 也给 UIA 兜底留了预算
const POLL_MS: u64 = 400;
/// UIA 单次调用超过该耗时视为"前台进程在拖我们", 罚下
#[cfg(windows)]
const UIA_SLOW_MS: u128 = 80;
/// 退出防抖: 连续 N 个负样本才广播 false(焦点在密码框与普通框间跳变时不闪烁)
const EXIT_DEBOUNCE_TICKS: u8 = 2;

pub fn spawn(app: AppHandle) {
    #[cfg(windows)]
    std::thread::spawn(move || {
        let breaker = Breaker::default();
        let mut active = false;
        let mut neg_streak: u8 = 0;
        loop {
            std::thread::sleep(Duration::from_millis(POLL_MS));
            let Some(pet) = app.get_webview_window("pet") else { continue };
            if !pet.is_visible().unwrap_or(false) {
                continue;
            }
            let hit = probe(&breaker);
            if hit {
                neg_streak = 0;
                if !active {
                    active = true;
                    crate::emit_all(&app, "pet-privacy", true);
                }
            } else {
                neg_streak = neg_streak.saturating_add(1);
                if active && neg_streak >= EXIT_DEBOUNCE_TICKS {
                    active = false;
                    crate::emit_all(&app, "pet-privacy", false);
                }
            }
        }
    });
    #[cfg(not(windows))]
    let _ = app;
}

// ---------- 熔断器: UIA 慢 = 该进程的 UI 线程不健康, 罚时避开(15/30/60 分钟逐级加码) ----------

#[cfg(windows)]
#[derive(Default)]
struct Breaker {
    // pid -> (罚级 0.., 罚到什么时候)
    banned: Mutex<HashMap<u32, (u8, Instant)>>,
}

#[cfg(windows)]
impl Breaker {
    fn is_banned(&self, pid: u32) -> bool {
        self.banned
            .lock()
            .unwrap()
            .get(&pid)
            .is_some_and(|&(_, until)| Instant::now() < until)
    }

    fn penalize(&self, pid: u32) {
        let mut m = self.banned.lock().unwrap();
        let strikes = m.get(&pid).map_or(0, |&(s, _)| s);
        // 清掉已过期的旧账, 防止哈希表随天数无限涨(每台机器上进程数有限, 但还是收着点)
        m.retain(|_, &mut (_, until)| Instant::now() < until);
        let tier = strikes.min(2) as usize;
        let mins: [u64; 3] = [15, 30, 60];
        m.insert(pid, (strikes + 1, Instant::now() + Duration::from_secs(mins[tier] * 60)));
    }
}

// ---------- 探测: 快速路径优先, 未命中才动 UIA ----------

#[cfg(windows)]
fn probe(breaker: &Breaker) -> bool {
    if fast_path() {
        return true;
    }
    // 被熔断的前台进程直接跳过 UIA(罚时未到不碰它), 只信快速路径
    if let Some(pid) = foreground_pid() {
        if breaker.is_banned(pid) {
            return false;
        }
    }
    // UIA 兜底: 计时 + 熔断(按前台进程罚, 换个前台窗口不受影响)
    let t0 = Instant::now();
    let (hit, pid) = uia_probe();
    if t0.elapsed().as_millis() > UIA_SLOW_MS {
        if let Some(pid) = pid {
            breaker.penalize(pid);
        }
        return false; // 这一轮不可信(可能只是还没返回), 按未命中处理, 下一轮再说
    }
    hit
}

/// 前台窗口所属进程(熔断器的 key; 与 uia_probe 返回的 pid 同源 —— 焦点元素都属于前台进程)
#[cfg(windows)]
fn foreground_pid() -> Option<u32> {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetWindowThreadProcessId,
    };
    unsafe {
        let fg = GetForegroundWindow();
        if fg.is_null() {
            return None;
        }
        let mut pid: u32 = 0;
        GetWindowThreadProcessId(fg, &mut pid);
        if pid == 0 {
            None
        } else {
            Some(pid)
        }
    }
}

/// 零 COM 快速路径: 前台线程的焦点控件是 Edit/RichEdit 类, 且带密码样式/密码字符.
#[cfg(windows)]
fn fast_path() -> bool {
    unsafe {
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            GetClassNameW, GetForegroundWindow, GetGUIThreadInfo, GetWindowLongPtrW,
            GetWindowThreadProcessId, SendMessageTimeoutW, GWL_STYLE, GUITHREADINFO, SMTO_ABORTIFHUNG,
        };
        // WinUser.h 常量; windows-sys 未导出这两个就在本地定义, 免得为常量加特性
        const ES_PASSWORD: u32 = 0x0020;
        const EM_GETPASSWORDCHAR: u32 = 0x00D2;

        let fg = GetForegroundWindow();
        if fg.is_null() {
            return false;
        }
        let tid = GetWindowThreadProcessId(fg, std::ptr::null_mut());
        if tid == 0 {
            return false;
        }
        let mut gi: GUITHREADINFO = std::mem::zeroed();
        gi.cbSize = std::mem::size_of::<GUITHREADINFO>() as u32;
        if GetGUIThreadInfo(tid, &mut gi) == 0 {
            return false;
        }
        let focus: HWND = gi.hwndFocus;
        if focus.is_null() {
            return false;
        }
        // 类名先卡一道: ES_PASSWORD 位只对 Edit/RichEdit 有意义, 其余类可能挪作他用(防误判)
        let mut buf = [0u16; 32];
        let n = GetClassNameW(focus, buf.as_mut_ptr(), 32);
        if n <= 0 {
            return false;
        }
        let class = String::from_utf16_lossy(&buf[..n as usize]);
        if !matches!(
            class.as_str(),
            "Edit" | "RichEdit" | "RichEdit20A" | "RichEdit20W" | "RichEdit50W" | "RichEdit60W"
        ) {
            return false;
        }
        if GetWindowLongPtrW(focus, GWL_STYLE) as u32 & ES_PASSWORD != 0 {
            return true;
        }
        // 30ms 超时: 焦点进程卡死也不能把我们的轮询线程拖住(SMTO_ABORTIFHUNG 再兜一层)
        let mut ch: usize = 0;
        SendMessageTimeoutW(focus, EM_GETPASSWORDCHAR, 0, 0, SMTO_ABORTIFHUNG, 30, &mut ch) != 0 && ch != 0
    }
}

/// UIA 兜底: 覆盖浏览器等自绘密码框. 返回 (是否密码框, 前台进程 pid).
#[cfg(windows)]
fn uia_probe() -> (bool, Option<u32>) {
    use windows::Win32::System::Com::{
        CoCreateInstance, CoInitializeEx, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED,
    };
    use windows::Win32::UI::Accessibility::{CUIAutomation, IUIAutomation};

    static COM_INIT: std::sync::Once = std::sync::Once::new();
    COM_INIT.call_once(|| unsafe {
        // RPC_E_CHANGED_MODE = 线程已按别的模型初始化过 COM, 对 UIA 查询无碍, 不算失败
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
    });

    unsafe {
        let automation: IUIAutomation =
            match CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) {
                Ok(a) => a,
                Err(_) => return (false, None),
            };
        let el = match automation.GetFocusedElement() {
            Ok(e) => e,
            Err(_) => return (false, None),
        };
        // windows crate 的 CurrentProcessId 返回 i32, 统一转 u32(负值按 0 = 未知处理)
        let pid = u32::try_from(el.CurrentProcessId().unwrap_or(0)).unwrap_or(0);
        // 只认非零 pid 的结论; COM 调用半途失败一律按未命中(可能被熔断器下一轮接住)
        let hit = pid != 0 && el.CurrentIsPassword().map(|v| v.as_bool()).unwrap_or(false);
        (hit, if pid != 0 { Some(pid) } else { None })
    }
}
