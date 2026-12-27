use super::*;
use std::io::Write;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

fn millis() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_millis()
}

#[test]
#[ignore = "requires explicit synthetic pilot data and local models"]
fn pilot_benchmark() {
    let mode = env::var("PILOT_SET").unwrap();
    assert!(matches!(
        mode.as_str(),
        "dev" | "holdout" | "probe" | "regression" | "combined"
    ));
    let root = if env::var("PILOT_PORTABLE").as_deref() == Ok("1") {
        env::current_exe()
            .unwrap()
            .parent()
            .unwrap()
            .join(".qa/1.0.0/trial")
    } else {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .join(".qa/1.0.0/trial")
    };
    let input = if mode == "probe" || mode == "combined" {
        "dev"
    } else {
        &mode
    };
    let mut cases: Vec<Value> =
        serde_json::from_slice(&fs::read(root.join(format!("{input}.json"))).unwrap()).unwrap();
    if mode == "combined" {
        let extra: Vec<Value> =
            serde_json::from_slice(&fs::read(root.join("regression.json")).unwrap()).unwrap();
        cases.extend(extra);
    }
    for row in cases.iter().filter(|r| {
        matches!(
            r["gate"].as_str(),
            Some("unknown" | "no_forecast" | "empty")
        )
    }) {
        let source: Source = serde_json::from_value(row["source"].clone()).unwrap();
        let task: Task = serde_json::from_value(row["task"].clone()).unwrap();
        assert!(source
            .validate()
            .and_then(|_| source.allow_plan(&task))
            .is_err());
    }
    let name = env::var("PILOT_RUN").unwrap();
    assert!(name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-'));
    let directory = root.join(name);
    let mut log = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(directory.join("inference.jsonl"))
        .unwrap();
    let (exe, ver) = ollama().unwrap();
    let installed = user_models().unwrap();
    tauri::async_runtime::block_on(async {
        let tiers = match env::var("PILOT_MODEL").as_deref() {
            Ok("2B") => &MODELS[0..1],
            Ok("4B") => &MODELS[1..2],
            Ok("9B") => &MODELS[2..3],
            _ => &MODELS[1..],
        };
        for model in tiers {
            if model_manifest(&installed, model).is_err() {
                writeln!(
                    log,
                    "{}",
                    json!({"model":model.name,"error":"not installed"})
                )
                .unwrap();
                continue;
            }
            check_requirements(model, ver, available_ram()).unwrap();
            let signed = Instant::now();
            let store = directory.join("models");
            if model_manifest(&store, model).is_err() {
                reuse_model(&installed, &store, model).unwrap();
            }
            verify_model(&store, model).unwrap();
            let verify_ms = signed.elapsed().as_millis();
            let eligible: Vec<_> = cases.iter().filter(|row| row["gate"] == "run").collect();
            let sample = if mode == "probe" {
                vec![eligible[0], eligible[3], eligible[8]]
            } else {
                eligible
            };
            let mut runtime = None;
            for (i, row) in sample.into_iter().enumerate() {
                let source: Source = serde_json::from_value(row["source"].clone()).unwrap();
                let task: Task = serde_json::from_value(row["task"].clone()).unwrap();
                assert_eq!(source.digest, task.digest);
                task.path().unwrap();
                source.validate().unwrap();
                source.allow_plan(&task).unwrap();
                let start = millis();
                let timer = Instant::now();
                if runtime.is_none() {
                    runtime = Some(
                        Runtime::start(&exe, &directory, &store, model.min_ollama)
                            .await
                            .unwrap(),
                    );
                }
                let mut timing = Vec::new();
                let output = generate(
                    runtime.as_mut().unwrap(),
                    &mut timing,
                    model,
                    &task,
                    &source,
                )
                .await;
                let choices = output.as_ref().ok().map(|a| a.validate(&source).unwrap());
                let elapsed = timer.elapsed().as_millis();
                let runner = runtime.as_ref().unwrap();
                let stats = runner
                    .http
                    .get(format!("{}/api/ps", runner.origin))
                    .timeout(Duration::from_secs(4))
                    .send()
                    .await
                    .unwrap();
                let stats = read_json(stats, 65536).await.unwrap();
                let active = &stats["models"][0];
                let record = json!({"id":row["id"],"scope":source.digest,"model":model.name,"manifest":model.manifest_hash,
                    "runtime":ver,"revision":REVISION,"mode":if i==0{"cold"}else{"warm"},
                    "ctx":brief_context(model),"active_ctx":active["context_length"],"size_vram":active["size_vram"],"size":active["size"],"verify_ms_per_model":verify_ms,
                    "start":start,"end":millis(),"elapsed_ms":elapsed,
                    "passes":timing,"prompt":workshop::payload(model,&task,&source,0).unwrap()["prompt"],"answer":output.as_ref().ok(),"error":output.as_ref().err(),"choices":choices});
                writeln!(log, "{record}").unwrap();
                log.flush().unwrap();
                println!(
                    "{} {} {}ms valid={}",
                    model.name,
                    row["id"],
                    record["elapsed_ms"],
                    output.is_ok()
                );
            }
        }
    });
}
