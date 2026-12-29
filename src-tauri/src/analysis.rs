use std::{
    collections::HashMap,
    env, fs,
    future::{poll_fn, Future},
    io::{self, Read},
    net::TcpListener,
    os::windows::{io::AsRawHandle, process::CommandExt},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex as SyncMutex,
    task::Poll,
    time::Duration,
};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use tauri::{ipc::Channel, State};
use tokio::{
    sync::{oneshot, Mutex},
    time,
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, HANDLE},
    Storage::FileSystem::GetDiskFreeSpaceExW,
    System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    },
    System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX},
};

use crate::{send, Transport};

pub mod brief;
pub mod insights;
pub mod report;

pub const GATE: &str = "/api/teacher/local-analysis/";
const HIDDEN: u32 = 0x08000000;
const INSTALL_PAGE: &str = "https://ollama.com/download/windows";
type Version = (u32, u32, u32);

struct Model {
    name: &'static str,
    manifest_hash: &'static str,
    weights_hash: &'static str,
    max_bytes: u64,
    min_ollama: Version,
    min_free_ram: u64,
    review_draft: bool,
    download_seconds: u64,
    inference_seconds: u64,
}

const MODELS: [Model; 3] = [
    Model {
        name: "qwen3.5:2b-q4_K_M",
        manifest_hash: "1e2d21a4f03ab9e4a9c1976a4b7e88f21de61d65f2c5485d8fde8942be73f1e7",
        weights_hash: "20cb277f0967ace47b0b5d5658e5e494a88937f7378b74b5a266496400938f4c",
        max_bytes: 2_000_000_000,
        min_ollama: (0, 40, 6),
        min_free_ram: 3_000_000_000,
        download_seconds: 3600,
        inference_seconds: 180,
        review_draft: false,
    },
    Model {
        name: "qwen3.5:4b-q8_0",
        manifest_hash: "e15635ee93129fd2086640926e900c37589c5167561104abc3914bd6644c7e07",
        weights_hash: "50ce062dbe80b319b83b6abe505ef551632f48fa242c826abe8c4c994b14cc07",
        max_bytes: 5_300_000_000,
        min_ollama: (0, 40, 6),
        min_free_ram: 6_000_000_000,
        download_seconds: 3600,
        inference_seconds: 180,
        review_draft: false,
    },
    Model {
        name: "qwen3.5:9b-q4_K_M",
        manifest_hash: "56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90",
        weights_hash: "02d45dc1cf451ba2475ac33b301c2dd8f985abe4c182ce04a1f2f5bf0260278d",
        max_bytes: 6_700_000_000,
        min_ollama: (0, 40, 21),
        min_free_ram: 8_000_000_000,
        download_seconds: 7200,
        inference_seconds: 180,
        review_draft: true,
    },
];

pub struct Analysis {
    root: PathBuf,
    operation: Mutex<()>,
    cancellation: SyncMutex<Option<oneshot::Sender<()>>>,
    report_cache: SyncMutex<report::Cache>,
    insight_cache: SyncMutex<insights::Cache>,
    briefs: SyncMutex<brief::Cache>,
    warm: std::sync::Arc<SyncMutex<Option<brief::Warm>>>,
}

impl Analysis {
    pub fn new(root: PathBuf) -> Self {
        Self {
            root,
            operation: Mutex::new(()),
            cancellation: SyncMutex::new(None),
            report_cache: SyncMutex::new(report::Cache::default()),
            insight_cache: SyncMutex::new(insights::Cache::default()),
            briefs: SyncMutex::new(brief::Cache::default()),
            warm: Default::default(),
        }
    }

    pub fn clear_session(&self) {
        if let Ok(mut cancel) = self.cancellation.lock() {
            if let Some(tx) = cancel.take() {
                let _ = tx.send(());
            }
        }
        if let Ok(mut warm) = self.warm.lock() {
            warm.take();
        }
        if let Ok(mut cache) = self.briefs.lock() {
            *cache = Default::default();
        }
    }

    fn models(&self) -> PathBuf {
        self.root.join("models")
    }

    fn storage_lock(&self) -> Result<fs::File, &'static str> {
        fs::create_dir_all(&self.root).map_err(|_| "storage")?;
        let lock = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(self.root.join("operation.lock"))
            .map_err(|_| "storage")?;
        lock.try_lock().map_err(|_| "busy")?;
        Ok(lock)
    }
}

pub fn client() -> reqwest::Client {
    reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_secs(2))
        .timeout(Duration::from_secs(8))
        .build()
        .expect("loopback http client")
}

async fn authorize(transport: &Transport) -> Result<(), &'static str> {
    match send(transport, GATE, "GET", None, None)
        .await?
        .status()
        .as_u16()
    {
        204 => Ok(()),
        _ => Err("forbidden"),
    }
}

fn system_tool(name: &str) -> Command {
    let system = env::var_os("SystemRoot")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(r"C:\Windows"));
    let mut command = Command::new(system.join(name));
    command.creation_flags(HIDDEN);
    command
}

fn ollama() -> Result<(PathBuf, Version), &'static str> {
    let default = env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .map(|path| path.join("Programs/Ollama/ollama.exe"));
    let candidate = default
        .into_iter()
        .chain(env::var_os("PATH").into_iter().flat_map(|value| {
            env::split_paths(&value)
                .map(|path| path.join("ollama.exe"))
                .collect::<Vec<_>>()
        }))
        .find(|path| path.is_absolute() && path.is_file())
        .ok_or("runtime_missing")?;
    let signature = system_tool("System32/WindowsPowerShell/v1.0/powershell.exe")
        .args(["-NoProfile", "-NonInteractive", "-Command",
            "$ErrorActionPreference='Stop'; Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1'); $s=Get-AuthenticodeSignature -LiteralPath $env:POSTUP_OLLAMA_EXE; if($s.Status -ne 'Valid' -or $s.SignerCertificate.GetNameInfo('SimpleName',$false) -ne 'Ollama Inc.'){exit 1}"])
        .env_remove("PSModulePath")
        .env("POSTUP_OLLAMA_EXE", &candidate).output().map_err(|_| "runtime_unverified")?;
    if !signature.status.success() {
        return Err("runtime_unverified");
    }
    let cli = Command::new(&candidate)
        .arg("--version")
        .creation_flags(HIDDEN)
        .env("OLLAMA_HOST", "http://127.0.0.1:0")
        .env("NO_PROXY", "*")
        .output()
        .map_err(|_| "runtime")?;
    let version = String::from_utf8_lossy(&cli.stdout)
        .lines()
        .find_map(|line| {
            line.trim()
                .strip_prefix("Warning: client version is ")
                .and_then(parse_version)
        })
        .filter(|_| cli.status.success())
        .ok_or("runtime")?;
    Ok((candidate, version))
}

fn parse_version(version: &str) -> Option<Version> {
    let mut parts = version.split('.');
    let version = (
        parts.next()?.parse().ok()?,
        parts.next()?.parse().ok()?,
        parts.next()?.parse().ok()?,
    );
    parts.next().is_none().then_some(version)
}

fn available_ram() -> Option<u64> {
    let mut info = MEMORYSTATUSEX::default();
    info.dwLength = std::mem::size_of_val(&info) as u32;
    (unsafe { GlobalMemoryStatusEx(&mut info) } != 0).then_some(info.ullAvailPhys)
}

fn check_requirements(
    model: &Model,
    version: Version,
    ram: Option<u64>,
) -> Result<(), &'static str> {
    if version < model.min_ollama {
        return Err("runtime_old");
    }
    if model.min_free_ram > 0 && ram.is_some_and(|bytes| bytes < model.min_free_ram) {
        return Err("memory");
    }
    Ok(())
}

fn user_models() -> Option<PathBuf> {
    env::var_os("OLLAMA_MODELS")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
        .or_else(|| {
            env::var_os("USERPROFILE")
                .map(PathBuf::from)
                .map(|path| path.join(".ollama/models"))
        })
}

#[derive(Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
struct Blob {
    media_type: String,
    digest: String,
    size: u64,
}

#[derive(Deserialize)]
struct Manifest {
    config: Blob,
    layers: Vec<Blob>,
}

fn blob_path(store: &Path, blob: &Blob) -> Result<PathBuf, &'static str> {
    let hash = blob.digest.strip_prefix("sha256:").ok_or("integrity")?;
    if hash.len() != 64
        || !hash
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit() && !byte.is_ascii_uppercase())
    {
        return Err("integrity");
    }
    Ok(store.join("blobs").join(format!("sha256-{hash}")))
}

fn manifest_path(store: &Path, model: &Model) -> PathBuf {
    let (name, tag) = model.name.split_once(':').expect("fixed model tag");
    store
        .join("manifests/registry.ollama.ai/library")
        .join(name)
        .join(tag)
}

fn sha256(mut reader: impl Read) -> io::Result<String> {
    let mut sha = Sha256::new();
    io::copy(&mut reader, &mut sha)?;
    Ok(format!("{:x}", sha.finalize()))
}

fn read_manifest(file: fs::File) -> Result<(Vec<u8>, Manifest), &'static str> {
    let mut raw = Vec::new();
    file.take(32_769)
        .read_to_end(&mut raw)
        .map_err(|_| "storage")?;
    if raw.len() > 32_768 {
        return Err("integrity");
    }
    let manifest: Manifest = serde_json::from_slice(&raw).map_err(|_| "integrity")?;
    Ok((raw, manifest))
}

fn model_manifest(store: &Path, model: &Model) -> Result<(Vec<u8>, Manifest), &'static str> {
    let file = fs::File::open(manifest_path(store, model)).map_err(|error| {
        if error.kind() == io::ErrorKind::NotFound {
            "model_missing"
        } else {
            "storage"
        }
    })?;
    let (raw, manifest) = read_manifest(file)?;
    if !sha256(raw.as_slice()).is_ok_and(|hash| hash == model.manifest_hash) {
        // Ollama may wrap the published manifest as the final layer when pulling GGUF models.
        let wrapper = manifest
            .layers
            .last()
            .filter(|layer| {
                layer.media_type == "application/vnd.docker.distribution.manifest.v2+json"
                    && layer.digest.strip_prefix("sha256:") == Some(model.manifest_hash)
            })
            .ok_or("integrity")?;
        let file = fs::File::open(blob_path(store, wrapper)?).map_err(|_| "integrity")?;
        let (upstream_raw, upstream) = read_manifest(file)?;
        if !sha256(upstream_raw.as_slice()).is_ok_and(|hash| hash == model.manifest_hash)
            || upstream.config != manifest.config
            || upstream.layers != manifest.layers[..manifest.layers.len() - 1]
        {
            return Err("integrity");
        }
    }
    let mut weights = manifest
        .layers
        .iter()
        .filter(|layer| layer.media_type == "application/vnd.ollama.image.model");
    if !weights
        .next()
        .is_some_and(|layer| layer.digest.strip_prefix("sha256:") == Some(model.weights_hash))
        || weights.next().is_some()
    {
        return Err("integrity");
    }
    let mut size = 0u64;
    for blob in std::iter::once(&manifest.config).chain(&manifest.layers) {
        let path = blob_path(store, blob)?;
        let metadata = fs::metadata(path).map_err(|_| "integrity")?;
        size = size.saturating_add(blob.size);
        if !metadata.is_file() || metadata.len() != blob.size || size > model.max_bytes {
            return Err("integrity");
        }
    }
    Ok((raw, manifest))
}

fn verify_model(store: &Path, model: &Model) -> Result<(), &'static str> {
    let (_, manifest) = model_manifest(store, model)?;
    for blob in std::iter::once(&manifest.config).chain(&manifest.layers) {
        let file = fs::File::open(blob_path(store, blob)?).map_err(|_| "integrity")?;
        if sha256(file.take(blob.size)).map_err(|_| "integrity")? != &blob.digest[7..] {
            return Err("integrity");
        }
    }
    Ok(())
}

fn reuse_model(source: &Path, destination: &Path, model: &Model) -> Result<(), &'static str> {
    let (raw, manifest) = model_manifest(source, model)?;
    fs::create_dir_all(destination.join("blobs")).map_err(|_| "storage")?;
    for blob in std::iter::once(&manifest.config).chain(&manifest.layers) {
        let link = blob_path(destination, blob)?;
        let original = blob_path(source, blob)?;
        match fs::hard_link(&original, &link) {
            Ok(()) => (),
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => (),
            Err(_) => {
                if free_bytes(destination)? < blob.size + 250_000_000 {
                    return Err("disk");
                }
                let pending = link.with_extension("pending");
                let mut input = fs::File::open(original).map_err(|_| "storage")?;
                let mut output = fs::File::create(&pending).map_err(|_| "storage")?;
                let copied = io::copy(&mut input, &mut output);
                drop(output);
                if copied.ok() != Some(blob.size) {
                    let _ = fs::remove_file(pending);
                    return Err("storage");
                }
                fs::rename(pending, link).map_err(|_| "storage")?;
            }
        }
    }
    let path = manifest_path(destination, model);
    fs::create_dir_all(path.parent().ok_or("storage")?).map_err(|_| "storage")?;
    let pending = path.with_extension("pending");
    fs::write(&pending, raw)
        .and_then(|_| fs::rename(&pending, path))
        .map_err(|_| "storage")?;
    Ok(())
}

fn prepare_model(store: &Path, model: &Model) -> Result<(), &'static str> {
    if model_manifest(store, model).is_err() {
        if let Some(source) = user_models().filter(|path| model_manifest(path, model).is_ok()) {
            reuse_model(&source, store, model)?;
        }
    }
    verify_model(store, model)
}

fn free_bytes(path: &Path) -> Result<u64, &'static str> {
    use std::os::windows::ffi::OsStrExt;
    let name: Vec<u16> = path
        .as_os_str()
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let mut bytes = 0;
    let success = unsafe {
        GetDiskFreeSpaceExW(
            name.as_ptr(),
            &mut bytes,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    if success == 0 {
        return Err("storage");
    }
    Ok(bytes)
}

struct Runtime {
    process: Child,
    job: HANDLE,
    origin: String,
    http: reqwest::Client,
    version: Option<Version>,
}

// The job handle moves with its sole owner and is touched only when starting or dropping the runtime.
unsafe impl Send for Runtime {}

impl Drop for Runtime {
    fn drop(&mut self) {
        unsafe { CloseHandle(self.job) };
        let _ = self.process.kill();
        let _ = self.process.wait();
    }
}

impl Runtime {
    async fn start(
        exe: &Path,
        root: &Path,
        models: &Path,
        minimum: Version,
    ) -> Result<Self, &'static str> {
        let listener = TcpListener::bind("127.0.0.1:0").map_err(|_| "runtime")?;
        let address = listener.local_addr().map_err(|_| "runtime")?;
        let mut command = Command::new(exe);
        command
            .arg("serve")
            .creation_flags(HIDDEN)
            .current_dir(root)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .env_clear();
        for name in [
            "SystemRoot",
            "WINDIR",
            "SystemDrive",
            "TEMP",
            "TMP",
            "ProgramData",
        ] {
            if let Some(value) = env::var_os(name) {
                command.env(name, value);
            }
        }
        command
            .env("USERPROFILE", root)
            .env("LOCALAPPDATA", root)
            .env("APPDATA", root)
            .env("OLLAMA_MODELS", models)
            .env("OLLAMA_HOST", address.to_string())
            .env("OLLAMA_NO_CLOUD", "1")
            .env("OLLAMA_NOPRUNE", "1")
            .env("OLLAMA_NUM_PARALLEL", "1")
            .env("OLLAMA_MAX_LOADED_MODELS", "1")
            .env("OLLAMA_VULKAN", "0")
            .env("OLLAMA_KEEP_ALIVE", "0")
            .env("OLLAMA_LOAD_TIMEOUT", "90s");
        #[cfg(test)]
        if env::var("PILOT_CPU").as_deref() == Ok("1") {
            command
                .env("CUDA_VISIBLE_DEVICES", "-1")
                .env("ROCR_VISIBLE_DEVICES", "-1");
        }
        let job = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
        if job.is_null() {
            return Err("runtime");
        }
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let configured = unsafe {
            SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                (&limits as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                std::mem::size_of_val(&limits) as u32,
            )
        };
        if configured == 0 {
            unsafe { CloseHandle(job) };
            return Err("runtime");
        }
        drop(listener);
        let process = match command.spawn() {
            Ok(process) => process,
            Err(_) => {
                unsafe { CloseHandle(job) };
                return Err("runtime");
            }
        };
        let mut runtime = Self {
            process,
            job,
            origin: format!("http://{address}"),
            http: client(),
            version: None,
        };
        if unsafe { AssignProcessToJobObject(job, runtime.process.as_raw_handle().cast()) } == 0 {
            return Err("runtime");
        }
        for _ in 0..60 {
            if runtime.process.try_wait().map_err(|_| "runtime")?.is_some() {
                return Err("runtime");
            }
            if let Ok(response) = runtime
                .http
                .get(format!("{}/api/version", runtime.origin))
                .timeout(Duration::from_millis(300))
                .send()
                .await
            {
                let version = read_json(response, 2048).await.map_err(|_| "runtime")?;
                runtime.version = version["version"].as_str().and_then(parse_version);
                return if runtime.version.is_some_and(|version| version >= minimum) {
                    Ok(runtime)
                } else {
                    Err("runtime_old")
                };
            }
            time::sleep(Duration::from_millis(150)).await;
        }
        Err("runtime")
    }

    fn request(&self, path: &str, payload: Value, timeout: Duration) -> reqwest::RequestBuilder {
        self.http
            .post(format!("{}{path}", self.origin))
            .timeout(timeout)
            .json(&payload)
    }
}

async fn read_json(mut response: reqwest::Response, limit: usize) -> Result<Value, &'static str> {
    let mut body = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(http_error)? {
        if body.len() + chunk.len() > limit {
            return Err("invalid");
        }
        body.extend_from_slice(&chunk);
    }
    serde_json::from_slice(&body).map_err(|_| "invalid")
}

fn http_error(error: reqwest::Error) -> &'static str {
    if error.is_timeout() {
        "timeout"
    } else {
        "runtime"
    }
}

#[derive(Serialize)]
pub struct Status {
    ram_mib: Option<u64>,
    vram_mib: Option<u64>,
    runtime: &'static str,
    models: Vec<&'static str>,
    blocks: Vec<Option<&'static str>>,
}

fn availability(store: &Path, installed: Option<&Path>, model: &Model) -> &'static str {
    match model_manifest(store, model) {
        Ok(_) => "ready",
        Err(_) if installed.is_some_and(|path| model_manifest(path, model).is_ok()) => "installed",
        Err("model_missing") => "missing",
        Err(_) => "invalid",
    }
}

#[tauri::command]
pub async fn analysis_status(
    transport: State<'_, Transport>,
    analysis: State<'_, Analysis>,
) -> Result<Status, &'static str> {
    authorize(&transport).await?;
    let store = analysis.models();
    tauri::async_runtime::spawn_blocking(move || {
        let installed = user_models();
        let runtime = ollama();
        let ram = available_ram();
        let mut info = MEMORYSTATUSEX::default();
        info.dwLength = std::mem::size_of_val(&info) as u32;
        let ram_mib =
            (unsafe { GlobalMemoryStatusEx(&mut info) } != 0).then_some(info.ullTotalPhys >> 20);
        // Best effort only. Ollama handles GPU offload, including non-NVIDIA devices.
        let vram_mib = system_tool("System32/nvidia-smi.exe")
            .args(["--query-gpu=memory.total", "--format=csv,noheader,nounits"])
            .output()
            .ok()
            .filter(|out| out.status.success())
            .and_then(|out| {
                String::from_utf8_lossy(&out.stdout)
                    .lines()
                    .filter_map(|s| s.trim().parse::<u64>().ok())
                    .max()
            });
        Status {
            ram_mib,
            vram_mib,
            runtime: runtime.as_ref().map_or_else(|error| *error, |_| "ready"),
            models: MODELS
                .iter()
                .map(|model| availability(&store, installed.as_deref(), model))
                .collect(),
            blocks: MODELS
                .iter()
                .map(|model| {
                    runtime
                        .as_ref()
                        .ok()
                        .and_then(|(_, version)| check_requirements(model, *version, ram).err())
                })
                .collect(),
        }
    })
    .await
    .map_err(|_| "runtime")
}

#[tauri::command]
pub async fn analysis_open_source(
    transport: State<'_, Transport>,
    model_index: Option<usize>,
) -> Result<(), &'static str> {
    authorize(&transport).await?;
    let url = match model_index {
        None => INSTALL_PAGE.to_owned(),
        Some(index) => format!(
            "https://ollama.com/library/{}",
            MODELS.get(index).ok_or("model_missing")?.name
        ),
    };
    system_tool("explorer.exe")
        .arg(url)
        .spawn()
        .map_err(|_| "source")?;
    Ok(())
}

#[derive(Serialize)]
pub struct Progress {
    bytes: u64,
    verifying: bool,
}

async fn pull(
    request: reqwest::RequestBuilder,
    model: &Model,
    progress: Channel<Progress>,
) -> Result<(), &'static str> {
    let mut response = request.send().await.map_err(http_error)?;
    if !response.status().is_success() {
        return Err("download");
    }
    let mut line = Vec::new();
    let mut layers = HashMap::<String, u64>::new();
    while let Some(chunk) = response.chunk().await.map_err(http_error)? {
        for byte in chunk {
            if byte != b'\n' {
                if line.len() >= 16_384 {
                    return Err("download");
                }
                line.push(byte);
                continue;
            }
            let event: Value = serde_json::from_slice(&line).map_err(|_| "download")?;
            line.clear();
            if event["error"].is_string() {
                return Err("download");
            }
            if event["status"] == "success" {
                return Ok(());
            }
            if let (Some(layer), Some(total), Some(done)) = (
                event["digest"].as_str(),
                event["total"].as_u64(),
                event["completed"].as_u64(),
            ) {
                if total > model.max_bytes || done > total || layers.len() > 32 {
                    return Err("integrity");
                }
                layers.insert(layer.to_owned(), done);
                let bytes = layers.values().sum();
                if bytes > model.max_bytes {
                    return Err("integrity");
                }
                progress
                    .send(Progress {
                        bytes,
                        verifying: false,
                    })
                    .map_err(|_| "cancelled")?;
            }
        }
    }
    Err("download")
}

#[tauri::command]
pub async fn analysis_download(
    transport: State<'_, Transport>,
    analysis: State<'_, Analysis>,
    model_index: usize,
    progress: Channel<Progress>,
) -> Result<(), &'static str> {
    if matches!(
        transport.credential_service.as_str(),
        "ua.postup.desktop"
            | "ua.postup.desktop.rc090"
            | "ua.postup.desktop.rc091"
            | "ua.postup.desktop.rc100"
            | "ua.postup.desktop.rc101"
    ) {
        return Err("forbidden");
    }
    authorize(&transport).await?;
    let model = MODELS.get(model_index).ok_or("model_missing")?;
    let _operation = analysis.operation.try_lock().map_err(|_| "busy")?;
    analysis.warm.lock().map_err(|_| "busy")?.take();
    let _storage = analysis.storage_lock()?;
    let (sender, cancel) = oneshot::channel();
    *analysis.cancellation.lock().map_err(|_| "busy")? = Some(sender);
    let result = async {
        progress
            .send(Progress {
                bytes: 0,
                verifying: false,
            })
            .map_err(|_| "cancelled")?;
        let store = analysis.models();
        if model_manifest(&store, model).is_ok() {
            return Err("already_installed");
        }
        let disk_required = model.max_bytes + 250_000_000;
        if free_bytes(&analysis.root)? < disk_required {
            return Err("disk");
        }
        let (exe, version) = tauri::async_runtime::spawn_blocking(ollama)
            .await
            .map_err(|_| "runtime")??;
        check_requirements(model, version, available_ram())?;
        let runtime = Runtime::start(&exe, &analysis.root, &store, model.min_ollama).await?;
        let request = runtime.request(
            "/api/pull",
            json!({"model": model.name, "stream": true}),
            Duration::from_secs(model.download_seconds),
        );
        pull(request, model, progress.clone()).await?;
        drop(runtime);
        progress
            .send(Progress {
                bytes: 0,
                verifying: true,
            })
            .map_err(|_| "cancelled")?;
        tauri::async_runtime::spawn_blocking(move || verify_model(&store, model))
            .await
            .map_err(|_| "integrity")?
    };
    let output = cancellable(cancel, result).await;
    *analysis.cancellation.lock().map_err(|_| "busy")? = None;
    output
}

async fn cancellable<T>(
    mut cancel: oneshot::Receiver<()>,
    result: impl Future<Output = Result<T, &'static str>>,
) -> Result<T, &'static str> {
    let mut result = std::pin::pin!(result);
    poll_fn(|context| {
        if std::pin::Pin::new(&mut cancel).poll(context).is_ready() {
            return Poll::Ready(Err("cancelled"));
        }
        result.as_mut().poll(context)
    })
    .await
}

#[tauri::command]
pub fn analysis_cancel(analysis: State<'_, Analysis>) {
    if let Ok(mut active) = analysis.cancellation.lock() {
        if let Some(sender) = active.take() {
            let _ = sender.send(());
        }
    }
}

#[derive(Deserialize, Serialize, PartialEq, Debug)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    records: u16,
    confirmed: u16,
    difference: u16,
}

const FIXTURE: Observation = Observation {
    records: 15,
    confirmed: 13,
    difference: 2,
};

fn verified_response(body: Value, model: &Model) -> Result<Observation, &'static str> {
    if body["model"] != model.name || body["done"] != true || body["done_reason"] != "stop" {
        return Err("invalid");
    }
    let observed: Observation =
        serde_json::from_str(body["response"].as_str().ok_or("invalid")?).map_err(|_| "invalid")?;
    if observed != FIXTURE {
        return Err("invalid");
    }
    Ok(observed)
}

#[tauri::command]
pub async fn analysis_run(
    transport: State<'_, Transport>,
    analysis: State<'_, Analysis>,
    model_index: usize,
    empty: bool,
) -> Result<Observation, &'static str> {
    authorize(&transport).await?;
    if empty {
        return Err("empty");
    }
    let model = MODELS.get(model_index).ok_or("model_missing")?;
    let _operation = analysis.operation.try_lock().map_err(|_| "busy")?;
    analysis.warm.lock().map_err(|_| "busy")?.take();
    let _storage = analysis.storage_lock()?;
    let store = analysis.models();
    let validated = store.clone();
    let exe = tauri::async_runtime::spawn_blocking(move || {
        let (exe, version) = ollama()?;
        check_requirements(model, version, available_ram())?;
        prepare_model(&validated, model)?;
        Ok::<_, &'static str>(exe)
    })
    .await
    .map_err(|_| "runtime")??;
    let runtime = Runtime::start(&exe, &analysis.root, &store, model.min_ollama).await?;
    let prompt = format!(
        "The synthetic report has {} achievement records, of which {} are confirmed. \
        Return JSON with records (total count), confirmed (confirmed count), and difference \
        (total minus confirmed). Return only those integer fields.",
        FIXTURE.records, FIXTURE.confirmed
    );
    let payload = json!({
        "model": model.name, "prompt": prompt, "think": false, "stream": false, "keep_alive": 0,
        "options": { "temperature": 0, "num_ctx": 2048, "num_predict": 80 },
        "format": { "type": "object", "additionalProperties": false,
            "properties": { "records": {"type":"integer"}, "confirmed": {"type":"integer"},
                "difference": {"type":"integer"} },
            "required": ["records", "confirmed", "difference"] }
    });
    let response = runtime
        .request(
            "/api/generate",
            payload,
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
    verified_response(read_json(response, 24_576).await?, model)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn qwen9_requires_its_runtime_version_and_cpu_memory() {
        let qwen9 = &MODELS[2];
        assert_eq!(parse_version("0.40.21"), Some((0, 40, 21)));
        assert_eq!(parse_version("0.40.21-rc.1"), None);
        assert_eq!(
            check_requirements(qwen9, (0, 40, 6), None),
            Err("runtime_old")
        );
        assert_eq!(
            check_requirements(qwen9, (0, 40, 21), Some(qwen9.min_free_ram - 1)),
            Err("memory")
        );
        assert_eq!(
            check_requirements(qwen9, (0, 40, 21), Some(qwen9.min_free_ram)),
            Ok(())
        );
        assert_eq!(
            check_requirements(&MODELS[1], (0, 40, 6), Some(16_000_000_000)),
            Ok(())
        );
    }

    fn mock_runtime(
        delay: Duration,
        status: &str,
        body: &'static str,
    ) -> (String, std::thread::JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let response = format!(
            "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        );
        let worker = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut request = [0; 4096];
            let _ = stream.read(&mut request);
            std::thread::sleep(delay);
            let _ = stream.write_all(response.as_bytes());
        });
        (format!("http://{address}"), worker)
    }

    #[test]
    fn handles_stream_errors_timeout_and_cancellation() {
        tauri::async_runtime::block_on(async {
            let (url, worker) = mock_runtime(Duration::ZERO, "200 OK",
                "{\"digest\":\"blob\",\"total\":10,\"completed\":6}\n{\"error\":\"connection failed\"}\n");
            let updates = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
            let observed = updates.clone();
            let channel = Channel::new(move |_| {
                observed.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                Ok(())
            });
            assert_eq!(
                pull(client().post(url), &MODELS[0], channel).await,
                Err("download")
            );
            assert_eq!(updates.load(std::sync::atomic::Ordering::Relaxed), 1);
            worker.join().unwrap();

            let (url, worker) = mock_runtime(Duration::from_millis(200), "200 OK", "{}");
            let result = client()
                .get(url)
                .timeout(Duration::from_millis(50))
                .send()
                .await;
            assert_eq!(http_error(result.unwrap_err()), "timeout");
            worker.join().unwrap();

            let (send, receive) = oneshot::channel();
            tauri::async_runtime::spawn(async move {
                time::sleep(Duration::from_millis(15)).await;
                send.send(()).unwrap();
            });
            assert_eq!(
                cancellable(receive, std::future::pending::<Result<(), &str>>()).await,
                Err("cancelled")
            );
        });
    }

    #[test]
    fn accepts_only_the_checked_observation() {
        let model = &MODELS[0];
        let mut response =
            json!({"model": model.name, "done": true, "done_reason": "stop", "response": ""});
        for invalid in [
            "plain text",
            "{}",
            r#"{"records":15,"confirmed":13,"difference":3}"#,
            r#"{"records":15,"confirmed":13,"difference":2,"advice":"guess"}"#,
            r#"{"records":15,"records":15,"confirmed":13,"difference":2}"#,
        ] {
            response["response"] = json!(invalid);
            assert_eq!(verified_response(response.clone(), model), Err("invalid"));
        }
        response["response"] = json!(r#"{"records":15,"confirmed":13,"difference":2}"#);
        assert_eq!(verified_response(response.clone(), model), Ok(FIXTURE));
        response["done_reason"] = json!("length");
        assert_eq!(verified_response(response, model), Err("invalid"));
    }
}
