#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod analysis;

use std::{fs, path::PathBuf, time::Duration};

use keyring::Entry;
use reqwest::{header, Method, Url};
use serde::Serialize;
use serde_json::Value;
use tauri::ipc::Response;
use tauri::{Manager, State, WebviewWindowBuilder};
use tokio::sync::Mutex;

const SESSION_COOKIE: &str = "postup_session";
const API_ORIGIN: &str = match option_env!("POSTUP_API_ORIGIN") {
    Some(value) => value,
    None => "http://127.0.0.1:8000",
};

struct Connection {
    origin: Url,
    credential: Entry,
}

struct Transport {
    connection: Mutex<Connection>,
    http: reqwest::Client,
    settings_path: PathBuf,
    credential_service: String,
    local_http: reqwest::Client,
}

#[derive(Serialize)]
struct ApiResponse {
    status: u16,
    data: Option<Value>,
}

fn valid_origin(url: &Url) -> bool {
    let secure = url.scheme() == "https"
        || (url.scheme() == "http" && matches!(url.host_str(), Some("127.0.0.1" | "localhost")));
    secure
        && url.host().is_some()
        && url.username().is_empty()
        && url.password().is_none()
        && url.path() == "/"
        && url.query().is_none()
        && url.fragment().is_none()
}

fn forget(entry: &Entry) -> Result<(), &'static str> {
    match entry.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(_) => Err("storage"),
    }
}

#[tauri::command]
async fn forget_session(
    transport: State<'_, Transport>,
    analysis: State<'_, analysis::Analysis>,
) -> Result<(), &'static str> {
    analysis.clear_session();
    forget(&transport.connection.lock().await.credential)
}

#[tauri::command]
async fn api_origin(transport: State<'_, Transport>) -> Result<String, &'static str> {
    Ok(transport
        .connection
        .lock()
        .await
        .origin
        .origin()
        .ascii_serialization())
}

#[tauri::command]
fn setup_state(transport: State<'_, Transport>, complete: bool) -> Result<bool, &'static str> {
    let directory = transport.settings_path.parent().ok_or("configuration")?;
    let marker = directory.join("setup-complete");
    if complete {
        fs::create_dir_all(directory).map_err(|_| "configuration")?;
        fs::write(marker, b"1").map_err(|_| "configuration")?;
        Ok(true)
    } else {
        Ok(marker.is_file())
    }
}

#[tauri::command]
async fn configure_connection(
    transport: State<'_, Transport>,
    analysis: State<'_, analysis::Analysis>,
    address: String,
) -> Result<String, &'static str> {
    let origin = Url::parse(address.trim()).map_err(|_| "address")?;
    if matches!(
        transport.credential_service.as_str(),
        "ua.postup.desktop.rc090"
            | "ua.postup.desktop.rc091"
            | "ua.postup.desktop.rc100"
            | "ua.postup.desktop.rc101"
    ) && (origin.scheme() != "http"
        || !matches!(origin.host_str(), Some("127.0.0.1" | "localhost"))
        || origin.port()
            != Some(if transport.credential_service.ends_with("101") {
                18515
            } else if transport.credential_service.ends_with("100") {
                18514
            } else if transport.credential_service.ends_with("091") {
                18513
            } else {
                18512
            }))
    {
        return Err("address");
    }
    if !valid_origin(&origin) {
        return Err("address");
    }
    let mut health_url = origin.clone();
    health_url.set_path("/api/health/");
    // The probe never sends a password, session cookie or CSRF token to a new origin.
    let mut response = transport
        .http
        .get(health_url)
        .timeout(Duration::from_secs(if origin.scheme() == "https" {
            90
        } else {
            8
        }))
        .send()
        .await
        .map_err(|_| "network")?;
    if !response.status().is_success() {
        return Err("service");
    }
    let mut body = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(|_| "network")? {
        if body.len() + chunk.len() > 4096 {
            return Err("service");
        }
        body.extend_from_slice(&chunk);
    }
    let health: Value = serde_json::from_slice(&body).map_err(|_| "service")?;
    let version = health["version"]
        .as_str()
        .filter(|version| !version.is_empty())
        .ok_or("service")?;
    if health["service"] != "postup" || health["status"] != "ok" {
        return Err("service");
    }
    let mut connection = transport.connection.lock().await;
    let credential = Entry::new(
        &transport.credential_service,
        &origin.origin().ascii_serialization(),
    )
    .map_err(|_| "storage")?;
    let directory = transport.settings_path.parent().ok_or("configuration")?;
    fs::create_dir_all(directory).map_err(|_| "configuration")?;
    let temporary = transport.settings_path.with_extension("tmp");
    fs::write(&temporary, origin.as_str()).map_err(|_| "configuration")?;
    fs::rename(&temporary, &transport.settings_path).map_err(|_| "configuration")?;
    analysis.clear_session();
    *connection = Connection { origin, credential };
    Ok(version.to_owned())
}

#[tauri::command]
async fn api_request(
    transport: State<'_, Transport>,
    path: String,
    method: String,
    body: Option<Value>,
    csrf: Option<String>,
) -> Result<ApiResponse, &'static str> {
    let response = send(&transport, &path, &method, body, csrf).await?;
    let status = response.status().as_u16();
    let bytes = response.bytes().await.map_err(|_| "network")?;
    Ok(ApiResponse {
        status,
        data: serde_json::from_slice(&bytes).ok(),
    })
}

#[tauri::command]
async fn api_download(
    transport: State<'_, Transport>,
    path: String,
) -> Result<Response, &'static str> {
    const MAX_BYTES: usize = 10 * 1024 * 1024;
    if !path.starts_with("/api/achievements/") || !path.ends_with("/download/") {
        return Err("request");
    }
    let mut response = send(&transport, &path, "GET", None, None).await?;
    match response.status().as_u16() {
        200 => (),
        401 => return Err("session"),
        403 | 404 => return Err("missing"),
        _ => return Err("network"),
    }
    let length = response
        .content_length()
        .filter(|size| *size <= MAX_BYTES as u64)
        .ok_or("request")?;
    let mut bytes = Vec::with_capacity(length as usize);
    while let Some(chunk) = response.chunk().await.map_err(|_| "network")? {
        if bytes.len() + chunk.len() > MAX_BYTES {
            return Err("request");
        }
        bytes.extend_from_slice(&chunk);
    }
    Ok(Response::new(bytes))
}

fn release_analysis(service: &str, origin: &Url) -> bool {
    service == "ua.postup.desktop" && valid_origin(origin) && origin.scheme() == "https"
}

async fn send(
    transport: &Transport,
    path: &str,
    method: &str,
    body: Option<Value>,
    csrf: Option<String>,
) -> Result<reqwest::Response, &'static str> {
    let (path, query) = path
        .split_once('?')
        .map_or((path, None), |(path, query)| (path, Some(query)));
    if !path.starts_with("/api/")
        || !path.ends_with('/')
        || !path
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'/' | b'-'))
    {
        return Err("request");
    }
    let method = match method {
        "GET" => Method::GET,
        "POST" => Method::POST,
        "PUT" => Method::PUT,
        "PATCH" => Method::PATCH,
        "DELETE" => Method::DELETE,
        _ => return Err("request"),
    };
    let connection = transport.connection.lock().await;
    let mut url = connection.origin.clone();
    url.set_path(path);
    if let Some(query) = query {
        if method != Method::GET || query.len() > 4096 {
            return Err("request");
        }
        url.set_query(Some(query));
    }
    let insight_evidence = path.starts_with(analysis::insights::EVIDENCE);
    let http = if matches!(path, analysis::GATE | analysis::report::EVIDENCE) || insight_evidence {
        if method != Method::GET || body.is_some() || (path == analysis::GATE && query.is_some()) {
            return Err("forbidden");
        }
        if release_analysis(&transport.credential_service, &connection.origin) {
            &transport.http
        } else {
            let allowed_port = match (transport.credential_service.as_str(), path) {
                ("ua.postup.desktop.rc07", analysis::GATE) => Some(18507),
                ("ua.postup.desktop.rc08", _) if !insight_evidence => Some(18508),
                ("ua.postup.desktop.rc08insights", _) => Some(18509),
                ("ua.postup.desktop.rc08activities", _) => Some(18510),
                ("ua.postup.desktop.rc081", _) => Some(18511),
                ("ua.postup.desktop.rc090", _) => Some(18512),
                ("ua.postup.desktop.rc091", _) => Some(18513),
                ("ua.postup.desktop.rc100", _) => Some(18514),
                ("ua.postup.desktop.rc101", _) => Some(18515),
                _ => None,
            };
            if allowed_port.is_none()
                || connection.origin.scheme() != "http"
                || !matches!(
                    connection.origin.host_str(),
                    Some("127.0.0.1" | "localhost")
                )
                || connection.origin.port() != allowed_port
            {
                return Err("forbidden");
            }
            &transport.local_http
        }
    } else {
        &transport.http
    };
    let mut request = http
        .request(method, url)
        .header(
            header::ORIGIN,
            connection.origin.origin().ascii_serialization(),
        )
        .header(header::ACCEPT, "application/json");
    if connection.origin.scheme() == "https" && path == "/api/session/" {
        request = request.timeout(Duration::from_secs(90));
    }
    if path.ends_with("/download/") {
        request = request.timeout(Duration::from_secs(60));
    }
    if let Some(data) = body {
        request = request.json(&data);
    }
    if let Some(token) = csrf {
        request = request.header("X-CSRFToken", token);
    }

    let entry = &connection.credential;
    match entry.get_password() {
        Ok(key) => request = request.header(header::COOKIE, format!("{SESSION_COOKIE}={key}")),
        Err(keyring::Error::NoEntry) => (),
        Err(_) => return Err("storage"),
    }
    let response = request.send().await.map_err(|_| "network")?;
    if let Some(cookie) = response
        .cookies()
        .find(|cookie| cookie.name() == SESSION_COOKIE)
    {
        if cookie.value().is_empty() {
            forget(entry)?;
        } else {
            entry.set_password(cookie.value()).map_err(|_| "storage")?;
        }
    }
    Ok(response)
}

#[cfg(test)]
mod release_tests;

fn main() {
    let origin = Url::parse(API_ORIGIN).expect("invalid POSTUP_API_ORIGIN");
    assert!(
        valid_origin(&origin),
        "POSTUP_API_ORIGIN requires HTTPS or local HTTP"
    );
    let http = reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(8))
        .build()
        .expect("could not initialize HTTPS client");

    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            api_request,
            api_download,
            api_origin,
            configure_connection,
            setup_state,
            forget_session,
            analysis::analysis_status,
            analysis::analysis_open_source,
            analysis::analysis_download,
            analysis::analysis_cancel,
            analysis::analysis_run,
            analysis::brief::local_brief,
            analysis::report::report_analysis,
            analysis::insights::insight_guidance
        ])
        .setup(move |app| {
            let directory = std::env::var_os("WEBVIEW2_USER_DATA_FOLDER")
                .map(PathBuf::from)
                .unwrap_or(app.path().app_config_dir()?);
            let settings_path = directory.join("server.txt");
            let origin = fs::read_to_string(&settings_path)
                .ok()
                .and_then(|address| Url::parse(address.trim()).ok())
                .filter(valid_origin)
                .filter(|url| {
                    !matches!(
                        app.config().identifier.as_str(),
                        "ua.postup.desktop.rc090"
                            | "ua.postup.desktop.rc091"
                            | "ua.postup.desktop.rc100"
                            | "ua.postup.desktop.rc101"
                    ) || (url.scheme() == "http"
                        && matches!(url.host_str(), Some("127.0.0.1" | "localhost"))
                        && url.port()
                            == Some(if app.config().identifier.ends_with("101") {
                                18515
                            } else if app.config().identifier.ends_with("100") {
                                18514
                            } else if app.config().identifier.ends_with("091") {
                                18513
                            } else {
                                18512
                            }))
                })
                .unwrap_or(origin);
            let credential_service = app.config().identifier.clone();
            let credential =
                Entry::new(&credential_service, &origin.origin().ascii_serialization())?;
            app.manage(Transport {
                connection: Mutex::new(Connection { origin, credential }),
                http,
                settings_path,
                credential_service,
                local_http: analysis::client(),
            });
            app.manage(analysis::Analysis::new(directory.join("local-analysis")));
            let config = &app.config().app.windows[0];
            let dev_origin = if cfg!(debug_assertions) {
                app.config().build.dev_url.as_ref().map(|url| url.origin())
            } else {
                None
            };
            WebviewWindowBuilder::from_config(app, config)?
                .on_navigation(move |url| {
                    (url.scheme() == "http" && url.host_str() == Some("tauri.localhost"))
                        || dev_origin
                            .as_ref()
                            .is_some_and(|origin| *origin == url.origin())
                })
                .build()?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("failed to open Postup");
}
