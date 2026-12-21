use keyring::Entry;
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager,
};

const KEYCHAIN_SERVICE: &str = "com.stockadvisor.desktop";
const TRAY_ID: &str = "stockadvisor-tray";

fn keychain_account(profile: &str) -> String {
    let clean = profile.trim();
    if clean.is_empty() {
        "api-token-default".to_string()
    } else {
        format!("api-token-{}", clean)
    }
}

#[tauri::command]
fn keychain_get_token(profile: String) -> Result<Option<String>, String> {
    let entry = Entry::new(KEYCHAIN_SERVICE, &keychain_account(&profile))
        .map_err(|e| format!("keychain init error: {e}"))?;
    match entry.get_password() {
        Ok(pw) => Ok(Some(pw)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(e) => Err(format!("keychain read error: {e}")),
    }
}

#[tauri::command]
fn keychain_set_token(profile: String, token: String) -> Result<(), String> {
    let entry = Entry::new(KEYCHAIN_SERVICE, &keychain_account(&profile))
        .map_err(|e| format!("keychain init error: {e}"))?;
    let trimmed = token.trim();
    if trimmed.is_empty() {
        match entry.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(e) => Err(format!("keychain delete error: {e}")),
        }
    } else {
        entry
            .set_password(trimmed)
            .map_err(|e| format!("keychain write error: {e}"))
    }
}

#[tauri::command]
fn keychain_delete_token(profile: String) -> Result<(), String> {
    let entry = Entry::new(KEYCHAIN_SERVICE, &keychain_account(&profile))
        .map_err(|e| format!("keychain init error: {e}"))?;
    match entry.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(format!("keychain delete error: {e}")),
    }
}

#[tauri::command]
fn set_tray_summary(app: AppHandle, visible: bool, title: String) -> Result<(), String> {
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        tray.set_visible(visible)
            .map_err(|e| format!("tray visibility error: {e}"))?;
        if visible {
            tray.set_title(Some(title))
                .map_err(|e| format!("tray title error: {e}"))?;
        }
    }
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .setup(|app| {
            let show_item = MenuItem::with_id(app, "show", "打开 StockAdvisor", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &quit_item])?;

            let mut builder = TrayIconBuilder::with_id(TRAY_ID)
                .menu(&menu)
                .tooltip("StockAdvisor · 实时行情与情绪监控")
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                    "quit" => {
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        if let Some(win) = tray.app_handle().get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                builder = builder.icon(icon.clone());
            }

            let tray = builder.build(app)?;
            // Hidden by default until user enables "菜单栏情绪摘要" in Settings
            let _ = tray.set_visible(false);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            keychain_get_token,
            keychain_set_token,
            keychain_delete_token,
            set_tray_summary
        ])
        .run(tauri::generate_context!())
        .expect("error while running StockAdvisor desktop app");
}
