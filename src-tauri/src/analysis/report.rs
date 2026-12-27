use std::{
    collections::VecDeque,
    time::{SystemTime, UNIX_EPOCH},
};

use super::*;

pub const EVIDENCE: &str = "/api/teacher/report-evidence/";
const PROMPT_REVISION: u8 = 1;
const SCHEMA_REVISION: u8 = 1;
const CAPACITY: usize = 32;

#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Aspect {
    Confirmation,
    Submissions,
    Teams,
}

#[derive(Debug, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
struct Snapshot {
    digest: String,
    scope: String,
    metrics: Metrics,
}

#[derive(Debug, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
struct Metrics {
    records: u32,
    confirmed: u32,
    shares: u32,
    teams: u32,
    team_participations: u32,
}

impl Aspect {
    fn sources(self) -> [&'static str; 2] {
        match self {
            Self::Confirmation => ["records", "confirmed"],
            Self::Submissions => ["records", "shares"],
            Self::Teams => ["teams", "team_participations"],
        }
    }

    fn values(self, metrics: &Metrics) -> [u32; 2] {
        match self {
            Self::Confirmation => [metrics.records, metrics.confirmed],
            Self::Submissions => [metrics.records, metrics.shares],
            Self::Teams => [metrics.teams, metrics.team_participations],
        }
    }

    fn codes(self) -> &'static [&'static str] {
        match self {
            Self::Confirmation => &["none_confirmed", "all_confirmed", "some_confirmed"],
            Self::Submissions => &["one_per_record", "multiple_for_some"],
            Self::Teams => &["no_linked_teams", "linked_teams"],
        }
    }

    fn instruction(self) -> &'static str {
        match self {
            Self::Confirmation => "Choose none_confirmed if confirmed is zero, all_confirmed if confirmed equals records, otherwise some_confirmed.",
            Self::Submissions => "Choose one_per_record if shares equals records, otherwise multiple_for_some.",
            Self::Teams => "Choose no_linked_teams if teams is zero, otherwise linked_teams.",
        }
    }

    fn expected(self, metrics: &Metrics) -> Result<&'static str, &'static str> {
        let [first, second] = self.values(metrics);
        match self {
            Self::Confirmation if second > first => Err("invalid"),
            Self::Confirmation if second == 0 => Ok("none_confirmed"),
            Self::Confirmation if first == second => Ok("all_confirmed"),
            Self::Confirmation => Ok("some_confirmed"),
            Self::Submissions if second < first => Err("invalid"),
            Self::Submissions if first == second => Ok("one_per_record"),
            Self::Submissions => Ok("multiple_for_some"),
            Self::Teams if first > second || (first == 0 && second != 0) => Err("invalid"),
            Self::Teams if first == 0 => Ok("no_linked_teams"),
            Self::Teams => Ok("linked_teams"),
        }
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Claim {
    observation: String,
    evidence_ids: [String; 2],
    values: [u32; 2],
}

impl Claim {
    fn verify(&self, aspect: Aspect, metrics: &Metrics) -> Result<(), &'static str> {
        if self.evidence_ids.each_ref().map(String::as_str) != aspect.sources()
            || self.values != aspect.values(metrics)
            || self.observation != aspect.expected(metrics)?
        {
            return Err("invalid");
        }
        Ok(())
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct Key {
    scope: String,
    digest: String,
    aspect: Aspect,
    model: &'static str,
    runtime: Version,
    prompt: u8,
    schema: u8,
}

impl Key {
    fn new(snapshot: &Snapshot, aspect: Aspect, model: &Model, runtime: Version) -> Self {
        Self {
            scope: snapshot.scope.clone(),
            digest: snapshot.digest.clone(),
            aspect,
            model: model.manifest_hash,
            runtime,
            prompt: PROMPT_REVISION,
            schema: SCHEMA_REVISION,
        }
    }
}

#[derive(Clone)]
struct Entry {
    claim: Claim,
    generated_at: u64,
}

#[derive(Default)]
pub(super) struct Cache(VecDeque<(Key, Entry)>);

impl Cache {
    fn get(&self, key: &Key) -> Option<Entry> {
        self.0
            .iter()
            .find(|(stored, _)| stored == key)
            .map(|(_, value)| value.clone())
    }

    fn put(&mut self, key: Key, value: Entry) {
        if self.0.len() == CAPACITY {
            self.0.pop_front();
        }
        self.0.push_back((key, value));
    }
}

#[derive(Serialize)]
pub struct AnalysisResult {
    claim: Claim,
    digest: String,
    cached: bool,
    generated_at: u64,
    checked_at: u64,
}

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

fn is_hash(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|byte| byte.is_ascii_hexdigit())
}

async fn snapshot(
    transport: &Transport,
    query: &str,
    expected_digest: &str,
) -> Result<Snapshot, &'static str> {
    let path = format!("{EVIDENCE}?{query}");
    let response = send(transport, &path, "GET", None, None).await?;
    match response.status().as_u16() {
        200 => (),
        401 | 403 => return Err("forbidden"),
        404 => return Err("report_changed"),
        _ => return Err("network"),
    }
    let data: Snapshot =
        serde_json::from_value(read_json(response, 4096).await?).map_err(|_| "invalid")?;
    if !is_hash(&data.scope) || data.digest != expected_digest {
        return Err("report_changed");
    }
    Ok(data)
}

fn payload(aspect: Aspect, metrics: &Metrics, model: &Model) -> Value {
    let sources = aspect.sources();
    let values = aspect.values(metrics);
    let prompt = format!(
        "These are synthetic report metric totals. {} = {}, {} = {}. {} Return JSON with observation as the selected code, evidence_ids as the two metric names in the given order, and values as the two integers in that same order.",
        sources[0], values[0], sources[1], values[1], aspect.instruction()
    );
    json!({
        "model": model.name, "prompt": prompt, "think": false, "stream": false, "keep_alive": 0,
        "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 120},
        "format": {
            "type": "object", "additionalProperties": false,
            "properties": {
                "observation": {"type": "string", "enum": aspect.codes()},
                "evidence_ids": {"type": "array", "items": {"type": "string", "enum": sources}, "minItems": 2, "maxItems": 2},
                "values": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}
            },
            "required": ["observation", "evidence_ids", "values"]
        }
    })
}

fn decode(body: Value, model: &Model) -> Result<Claim, &'static str> {
    if body["model"] != model.name || body["done"] != true || body["done_reason"] != "stop" {
        return Err("invalid");
    }
    serde_json::from_str(body["response"].as_str().ok_or("invalid")?).map_err(|_| "invalid")
}

#[tauri::command]
pub async fn report_analysis(
    transport: State<'_, Transport>,
    analysis: State<'_, Analysis>,
    query: String,
    digest: String,
    aspect: Aspect,
    model_index: usize,
) -> Result<AnalysisResult, &'static str> {
    if !is_hash(&digest) {
        return Err("request");
    }
    let _operation = analysis.operation.try_lock().map_err(|_| "busy")?;
    let before = snapshot(&transport, &query, &digest).await?;
    if before.metrics.records == 0 {
        return Err("empty");
    }
    aspect.expected(&before.metrics)?;
    let model = MODELS.get(model_index).ok_or("model_missing")?;
    let store = analysis.models();
    let installed_store = store.clone();
    let (exe, version) = tauri::async_runtime::spawn_blocking(move || {
        let (exe, version) = ollama()?;
        check_requirements(model, version, available_ram())?;
        match availability(&installed_store, user_models().as_deref(), model) {
            "ready" | "installed" => Ok((exe, version)),
            "invalid" => Err("integrity"),
            _ => Err("model_missing"),
        }
    })
    .await
    .map_err(|_| "runtime")??;
    let key = Key::new(&before, aspect, model, version);
    let previous = analysis.report_cache.lock().map_err(|_| "busy")?.get(&key);
    let cached = previous.is_some();
    let entry = if let Some(entry) = previous {
        entry
    } else {
        let _storage = analysis.storage_lock()?;
        let work_store = store.clone();
        tauri::async_runtime::spawn_blocking(move || prepare_model(&work_store, model))
            .await
            .map_err(|_| "runtime")??;
        let runtime = Runtime::start(&exe, &analysis.root, &store, model.min_ollama).await?;
        if runtime.version != Some(version) {
            return Err("runtime");
        }
        let response = runtime
            .request(
                "/api/generate",
                payload(aspect, &before.metrics, model),
                Duration::from_secs(model.inference_seconds),
            )
            .send()
            .await
            .map_err(http_error)?;
        if response.status().as_u16() == 404 {
            return Err("model_missing");
        }
        if !response.status().is_success() {
            return Err("inference");
        }
        let claim = decode(read_json(response, 24_576).await?, model)?;
        Entry {
            claim,
            generated_at: now(),
        }
    };
    let after = snapshot(&transport, &query, &digest).await?;
    if after != before {
        return Err("report_changed");
    }
    entry.claim.verify(aspect, &after.metrics)?;
    if !cached {
        analysis
            .report_cache
            .lock()
            .map_err(|_| "busy")?
            .put(key, entry.clone());
    }
    Ok(AnalysisResult {
        claim: entry.claim,
        digest,
        cached,
        generated_at: entry.generated_at,
        checked_at: now(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Snapshot {
        Snapshot {
            digest: "1".repeat(64),
            scope: "2".repeat(64),
            metrics: Metrics {
                records: 15,
                confirmed: 13,
                shares: 19,
                teams: 1,
                team_participations: 2,
            },
        }
    }

    fn claim() -> Claim {
        Claim {
            observation: "some_confirmed".to_owned(),
            evidence_ids: ["records".into(), "confirmed".into()],
            values: [15, 13],
        }
    }

    #[test]
    fn verifies_evidence_numbers_and_meaning() {
        let sample = sample();
        let aspect = Aspect::Confirmation;
        let mut result = claim();
        assert_eq!(result.verify(aspect, &sample.metrics), Ok(()));
        result.evidence_ids[1] = "shares".into();
        assert_eq!(result.verify(aspect, &sample.metrics), Err("invalid"));
        result.evidence_ids[1] = "records".into();
        assert_eq!(result.verify(aspect, &sample.metrics), Err("invalid"));
        result.evidence_ids = claim().evidence_ids;
        result.values = [15, 14];
        assert_eq!(result.verify(aspect, &sample.metrics), Err("invalid"));
        result.values = claim().values;
        result.observation = "all_confirmed".into();
        assert_eq!(result.verify(aspect, &sample.metrics), Err("invalid"));
        assert_eq!(
            Aspect::Submissions.expected(&sample.metrics),
            Ok("multiple_for_some")
        );
        assert_eq!(Aspect::Teams.expected(&sample.metrics), Ok("linked_teams"));
    }

    #[test]
    fn prompt_contains_only_selected_counts() {
        let sample = sample();
        let input = payload(Aspect::Confirmation, &sample.metrics, &MODELS[1]);
        let prompt = input["prompt"].as_str().unwrap();
        assert!(prompt.contains("records = 15, confirmed = 13"));
        assert!(!prompt.contains("shares") && !prompt.contains("team_participations"));
        assert!(
            !input.to_string().contains(&sample.scope)
                && !input.to_string().contains(&sample.digest)
        );
    }

    #[test]
    fn cache_uses_all_revisions_and_evicts_old_entries() {
        let mut cache = Cache::default();
        let key = Key::new(&sample(), Aspect::Confirmation, &MODELS[1], (0, 40, 21));
        let entry = Entry {
            claim: claim(),
            generated_at: 1,
        };
        cache.put(key.clone(), entry.clone());
        assert_eq!(cache.get(&key).unwrap().generated_at, 1);
        let variations = [
            Key {
                scope: "other".into(),
                ..key.clone()
            },
            Key {
                digest: "changed".into(),
                ..key.clone()
            },
            Key {
                aspect: Aspect::Teams,
                ..key.clone()
            },
            Key {
                model: MODELS[0].manifest_hash,
                ..key.clone()
            },
            Key {
                runtime: (0, 40, 22),
                ..key.clone()
            },
            Key {
                prompt: key.prompt + 1,
                ..key.clone()
            },
            Key {
                schema: key.schema + 1,
                ..key.clone()
            },
        ];
        assert!(variations
            .iter()
            .all(|variant| cache.get(variant).is_none()));
        for index in 0..CAPACITY {
            cache.put(
                Key {
                    digest: index.to_string(),
                    ..key.clone()
                },
                entry.clone(),
            );
        }
        assert!(cache.get(&key).is_none());
    }
}
