//! RustDive's Windows CUA jev-use fallback. The driver sees and acts; Jev only
//! scores host-owned choices. A chooser cannot authorize an action or create
//! its arguments.
use std::{collections::BTreeMap, ffi::OsStr, path::Path, process::Stdio, time::Duration};

use serde_json::{Value, json};
use tokio::{
    io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader},
    process::{Child, ChildStdin, ChildStdout, Command},
};
use url::{Host, Url};

mod typesafe;

const TIMEOUT: Duration = Duration::from_secs(4);
const MAX_DRIVER_LINE: u64 = 2 * 1024 * 1024;
const MAX_DECISION_BYTES: usize = 64 * 1024;
const MAX_CANDIDATES: usize = 24;

type Bounds = (i32, i32, u32, u32);

#[derive(Debug, thiserror::Error)]
pub enum CuaError {
    #[error("CUA fallback configuration is invalid")]
    Config,
    #[error("CUA driver did not return a valid observation or receipt")]
    Driver,
    #[error("Local Jev endpoint did not return a valid reply")]
    Decision,
    #[error("TypeSafe Jev requires a valid TYPESAFE_API_KEY")]
    TypeSafeAuth,
    #[error("TypeSafe Jev returned HTTP {0}")]
    TypeSafeHttp(u16),
    #[error("TypeSafe Jev did not return a valid reply")]
    TypeSafeDecision,
    #[error("CUA fallback target changed before input")]
    Stale,
}

struct Mcp {
    _child: Child,
    input: ChildStdin,
    output: BufReader<ChildStdout>,
    next_id: u64,
}

fn driver_command(path: &Path) -> Command {
    let mut process = Command::new(path);
    process
        .args(["mcp", "--legacy-mcp", "--direct", "--text-only"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .env_clear()
        // CUA Driver enables telemetry unless opted out. env_clear alone would
        // also discard an opt-out supplied by the parent process.
        .env("DO_NOT_TRACK", "1");
    // Do not inherit provider keys, proxy settings or unrelated app state.
    for name in [
        "SystemRoot",
        "WINDIR",
        "PATH",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
    ] {
        if let Some(value) = std::env::var_os(name) {
            process.env(name, value);
        }
    }
    process
}

impl Mcp {
    async fn start(path: &Path) -> Result<Self, CuaError> {
        if !path.is_absolute() || !path.is_file() {
            return Err(CuaError::Config);
        }
        let mut child = driver_command(path).spawn().map_err(|_| CuaError::Driver)?;
        let mut client = Self {
            input: child.stdin.take().ok_or(CuaError::Driver)?,
            output: BufReader::new(child.stdout.take().ok_or(CuaError::Driver)?),
            _child: child,
            next_id: 1,
        };
        let meta = client
            .call(
                "initialize",
                json!({
                    "protocolVersion": "2025-06-18",
                    "clientInfo": {"name":"RustDive", "version":env!("CARGO_PKG_VERSION")},
                    "capabilities": {}
                }),
            )
            .await?;
        if !matches!(
            meta["protocolVersion"].as_str(),
            Some("2025-06-18" | "2025-03-26" | "2024-11-05")
        ) {
            return Err(CuaError::Driver);
        }
        client
            .send(json!({"jsonrpc":"2.0", "method":"notifications/initialized"}))
            .await?;
        Ok(client)
    }

    async fn send(&mut self, message: Value) -> Result<(), CuaError> {
        let mut bytes = serde_json::to_vec(&message).map_err(|_| CuaError::Driver)?;
        bytes.push(b'\n');
        tokio::time::timeout(TIMEOUT, self.input.write_all(&bytes))
            .await
            .map_err(|_| CuaError::Driver)?
            .map_err(|_| CuaError::Driver)
    }

    async fn call(&mut self, method: &str, params: Value) -> Result<Value, CuaError> {
        let id = self.next_id;
        self.next_id = self.next_id.checked_add(1).ok_or(CuaError::Driver)?;
        self.send(json!({"jsonrpc":"2.0", "id":id, "method":method, "params":params}))
            .await?;
        tokio::time::timeout(TIMEOUT, async {
            for _ in 0..24 {
                let mut line = Vec::new();
                let n = (&mut self.output)
                    .take(MAX_DRIVER_LINE + 1)
                    .read_until(b'\n', &mut line)
                    .await
                    .map_err(|_| CuaError::Driver)?;
                if n == 0 || n as u64 > MAX_DRIVER_LINE || !line.ends_with(b"\n") {
                    return Err(CuaError::Driver);
                }
                let received: Value =
                    serde_json::from_slice(&line).map_err(|_| CuaError::Driver)?;
                if received.get("id").is_none() && received.get("method").is_some() {
                    continue; // Notifications have no action authority.
                }
                if received.get("id").and_then(Value::as_u64) != Some(id)
                    || received.get("error").is_some()
                {
                    return Err(CuaError::Driver);
                }
                return received.get("result").cloned().ok_or(CuaError::Driver);
            }
            Err(CuaError::Driver)
        })
        .await
        .map_err(|_| CuaError::Driver)?
    }

    async fn tool(&mut self, name: &'static str, arguments: Value) -> Result<Value, CuaError> {
        if !matches!(name, "get_window_state" | "click") {
            return Err(CuaError::Config);
        }
        let result = self
            .call("tools/call", json!({"name":name,"arguments":arguments}))
            .await?;
        if result["isError"].as_bool() == Some(true) {
            return Err(CuaError::Driver);
        }
        if let Some(object) = result.get("structuredContent") {
            if object.is_object() {
                return Ok(object.clone());
            }
            return Err(CuaError::Driver);
        }
        let text = result["content"]
            .as_array()
            .filter(|blocks| blocks.len() == 1)
            .and_then(|blocks| blocks[0]["text"].as_str())
            .ok_or(CuaError::Driver)?;
        let object: Value = serde_json::from_str(text).map_err(|_| CuaError::Driver)?;
        if !object.is_object() {
            return Err(CuaError::Driver);
        }
        Ok(object)
    }

    async fn observe(&mut self, pid: u32, window: u64) -> Result<Observation, CuaError> {
        let state = self
            .tool(
                "get_window_state",
                json!({
                    "pid":pid, "window_id":window, "tree_format":"elements",
                    "include_accessibility_tree":true, "include_screenshot":false,
                    "max_elements":240, "timeout_ms":1200
                }),
            )
            .await?;
        parse_observation(&state, pid, window).ok_or(CuaError::Driver)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Candidate {
    id: String,
    label: String,
    role: &'static str,
    token: String,
    automation_id: Option<String>,
    bounds: Bounds,
}

impl Candidate {
    fn same_control(&self, later: &Self) -> bool {
        self.id == later.id
            && self.label == later.label
            && self.role == later.role
            && self.automation_id == later.automation_id
            && self.bounds == later.bounds
    }
}

struct Observation {
    snapshot: String,
    revision: u64,
    window_bounds: Bounds,
    candidates: BTreeMap<String, Candidate>,
}

fn rect(v: &Value) -> Option<Bounds> {
    let get = |a, b| v.get(a).or_else(|| v.get(b)).and_then(Value::as_u64);
    let x = i32::try_from(v["x"].as_i64()?).ok()?;
    let y = i32::try_from(v["y"].as_i64()?).ok()?;
    let w = u32::try_from(get("w", "width")?).ok()?;
    let h = u32::try_from(get("h", "height")?).ok()?;
    (w != 0
        && h != 0
        && w <= 32_768
        && h <= 32_768
        && x.checked_add(w as i32).is_some()
        && y.checked_add(h as i32).is_some())
    .then_some((x, y, w, h))
}

fn inside((x, y, w, h): Bounds, (px, py, pw, ph): Bounds) -> bool {
    x >= px
        && y >= py
        && i64::from(x) + i64::from(w) <= i64::from(px) + i64::from(pw)
        && i64::from(y) + i64::from(h) <= i64::from(py) + i64::from(ph)
}

fn normalized(raw: &str) -> Option<String> {
    if raw.is_empty()
        || raw.len() > 120
        || !raw.is_ascii()
        || raw.bytes().any(|b| b.is_ascii_control())
    {
        return None;
    }
    Some(
        raw.split_ascii_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .to_ascii_lowercase(),
    )
}

// Positive vocabulary for this initial automatic lane. Arbitrary native UIA
// labels are not proof of safety; high-stakes actions are not offered here.
fn safe_label(label: &str) -> bool {
    matches!(
        label,
        "zoom in"
            | "zoom out"
            | "reset zoom"
            | "actual size"
            | "fit to window"
            | "fit to page"
            | "fit to width"
            | "next page"
            | "previous page"
            | "page up"
            | "page down"
            | "show navigation pane"
            | "hide navigation pane"
            | "expand details"
            | "collapse details"
            | "show details"
            | "hide details"
    )
}

fn query_label(raw: &str) -> Option<String> {
    let norm = normalized(raw)?;
    let text = norm.strip_prefix("the ").unwrap_or(&norm);
    let text = text.strip_suffix(" button").unwrap_or(text);
    safe_label(text).then(|| text.to_owned())
}

fn parse_observation(state: &Value, pid: u32, window: u64) -> Option<Observation> {
    if pid == 0
        || window == 0
        || state["pid"].as_u64()? != u64::from(pid)
        || state["window_id"].as_u64()? != window
        || !state["elements_complete"].as_bool()?
        || state["truncated"].as_bool()?
        || state["degraded"].as_bool() == Some(true)
    {
        return None;
    }
    let revision = state["ui_tree_revision"].as_u64()?;
    let window_bounds = rect(&state["window_bounds"])?;
    let snapshot = state["snapshot_id"].as_str()?;
    if snapshot.len() != 9
        || !snapshot.starts_with('s')
        || !snapshot[1..]
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    {
        return None;
    }
    let rows = state["elements"].as_array()?;
    if rows.len() > 240 || state["returned_element_count"].as_u64()? != rows.len() as u64 {
        return None;
    }
    let mut indexed = BTreeMap::new();
    for row in rows {
        if indexed
            .insert(row["element_index"].as_u64()?, row)
            .is_some()
        {
            return None;
        }
    }
    let mut candidates = BTreeMap::new();
    for (&i, row) in &indexed {
        let role = match row["role"].as_str() {
            Some("Button" | "SplitButton" | "PushButton") => "button",
            Some("MenuItem") => "menu_item",
            _ => continue,
        };
        if row["enabled"].as_bool() != Some(true)
            || [
                "is_offscreen",
                "offscreen",
                "is_password",
                "in_web_content",
                "unlabelled",
            ]
            .iter()
            .any(|key| row[*key].as_bool() == Some(true))
            || !row["actions"]
                .as_array()
                .is_some_and(|actions| actions.iter().any(|a| a.as_str() == Some("invoke")))
        {
            continue;
        }
        let Some(label) = row["label"].as_str().and_then(normalized) else {
            continue;
        };
        if !safe_label(&label) || row["value"].as_str() == row["label"].as_str() {
            continue;
        }
        let expected = format!("{snapshot}:{i}");
        if row["element_token"].as_str() != Some(&expected) {
            continue;
        }
        let Some(bounds) = rect(&row["frame"]).filter(|&r| inside(r, window_bounds)) else {
            continue;
        };
        let mut parent = row["parent_index"].as_u64();
        let mut resolved_ancestors = 0;
        let mut unsafe_ancestor = false;
        while let Some(index) = parent {
            let Some(ancestor) = indexed.get(&index) else {
                unsafe_ancestor = true;
                break;
            };
            resolved_ancestors += 1;
            if index == i
                || resolved_ancestors > 24
                || ancestor["role"].as_str() == Some("TitleBar")
                || ["is_password", "in_web_content", "offscreen", "is_offscreen"]
                    .iter()
                    .any(|key| ancestor[*key].as_bool() == Some(true))
            {
                unsafe_ancestor = true;
                break;
            }
            parent = ancestor["parent_index"].as_u64();
        }
        if unsafe_ancestor {
            continue;
        }
        let id = format!("ax:{role}:{}", label.replace(' ', "-"));
        let automation_id = row["automation_id"]
            .as_str()
            .filter(|id| id.len() <= 120)
            .map(str::to_owned);
        let item = Candidate {
            id: id.clone(),
            label,
            role,
            token: expected,
            automation_id,
            bounds,
        };
        if candidates.insert(id, item).is_some() || candidates.len() > MAX_CANDIDATES {
            return None;
        }
    }
    Some(Observation {
        snapshot: snapshot.into(),
        revision,
        window_bounds,
        candidates,
    })
}

fn systemone_endpoint(raw: &str) -> Result<Url, CuaError> {
    let mut endpoint = Url::parse(raw).map_err(|_| CuaError::Config)?;
    if !matches!(endpoint.scheme(), "http" | "https")
        || !endpoint.username().is_empty()
        || endpoint.password().is_some()
        || endpoint.query().is_some()
        || endpoint.fragment().is_some()
    {
        return Err(CuaError::Config);
    }
    match endpoint.host() {
        Some(Host::Ipv4(ip)) if ip.is_loopback() => {}
        Some(Host::Ipv6(ip)) if ip.is_loopback() => {}
        Some(Host::Domain("localhost")) => endpoint
            .set_host(Some("127.0.0.1"))
            .map_err(|_| CuaError::Config)?,
        _ => return Err(CuaError::Config),
    }
    let path = endpoint.path().trim_end_matches('/');
    let path = if path.ends_with("/v1/systemone") {
        path.to_owned()
    } else if path.ends_with("/v1") {
        format!("{path}/systemone")
    } else {
        format!("{path}/v1/systemone")
    };
    endpoint.set_path(&path);
    Ok(endpoint)
}

fn decision_request(model: &str, goal: &str, obs: &Observation) -> Value {
    let candidates: Vec<_> = obs.candidates.values().map(|c| json!({
        "id":c.id,"description":format!("Click the native {} labelled '{}'",c.role,c.label),"source":"ax"
    })).chain([json!({"id":"reobserve","description":"Observation is stale or incomplete","source":"ax"}),
               json!({"id":"abstain","description":"No exact eligible control","source":"ax"})]).collect();
    let criteria: BTreeMap<_, _> = candidates
        .iter()
        .filter_map(|c| Some((c["id"].as_str()?, c["description"].as_str()?)))
        .collect();
    let elements: Vec<_> = obs
        .candidates
        .values()
        .map(|c| json!({"label":c.label,"role":c.role}))
        .collect();
    json!({"model":model,"state":{
        "schema":"cua.jev_choice_request_v2", "goal":goal,"capture_id":obs.snapshot,
        "regions":[],"history":[],"elements":elements,"candidates":candidates,
    },"questions":{"candidate":{"type":"choice", "criteria":criteria,
        "instructions":"Choose only the exact native control requested in the goal; otherwise choose abstain."}}})
}

fn selected<'a>(reply: &Value, obs: &'a Observation, goal: &str) -> Option<&'a Candidate> {
    let answer = &reply["answers"]["candidate"];
    if answer["type"].as_str()? != "choice" {
        return None;
    }
    let selected = answer["choice"].as_str()?;
    let choice = obs.candidates.get(selected)?;
    if choice.label != goal {
        return None;
    } // A model score never overrides the exact intent.
    let probs = answer["probabilities"].as_object()?;
    if probs.len() != obs.candidates.len() + 2 {
        return None;
    }
    let mut mass = 0.0;
    let mut second = 0.0_f64;
    for id in obs
        .candidates
        .keys()
        .map(String::as_str)
        .chain(["reobserve", "abstain"])
    {
        let p = probs.get(id)?.as_f64()?;
        if !unit_probability(p) {
            return None;
        }
        mass += p;
        if id != selected {
            second = second.max(p);
        }
    }
    let p = probs[selected].as_f64()?;
    clear_choice(p, second, mass).then_some(choice)
}

fn unit_probability(p: f64) -> bool {
    p.is_finite() && (0.0..=1.0).contains(&p)
}

fn clear_choice(p: f64, second: f64, mass: f64) -> bool {
    (mass - 1.0).abs() <= 0.03 && p >= 0.70 && p - second >= 0.15
}

fn decision_client() -> reqwest::ClientBuilder {
    reqwest::Client::builder()
        .no_proxy()
        .timeout(TIMEOUT)
        .redirect(reqwest::redirect::Policy::none())
}

fn loopback_request(
    client: &reqwest::Client,
    endpoint: Url,
    model: &str,
    goal: &str,
    obs: &Observation,
) -> reqwest::RequestBuilder {
    client
        .post(endpoint)
        .json(&decision_request(model, goal, obs))
}

async fn decision_body(mut res: reqwest::Response) -> Result<Vec<u8>, CuaError> {
    if !res.status().is_success()
        || res
            .content_length()
            .is_some_and(|n| n > MAX_DECISION_BYTES as u64)
    {
        return Err(CuaError::Decision);
    }
    let mut bytes = Vec::new();
    while let Some(chunk) = res.chunk().await.map_err(|_| CuaError::Decision)? {
        if chunk.len() > MAX_DECISION_BYTES.saturating_sub(bytes.len()) {
            return Err(CuaError::Decision);
        }
        bytes.extend_from_slice(&chunk);
    }
    Ok(bytes)
}

#[derive(Debug, PartialEq, Eq)]
enum Provider {
    Loopback,
    TypeSafe,
}

impl Provider {
    fn parse(value: Option<&OsStr>) -> Result<Self, CuaError> {
        match value {
            None => Ok(Self::Loopback),
            Some(value) if value == OsStr::new("loopback") => Ok(Self::Loopback),
            Some(value) if value == OsStr::new("typesafe") => Ok(Self::TypeSafe),
            _ => Err(CuaError::Config),
        }
    }
}

enum Chooser<'a> {
    Loopback { endpoint: Url, model: &'a str },
    TypeSafe(typesafe::TypeSafe),
}

impl<'a> Chooser<'a> {
    fn loopback(endpoint: &str, model: &'a str) -> Result<Self, CuaError> {
        if model.is_empty() || model.len() > 128 || model.chars().any(char::is_control) {
            return Err(CuaError::Config);
        }
        Ok(Self::Loopback {
            endpoint: systemone_endpoint(endpoint)?,
            model,
        })
    }

    async fn choose<'obs>(
        self,
        obs: &'obs Observation,
        query: &str,
    ) -> Result<Option<&'obs Candidate>, CuaError> {
        let Some(exact) = exact_candidate(obs, query) else {
            return Ok(None);
        };
        match self {
            Self::Loopback { endpoint, model } => {
                let client = decision_client().build().map_err(|_| CuaError::Decision)?;
                let res = loopback_request(&client, endpoint, model, query, obs)
                    .send()
                    .await
                    .map_err(|_| CuaError::Decision)?;
                let reply = serde_json::from_slice(&decision_body(res).await?)
                    .map_err(|_| CuaError::Decision)?;
                Ok(selected(&reply, obs, query))
            }
            Self::TypeSafe(hosted) => Ok(hosted
                .choose(&exact.label, exact.role)
                .await?
                .then_some(exact)),
        }
    }
}

fn exact_candidate<'a>(obs: &'a Observation, query: &str) -> Option<&'a Candidate> {
    let mut matches = obs.candidates.values().filter(|c| c.label == query);
    let exact = matches.next()?;
    matches.next().is_none().then_some(exact)
}

pub struct PreparedClick {
    mcp: Mcp,
    pid: u32,
    window: u64,
    initial: Observation,
    candidate: Candidate,
}

pub async fn prepare_click(
    pid: u32,
    window: u64,
    query: &str,
) -> Result<Option<PreparedClick>, CuaError> {
    let provider = Provider::parse(std::env::var_os("RUSTDIVE_JEV_PROVIDER").as_deref())?;
    let Some(driver) = std::env::var_os("RUSTDIVE_CUA_DRIVER") else {
        return Ok(None);
    };
    let Some(query) = query_label(query) else {
        return Ok(None);
    };
    let driver = Path::new(&driver);
    match provider {
        Provider::Loopback => {
            let Ok(endpoint) = std::env::var("RUSTDIVE_JEV_ENDPOINT") else {
                return Ok(None);
            };
            let model = std::env::var("RUSTDIVE_JEV_MODEL").unwrap_or_else(|_| "kev".into());
            let chooser = Chooser::loopback(&endpoint, &model)?;
            prepare_click_with(driver, chooser, pid, window, &query).await
        }
        Provider::TypeSafe => {
            let chooser = Chooser::TypeSafe(typesafe::TypeSafe::from_env()?);
            prepare_click_with(driver, chooser, pid, window, &query).await
        }
    }
}

#[cfg(test)]
async fn prepare_click_at(
    driver: &Path,
    endpoint: &str,
    model: &str,
    pid: u32,
    window: u64,
    query: &str,
) -> Result<Option<PreparedClick>, CuaError> {
    let chooser = Chooser::loopback(endpoint, model)?;
    prepare_click_with(driver, chooser, pid, window, query).await
}

async fn prepare_click_with(
    driver: &Path,
    chooser: Chooser<'_>,
    pid: u32,
    window: u64,
    query: &str,
) -> Result<Option<PreparedClick>, CuaError> {
    let mut mcp = Mcp::start(driver).await?;
    let initial = mcp.observe(pid, window).await?;
    let Some(candidate) = chooser.choose(&initial, query).await?.cloned() else {
        return Ok(None);
    };
    Ok(Some(PreparedClick {
        mcp,
        pid,
        window,
        initial,
        candidate,
    }))
}

impl PreparedClick {
    pub fn bounds(&self) -> Bounds {
        self.candidate.bounds
    }

    pub fn point(&self) -> (i32, i32) {
        let (x, y, w, h) = self.bounds();
        (x + (w / 2) as i32, y + (h / 2) as i32)
    }

    pub async fn refresh(mut self) -> Result<DispatchReady, CuaError> {
        let fresh = self.mcp.observe(self.pid, self.window).await?;
        if fresh.revision != self.initial.revision
            || fresh.window_bounds != self.initial.window_bounds
        {
            return Err(CuaError::Stale);
        }
        let exact = fresh
            .candidates
            .get(&self.candidate.id)
            .filter(|now| self.candidate.same_control(now))
            .ok_or(CuaError::Stale)?;
        // The new snapshot replaces tokens: only rebind to the identical
        // originally selected control, never to a different action or index.
        Ok(DispatchReady {
            mcp: self.mcp,
            pid: self.pid,
            window: self.window,
            snapshot: fresh.snapshot,
            revision: fresh.revision,
            token: exact.token.clone(),
        })
    }
}

pub struct DispatchReady {
    mcp: Mcp,
    pid: u32,
    window: u64,
    snapshot: String,
    revision: u64,
    token: String,
}

impl DispatchReady {
    pub async fn execute(mut self) -> Result<(), CuaError> {
        let receipt = self
            .mcp
            .tool(
                "click",
                json!({
                    "pid":self.pid, "element_token":self.token, "ui_tree_revision":self.revision,
                    "button":"left", "count":1, "delivery_mode":"background"
                }),
            )
            .await?;
        if receipt["error"].as_str().is_some()
            || receipt["ok"].as_bool() == Some(false)
            || receipt["success"].as_bool() == Some(false)
            || ["delivery", "delivery_mode"]
                .iter()
                .any(|k| receipt[*k].as_str() == Some("foreground"))
        {
            return Err(CuaError::Driver);
        }
        let after = self.mcp.observe(self.pid, self.window).await?;
        if after.snapshot == self.snapshot {
            return Err(CuaError::Driver);
        }
        // The owner will capture a separate independent postcondition.
        Ok(())
    }
}

#[cfg(test)]
mod windows_smoke;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn driver_is_text_only_and_explicitly_disables_telemetry() {
        let process = driver_command(Path::new("cua-driver.exe"));
        let command = process.as_std();
        assert_eq!(
            command.get_args().collect::<Vec<_>>(),
            ["mcp", "--legacy-mcp", "--direct", "--text-only"]
        );
        let environment: BTreeMap<_, _> = command.get_envs().collect();
        assert_eq!(
            environment.get(std::ffi::OsStr::new("DO_NOT_TRACK")),
            Some(&Some(std::ffi::OsStr::new("1")))
        );
        assert!(!environment.contains_key(std::ffi::OsStr::new("OPENAI_API_KEY")));
        assert!(!environment.contains_key(std::ffi::OsStr::new("TYPESAFE_API_KEY")));
        assert!(!environment.contains_key(std::ffi::OsStr::new("HTTPS_PROXY")));
    }

    fn state() -> Value {
        json!({"pid":7,"window_id":11,"snapshot_id":"s00000001","ui_tree_revision":2,
        "returned_element_count":2,"elements_complete":true,"truncated":false,
        "window_bounds":{"x":0,"y":0,"width":500,"height":500},"elements":[
          {"element_index":0,"element_token":"s00000001:0","role":"Button","enabled":true,"label":"Zoom in","actions":["invoke"],"frame":{"x":20,"y":30,"w":40,"h":20}},
          {"element_index":1,"element_token":"s00000001:1","role":"Button","enabled":true,"label":"Zoom out","actions":["invoke"],"frame":{"x":90,"y":30,"w":40,"h":20}}
        ]})
    }
    fn reply(id: &str) -> Value {
        json!({"answers":{"candidate":{"type":"choice","choice":id,"probabilities":{
            "ax:button:zoom-in":0.88,"ax:button:zoom-out":0.04,"reobserve":0.04,"abstain":0.04}}}})
    }

    #[test]
    fn hosted_provider_requires_exact_opt_in() {
        assert_eq!(Provider::parse(None).unwrap(), Provider::Loopback);
        assert_eq!(
            Provider::parse(Some(OsStr::new("loopback"))).unwrap(),
            Provider::Loopback
        );
        assert_eq!(
            Provider::parse(Some(OsStr::new("typesafe"))).unwrap(),
            Provider::TypeSafe
        );
        for invalid in ["", "TypeSafe", " typesafe", "hosted"] {
            assert!(matches!(
                Provider::parse(Some(OsStr::new(invalid))),
                Err(CuaError::Config)
            ));
        }
    }

    #[test]
    fn exact_eligible_control_is_required_before_a_decision_request() {
        let query = query_label("The Zoom In button").unwrap();
        let mut fixture = state();
        let obs = parse_observation(&fixture, 7, 11).unwrap();
        assert_eq!(exact_candidate(&obs, &query).unwrap().role, "button");
        assert!(exact_candidate(&obs, "reset zoom").is_none());

        fixture["elements"][1]["label"] = json!("Zoom in");
        fixture["elements"][1]["role"] = json!("MenuItem");
        let obs = parse_observation(&fixture, 7, 11).unwrap();
        assert_eq!(obs.candidates.len(), 2);
        assert!(exact_candidate(&obs, &query).is_none());

        fixture["elements"][0]["in_web_content"] = json!(true);
        fixture["elements"][1]["enabled"] = json!(false);
        let obs = parse_observation(&fixture, 7, 11).unwrap();
        assert!(obs.candidates.is_empty());
        assert!(exact_candidate(&obs, &query).is_none());
    }

    #[tokio::test]
    async fn built_loopback_request_has_no_authorization() {
        let obs = parse_observation(&state(), 7, 11).unwrap();
        let client = decision_client().build().unwrap();
        let endpoint = systemone_endpoint("http://localhost:8009/v1").unwrap();
        let request = loopback_request(&client, endpoint, "kev", "zoom in", &obs)
            .build()
            .unwrap();
        assert_eq!(request.url().as_str(), "http://127.0.0.1:8009/v1/systemone");
        assert!(
            !request
                .headers()
                .contains_key(reqwest::header::AUTHORIZATION)
        );
    }

    #[test]
    fn bounded_response_cannot_override_exact_task() {
        let obs = parse_observation(&state(), 7, 11).unwrap();
        assert_eq!(
            selected(&reply("ax:button:zoom-in"), &obs, "zoom in")
                .unwrap()
                .bounds,
            (20, 30, 40, 20)
        );
        assert!(selected(&reply("ax:button:zoom-in"), &obs, "zoom out").is_none());
        assert!(selected(&reply("raw click x=5"), &obs, "zoom in").is_none());
        assert!(selected(&reply("abstain"), &obs, "zoom in").is_none());
        let mut low = reply("ax:button:zoom-in");
        low["answers"]["candidate"]["probabilities"]["ax:button:zoom-in"] = json!(0.51);
        low["answers"]["candidate"]["probabilities"]["ax:button:zoom-out"] = json!(0.41);
        assert!(selected(&low, &obs, "zoom in").is_none());
    }
    #[test]
    fn wrong_window_stale_token_hidden_duplicate_and_exit_get_no_candidate() {
        assert!(parse_observation(&state(), 7, 13).is_none());
        let mut s = state();
        s["elements"][0]["element_token"] = json!("s00000002:0");
        s["elements"][1]["label"] = json!("Delete all");
        assert!(parse_observation(&s, 7, 11).unwrap().candidates.is_empty());
        let mut s = state();
        s["elements"][0]["is_offscreen"] = json!(true);
        assert_eq!(parse_observation(&s, 7, 11).unwrap().candidates.len(), 1);
        let mut s = state();
        s["elements"][0]["label"] = json!("Zoom out");
        assert!(parse_observation(&s, 7, 11).is_none());
        assert!(query_label("submit").is_none());
    }
    #[test]
    fn model_adapter_is_loopback_and_receives_no_action_or_geometry() {
        assert_eq!(
            systemone_endpoint("http://localhost:8009/v1")
                .unwrap()
                .as_str(),
            "http://127.0.0.1:8009/v1/systemone"
        );
        for url in [
            "https://api.typesafe.ai",
            "http://localhost.example.com",
            "http://user@127.0.0.1",
            "http://127.0.0.1?secret=1",
        ] {
            assert!(systemone_endpoint(url).is_err());
        }
        let req = decision_request(
            "fixture",
            "zoom in",
            &parse_observation(&state(), 7, 11).unwrap(),
        );
        let wire = req.to_string();
        assert!(!wire.contains("element_token"));
        assert!(!wire.contains("window_bounds"));
        assert!(!wire.contains("desktop_act"));
        assert!(!wire.contains("screenshot"));
        assert_eq!(
            req["questions"]["candidate"]["criteria"]
                .as_object()
                .unwrap()
                .len(),
            4
        );
    }
}
