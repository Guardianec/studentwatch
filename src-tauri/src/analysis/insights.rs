use std::collections::{BTreeMap, VecDeque};

use super::*;

pub const EVIDENCE: &str = "/api/teacher/insight-evidence/";
const REVISION: u8 = 1;
const SIGNALS: [&str; 4] = ["evidence", "explore", "options", "plan"];
const CAPACITY: usize = 24;
pub(super) const SLOTS: [&str; 12] = ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L"];
pub(super) const TOPICS: [&str; 8] = [
    "code",
    "design",
    "nature",
    "research",
    "media",
    "engineering",
    "arts",
    "community",
];
const FORMATS: [&str; 8] = [
    "fieldwork",
    "project",
    "workshop",
    "open_session",
    "sprint",
    "club",
    "exhibition",
    "other",
];

#[derive(Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Snapshot {
    scope: String,
    digest: String,
    signals: BTreeMap<String, u8>,
    #[serde(default)]
    choices: Vec<Choice>,
}

#[derive(Eq, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Choice {
    #[serde(skip_serializing)]
    pub(super) id: u64,
    pub(super) topics: Vec<String>,
    pub(super) declared: Vec<String>,
    pub(super) recorded: Vec<String>,
    pub(super) explore: Vec<String>,
    pub(super) format: String,
    pub(super) beginner: bool,
    pub(super) days: u8,
}

impl Choice {
    pub(super) fn valid(&self) -> bool {
        self.id > 0
            && self.days <= 60
            && FORMATS.contains(&self.format.as_str())
            && [&self.topics, &self.declared, &self.recorded, &self.explore]
                .into_iter()
                .all(|items| {
                    items.len() <= TOPICS.len()
                        && items.iter().all(|item| TOPICS.contains(&item.as_str()))
                })
    }
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    first: String,
    second: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Selection {
    cards: Vec<String>,
}

fn validate_codes(codes: &[String], permitted: &[&str], count: usize) -> Result<(), &'static str> {
    if codes.len() != count
        || codes.iter().enumerate().any(|(index, code)| {
            !permitted.contains(&code.as_str()) || codes[..index].contains(code)
        })
    {
        return Err("invalid");
    }
    Ok(())
}

#[derive(Default)]
pub(super) struct Cache(VecDeque<(Value, Vec<String>)>);

impl Cache {
    fn get(&self, key: &Value) -> Option<Vec<String>> {
        self.0
            .iter()
            .find(|(stored, _)| stored == key)
            .map(|(_, plan)| plan.clone())
    }

    fn put(&mut self, key: Value, plan: Vec<String>) {
        if self.0.len() == CAPACITY {
            self.0.pop_front();
        }
        self.0.push_back((key, plan));
    }
}

#[derive(Serialize)]
pub struct Guide {
    digest: String,
    steps: Vec<String>,
    choices: Vec<u64>,
    cached: bool,
}

pub(super) fn hash(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit())
}

async fn fresh(transport: &Transport, path: &str, digest: &str) -> Result<Snapshot, &'static str> {
    let response = send(transport, path, "GET", None, None).await?;
    match response.status().as_u16() {
        200 => (),
        401 | 403 => return Err("forbidden"),
        404 => return Err("report_changed"),
        _ => return Err("network"),
    }
    let snapshot: Snapshot =
        serde_json::from_value(read_json(response, 8192).await?).map_err(|_| "invalid")?;
    if !hash(&snapshot.scope)
        || snapshot
            .signals
            .iter()
            .any(|(key, value)| !SIGNALS.contains(&key.as_str()) || *value > 12)
        || snapshot.choices.len() > SLOTS.len()
        || snapshot.choices.iter().enumerate().any(|(index, choice)| {
            !choice.valid()
                || snapshot.choices[..index]
                    .iter()
                    .any(|other| other.id == choice.id)
        })
    {
        return Err("invalid");
    }
    if snapshot.digest != digest {
        return Err("report_changed");
    }
    Ok(snapshot)
}

fn cache_key(source: &Snapshot, model: &Model, runtime: Version, revision: u8) -> Value {
    json!([
        source.scope,
        source.digest,
        source.signals,
        model.manifest_hash,
        runtime,
        revision
    ])
}

fn request_payload(model: &Model, source: &Snapshot, permitted: &[&str]) -> Value {
    let prompt = format!(
        "Order two distinct actions that can help a teacher inspect a synthetic overview. Signals: {}. +        evidence is a count of visible evidence items, explore is stated topics without confirmed records, +        options is vetted activities, and plan is a group planning estimate. Use only positive signals. +        Prefer explore or plan when present, then evidence or options as appropriate. Return the two action codes.",
        serde_json::to_string(&source.signals).expect("signal map")
    );
    json!({
        "model": model.name, "prompt": prompt, "think": false, "stream": false, "keep_alive": 0,
        "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 64},
        "format": {"type": "object", "additionalProperties": false, "required": ["first", "second"],
            "properties": {"first": {"type": "string", "enum": permitted},
                           "second": {"type": "string", "enum": permitted}}}
    })
}

fn activity_payload(model: &Model, choices: &[Choice], permitted: &[&str], count: usize) -> Value {
    let candidates: Vec<_> = choices.iter().zip(permitted).map(|(row, slot)| json!({
        "card": slot, "topics": row.topics, "interest": row.declared, "experience": row.recorded,
        "new_interest": row.explore, "format": row.format, "beginner": row.beginner, "days_left": row.days,
    })).collect();
    let prompt = format!(
        "Select {count} distinct activity cards in best-first order to help a teacher propose options. \
        All cards passed availability checks. Prefer stated interests first; a new_interest is a stated topic with no confirmed experience, suitable for a low-barrier trial. \
        Confirmed experience is a separate signal. Pick a mix of formats or interests when there is a comparable match. \
        For equally relevant cards prefer a beginner activity and enough time to join. Use only the given card codes. \
        Cards: {}. Return only JSON with the array cards.", json!(candidates)
    );
    json!({
        "model": model.name, "prompt": prompt, "think": false, "stream": false, "keep_alive": 0,
        "options": {"temperature": 0, "num_ctx": 3072, "num_predict": 64},
        "format": {"type": "object", "additionalProperties": false, "required": ["cards"],
            "properties": {"cards": {"type": "array", "minItems": count, "maxItems": count,
                                     "items": {"type": "string", "enum": permitted}}}}
    })
}

#[tauri::command]
pub async fn insight_guidance(
    transport: State<'_, Transport>,
    analysis: State<'_, Analysis>,
    scope: String,
    focus: String,
    digest: String,
    model_index: usize,
    rank_activities: Option<bool>,
) -> Result<Guide, &'static str> {
    let rank_activities = rank_activities.unwrap_or(false);
    let (kind, id) = scope.split_once('/').ok_or("request")?;
    if !matches!(kind, "student" | "group")
        || id.parse::<u64>().is_err()
        || (!focus.is_empty() && !TOPICS.contains(&focus.as_str()))
        || !hash(&digest)
    {
        return Err("request");
    }
    let path = format!("{EVIDENCE}{kind}/{id}/?focus={focus}");
    let _operation = analysis.operation.try_lock().map_err(|_| "busy")?;
    let source = fresh(&transport, &path, &digest).await?;
    let permitted: Vec<&str> = if rank_activities {
        SLOTS[..source.choices.len()].to_vec()
    } else {
        source
            .signals
            .iter()
            .filter(|(_, n)| **n > 0)
            .map(|(key, _)| key.as_str())
            .collect()
    };
    if permitted.len() < 2 {
        return Err("empty");
    }
    let model = MODELS.get(model_index).ok_or("model_missing")?;
    let store = analysis.models();
    let check_store = store.clone();
    let (exe, version) = tauri::async_runtime::spawn_blocking(move || {
        let (exe, version) = ollama()?;
        check_requirements(model, version, available_ram())?;
        match availability(&check_store, user_models().as_deref(), model) {
            "ready" | "installed" => Ok((exe, version)),
            _ => Err("model_missing"),
        }
    })
    .await
    .map_err(|_| "runtime")??;
    let count = if rank_activities {
        permitted.len().min(3)
    } else {
        2
    };
    let key = cache_key(
        &source,
        model,
        version,
        if rank_activities { 2 } else { REVISION },
    );
    let prior = analysis.insight_cache.lock().map_err(|_| "busy")?.get(&key);
    let cached = prior.is_some();
    let plan = if let Some(plan) = prior {
        plan
    } else {
        let _storage = analysis.storage_lock()?;
        let check_store = store.clone();
        tauri::async_runtime::spawn_blocking(move || prepare_model(&check_store, model))
            .await
            .map_err(|_| "runtime")??;
        let runtime = Runtime::start(&exe, &analysis.root, &store, model.min_ollama).await?;
        if runtime.version != Some(version) {
            return Err("runtime");
        }
        let payload = if rank_activities {
            activity_payload(model, &source.choices, &permitted, count)
        } else {
            request_payload(model, &source, &permitted)
        };
        let response = runtime
            .request(
                "/api/generate",
                payload,
                Duration::from_secs(model.inference_seconds),
            )
            .send()
            .await
            .map_err(http_error)?;
        if !response.status().is_success() {
            return Err("inference");
        }
        let body = read_json(response, 24_576).await?;
        if body["model"] != model.name || body["done"] != true || body["done_reason"] != "stop" {
            return Err("invalid");
        }
        let output = body["response"].as_str().ok_or("invalid")?;
        if rank_activities {
            serde_json::from_str::<Selection>(output)
                .map_err(|_| "invalid")?
                .cards
        } else {
            let plan: Plan = serde_json::from_str(output).map_err(|_| "invalid")?;
            vec![plan.first, plan.second]
        }
    };
    if fresh(&transport, &path, &digest).await? != source {
        return Err("report_changed");
    }
    validate_codes(&plan, &permitted, count)?;
    if !cached {
        analysis
            .insight_cache
            .lock()
            .map_err(|_| "busy")?
            .put(key, plan.clone());
    }
    let (steps, choices) = if rank_activities {
        let mut selected = Vec::with_capacity(plan.len());
        for code in plan {
            let position = permitted
                .iter()
                .position(|slot| *slot == code)
                .ok_or("invalid")?;
            selected.push(source.choices[position].id);
        }
        (Vec::new(), selected)
    } else {
        (plan, Vec::new())
    };
    Ok(Guide {
        digest,
        steps,
        choices,
        cached,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn activity_prompt_uses_slot_codes_and_controlled_metadata() {
        let choice = Choice {
            id: 987654321,
            topics: vec!["nature".into()],
            declared: vec!["nature".into()],
            recorded: vec![],
            explore: vec!["nature".into()],
            format: "fieldwork".into(),
            beginner: true,
            days: 20,
        };
        assert!(choice.valid());
        let prompt = activity_payload(&MODELS[1], &[choice], &["A"], 1);
        assert!(prompt["prompt"]
            .as_str()
            .unwrap()
            .contains("\"card\":\"A\""));
        assert!(!prompt.to_string().contains("987654321"));
        assert_eq!(validate_codes(&["B".into()], &["A"], 1), Err("invalid"));
        assert_eq!(
            validate_codes(&["A".into()], &["A", "B"], 2),
            Err("invalid")
        );
    }

    #[test]
    fn only_valid_disjoint_actions_and_bound_cache() {
        let mut snapshot = Snapshot {
            scope: "scope-A".into(),
            digest: "digest-A".into(),
            signals: BTreeMap::from([("evidence".into(), 3), ("options".into(), 2)]),
            choices: Vec::new(),
        };
        let plan = Plan {
            first: "evidence".into(),
            second: "options".into(),
        };
        let plan = vec![plan.first, plan.second];
        assert_eq!(validate_codes(&plan, &["evidence", "options"], 2), Ok(()));
        assert_eq!(
            validate_codes(&plan, &["evidence", "plan"], 2),
            Err("invalid")
        );
        assert_eq!(
            validate_codes(&["A".into(), "A".into()], &["A", "B"], 2),
            Err("invalid")
        );
        let payload = request_payload(&MODELS[1], &snapshot, &["evidence", "options"]).to_string();
        assert!(!payload.contains("scope-A") && !payload.contains("digest-A"));
        let mut cache = Cache::default();
        let key = cache_key(&snapshot, &MODELS[1], (0, 40, 21), 1);
        cache.put(key.clone(), plan);
        assert!(cache.get(&key).is_some());
        assert!(cache
            .get(&cache_key(&snapshot, &MODELS[0], (0, 40, 21), 1))
            .is_none());
        assert!(cache
            .get(&cache_key(&snapshot, &MODELS[1], (0, 40, 22), 1))
            .is_none());
        snapshot.scope = "scope-B".into();
        assert!(cache
            .get(&cache_key(&snapshot, &MODELS[1], (0, 40, 21), 1))
            .is_none());
    }
}
