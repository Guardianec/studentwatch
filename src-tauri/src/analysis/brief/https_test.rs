use super::*;
use crate::{Connection, SESSION_COOKIE};
use keyring::Entry;
use reqwest::Url;
use serde_json::json;
use std::env;

// No installed certificate, persistent login or production connection.
struct Cleanup(String);
impl Drop for Cleanup {
    fn drop(&mut self) {
        let _ = Entry::new("postup.synthetic.release.test", &self.0)
            .unwrap()
            .delete_credential();
    }
}

#[test]
#[ignore = "synthetic HTTPS fixture from scripts/qa/https-100.py"]
fn secure_release_flow() {
    let port: u16 = env::var("POSTUP_TEST_PORT").unwrap().parse().unwrap();
    let origin = Url::parse(&format!("https://127.0.0.1:{port}/")).unwrap();
    let root = std::path::PathBuf::from(env::var_os("POSTUP_TEST_ROOT").unwrap());
    let cert =
        reqwest::Certificate::from_pem(&std::fs::read(root.join("ca.pem")).unwrap()).unwrap();
    let http = reqwest::Client::builder()
        .no_proxy()
        .add_root_certificate(cert)
        .redirect(reqwest::redirect::Policy::none())
        .timeout(std::time::Duration::from_secs(15))
        .build()
        .unwrap();
    let cleanup = Cleanup(origin.as_str().to_string());
    let credential = Entry::new("postup.synthetic.release.test", &cleanup.0).unwrap();
    let transport = Transport {
        connection: tokio::sync::Mutex::new(Connection { origin, credential }),
        http,
        settings_path: root.join("settings"),
        credential_service: "ua.postup.desktop".into(),
        local_http: super::super::client(),
    };
    tauri::async_runtime::block_on(async {
        let get = |path| send(&transport, path, "GET", None, None);
        let health = get("/api/health/")
            .await
            .unwrap()
            .json::<Value>()
            .await
            .unwrap();
        assert_eq!(health["local_analysis"], true);
        assert!(health.get("local_analysis_demo").is_none());
        assert_eq!(get(GATE).await.unwrap().status().as_u16(), 401);
        let session = get("/api/session/").await.unwrap();
        assert!(session
            .cookies()
            .any(|c| c.name() == SESSION_COOKIE && c.secure() && c.http_only()));
        let csrf = session.json::<Value>().await.unwrap()["csrf"]
            .as_str()
            .unwrap()
            .to_string();
        let login = send(
            &transport,
            "/api/login/",
            "POST",
            Some(json!({"username":"demo-teacher",
            "password":env::var("POSTUP_TEST_PASSWORD").unwrap(),"client":"teacher"})),
            Some(csrf),
        )
        .await
        .unwrap();
        assert_eq!(login.status().as_u16(), 200);
        let token = login.json::<Value>().await.unwrap()["csrf"]
            .as_str()
            .unwrap()
            .to_string();
        authorize(&transport).await.unwrap();
        assert!(matches!(
            send(&transport, GATE, "POST", None, None).await,
            Err("forbidden")
        ));
        let report = get("/api/teacher/reports/?year=2026")
            .await
            .unwrap()
            .json::<Value>()
            .await
            .unwrap();
        assert_eq!(report["facts"]["records"][0], 15);
        let task = || Task {
            scope: "report".into(),
            query: "year=2026".into(),
            goal: "confirmation".into(),
            capacity: Some(2),
            digest: report["digest"].as_str().unwrap().to_string(),
        };
        let path = task().path().unwrap();
        assert!(matches!(
            read_source(&transport, &path, &"0".repeat(64)).await,
            Err("report_changed")
        ));
        let analysis = Analysis::new(root.join("analysis"));
        let run = || {
            let (tx, rx) = tokio::sync::oneshot::channel();
            let query = path.clone();
            let value = &analysis;
            let api = &transport;
            let job = task();
            async move {
                let _keep = tx;
                run_brief(api, value, job, 1, query, rx).await
            }
        };
        let answer = run().await.unwrap();
        assert!(answer.advice.lab.is_some() && !answer.cached);
        assert!(run().await.unwrap().cached);
        let logout = send(
            &transport,
            "/api/logout/",
            "POST",
            Some(json!({})),
            Some(token),
        )
        .await
        .unwrap();
        assert!(logout.status().is_success());
        assert_eq!(run().await.err(), Some("forbidden"));
        analysis.clear_session();
        println!("HTTPS, session, scoped evidence, 4B, cache and logout PASS");
    });
}
