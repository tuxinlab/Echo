// 智能点击穿透: 光标不在形象/待办卡/气泡/操作条区域时, 窗口对鼠标穿透.
// 150ms 轮询全局光标位置, 对照页面交互区(逻辑坐标)判定.
use std::sync::atomic::Ordering;

use tauri::{AppHandle, Manager};

use crate::pet_size::PetScale;

pub fn spawn(app: AppHandle) {
    std::thread::spawn(move || {
        let mut last_inside = true;
        // 交互区 (x, y, w, h), 逻辑像素, 窗口 300x420 基准(100% 档), 与 pet.css 对齐
        // 形象与操作条(竖排在形象左侧)合并为一个大区, 光标在两者间移动不丢焦/不闪烁
        const BASE_ZONES: [(f64, f64, f64, f64); 3] = [
            (118.0, 292.0, 176.0, 128.0), // 形象(x166-294) + 竖排操作条(x126-158)
            (74.0, 30.0, 218.0, 260.0),   // 待办卡
            (40.0, 32.0, 240.0, 120.0),   // 气泡
        ];
        loop {
            std::thread::sleep(std::time::Duration::from_millis(150));
            let Some(pet) = app.get_webview_window("pet") else { continue };
            if !pet.is_visible().unwrap_or(false) {
                continue;
            }
            let (Ok(cur), Ok(pos), Ok(size), Ok(s)) = (
                app.cursor_position(),
                pet.outer_position(),
                pet.inner_size(),
                pet.scale_factor(),
            ) else {
                continue;
            };
            // T52: 缩放倍率(1.0 = 100%)。CSS zoom 后页面坐标 = 基准坐标 × zoom,
            // 穿透分区与元素位置必须一起缩; 每轮从 state 读, 设置页切档即时生效
            let zoom = app.state::<PetScale>().0.load(Ordering::Relaxed) as f64 / 100.0;
            let zones = BASE_ZONES.map(|(x, y, w, h)| (x * zoom, y * zoom, w * zoom, h * zoom));
            let lx = (cur.x - pos.x as f64) / s;
            let ly = (cur.y - pos.y as f64) / s;
            let inside_window =
                lx >= 0.0 && ly >= 0.0 && lx <= size.width as f64 / s && ly <= size.height as f64 / s;
            let inside = inside_window
                && zones.iter().any(|&(x, y, w, h)| lx >= x && lx <= x + w && ly >= y && ly <= y + h);
            if inside != last_inside {
                let _ = pet.set_ignore_cursor_events(!inside);
                last_inside = inside;
            }
        }
    });
}
