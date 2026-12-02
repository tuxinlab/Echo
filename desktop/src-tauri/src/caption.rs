// 把原生标题栏与窗口边框染成应用画布色(Windows 11 DWM), 消掉顶部那条系统色带 ——
// 不自绘窗口按钮、不牺牲系统行为(拖拽/贴靠/缩放), 只是让"同一层皮"延伸到标题栏。
use tauri::WebviewWindow;

/// theme: "light" | "dark"; 非 Windows 或 Win10(DWM 不认这两个属性)安静返回, 不算失败。
#[tauri::command]
pub fn set_caption_color(window: WebviewWindow, theme: String) {
    #[cfg(windows)]
    {
        let Ok(hwnd) = window.hwnd() else { return };
        // COLORREF = 0x00BBGGRR; 取值与 style.css 的 --bg / --fg 对齐
        let (caption, text) = if theme == "light" {
            (0x00F2_F5F6u32, 0x001B_1F22u32) // #f6f5f2 / #221f1b
        } else {
            (0x0013_1414u32, 0x00E3_E8EAu32) // #141413 / #eae8e3
        };
        unsafe {
            use windows_sys::Win32::Graphics::Dwm::{
                DwmSetWindowAttribute, DWMWA_BORDER_COLOR, DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR,
            };
            let hwnd = hwnd.0 as isize as *mut core::ffi::c_void;
            // 常量是 DWMWINDOWATTRIBUTE(i32), 函数签名收 u32
            let _ = DwmSetWindowAttribute(hwnd, DWMWA_CAPTION_COLOR as u32, &caption as *const _ as _, 4);
            let _ = DwmSetWindowAttribute(hwnd, DWMWA_TEXT_COLOR as u32, &text as *const _ as _, 4);
            let _ = DwmSetWindowAttribute(hwnd, DWMWA_BORDER_COLOR as u32, &caption as *const _ as _, 4);
        }
    }
    #[cfg(not(windows))]
    let _ = (window, theme);
}
