// T49 全屏勿扰: 2s 轮询 Windows Shell 通知状态, 边沿触发广播 `pet-fullscreen`.
// QUNS_RUNNING_D3D_FULL_SCREEN = D3D 独占全屏(游戏), QUNS_BUSY = 应用声明忙(F11 视频/放映模式).
// 壳只上报平台事实; 静音决策在页面层(push.js 横幅 / pet.js 气泡), 提醒照常落投递箱(ADR-009 P0 必达).
use tauri::AppHandle;

#[cfg(windows)]
pub fn spawn(app: AppHandle) {
    std::thread::spawn(move || {
        let mut last = false;
        loop {
            std::thread::sleep(std::time::Duration::from_millis(2000));
            let busy = poll_busy();
            if busy != last {
                crate::emit_all(&app, "pet-fullscreen", busy);
                last = busy;
            }
        }
    });
}

#[cfg(not(windows))]
pub fn spawn(_app: AppHandle) {}

#[cfg(windows)]
fn poll_busy() -> bool {
    unsafe {
        use windows_sys::Win32::UI::Shell::{
            SHQueryUserNotificationState, QUERY_USER_NOTIFICATION_STATE, QUNS_BUSY,
            QUNS_RUNNING_D3D_FULL_SCREEN,
        };
        let mut state: QUERY_USER_NOTIFICATION_STATE = 0;
        if SHQueryUserNotificationState(&mut state) == 0 {
            state == QUNS_BUSY || state == QUNS_RUNNING_D3D_FULL_SCREEN
        } else {
            false
        }
    }
}
