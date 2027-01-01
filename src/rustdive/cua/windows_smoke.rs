//! Actual CUA Driver and owned Win32 controls with loopback and opt-in hosted choosers.
//! No native owner routing is under test here, and no foreground input occurs.
use super::*;
use std::time::Instant;
use tokio::net::TcpListener;

#[tokio::test]
#[ignore = "requires an interactive Windows desktop, vetted CUA Driver, and Python 3"]
async fn cua_owned_win32_button() {
    let python =
        std::env::var_os("RUSTDIVE_SMOKE_PYTHON").expect("absolute Python executable needed");
    let driver = std::env::var_os("RUSTDIVE_CUA_DRIVER").expect("vetted CUA Driver needed");
    assert!(Path::new(&python).is_absolute());
    let witness = Path::new(env!("CARGO_MANIFEST_DIR")).join("tools/rustdive_pc_fixture.py");
    let token = uuid::Uuid::new_v4().simple().to_string();
    let mut child = Command::new(python)
        .arg(witness)
        .args(["--token", &token, "--background"])
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .stdin(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .expect("owned GUI fixture");
    let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();
    let ready: Value = serde_json::from_str(
        &tokio::time::timeout(TIMEOUT, lines.next_line())
            .await
            .expect("fixture readiness timeout")
            .unwrap()
            .unwrap(),
    )
    .unwrap();
    assert_eq!(ready["event"], "ready");
    assert_eq!(ready["token"], token);
    let pid = child.id().unwrap();
    assert_eq!(ready["pid"], pid);
    let hwnd = ready["hwnd"].as_u64().filter(|&n| n != 0).unwrap();
    let target = ready["buttons"]["1001"]
        .as_u64()
        .filter(|&n| n != 0)
        .unwrap();
    let server = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", server.local_addr().unwrap());
    let chooser = tokio::spawn(async move {
        let (sender, _) = server.accept().await.unwrap();
        let mut socket = BufReader::new(sender);
        let mut buf = Vec::new();
        let mut length = None;
        assert!(socket.read_until(b'\n', &mut buf).await.unwrap() > 0);
        assert!(buf.starts_with(b"POST /v1/systemone HTTP/1.1"));
        for _ in 0..32 {
            buf.clear();
            assert!(socket.read_until(b'\n', &mut buf).await.unwrap() > 0);
            if buf == b"\r\n" {
                break;
            }
            let line = std::str::from_utf8(&buf).unwrap().to_ascii_lowercase();
            assert!(!line.starts_with("authorization:"));
            if let Some(n) = line.strip_prefix("content-length:") {
                length = Some(n.trim().parse::<usize>().unwrap());
            }
        }
        let length = length.filter(|&n| n <= 8_192).unwrap();
        buf.resize(length, 0);
        socket.read_exact(&mut buf).await.unwrap();
        let request: Value = serde_json::from_slice(&buf).unwrap();
        assert_eq!(request["state"]["schema"], "cua.jev_choice_request_v2");
        assert_eq!(request["state"]["goal"], "zoom in");
        assert_eq!(request["state"]["regions"], json!([]));
        assert_eq!(request["state"]["history"], json!([]));
        let elements = request["state"]["elements"].as_array().unwrap();
        assert_eq!(elements.len(), 2);
        assert!(
            elements
                .iter()
                .all(|e| e.as_object().is_some_and(|e| e.len() == 2
                    && e.contains_key("label")
                    && e.contains_key("role")))
        );
        let response = json!({"answers":{"candidate":{"type":"choice","choice":"ax:button:zoom-in","probabilities":{
            "ax:button:zoom-in":0.97,"ax:button:zoom-out":0.01,"reobserve":0.01,"abstain":0.01}}}}).to_string();
        let wire = format!(
            "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{response}",
            response.len()
        );
        socket.get_mut().write_all(wire.as_bytes()).await.unwrap();
    });
    let start = Instant::now();
    let click = prepare_click_at(Path::new(&driver), &url, "fixture", pid, hwnd, "zoom in")
        .await
        .expect("real driver and bounded fixture chooser")
        .expect("eligible owned control");
    let choice_ms = start.elapsed().as_secs_f64() * 1000.0;
    click
        .refresh()
        .await
        .expect("fresh isolated UIA target")
        .execute()
        .await
        .expect("real isolated UIA invoke");
    let done_ms = start.elapsed().as_secs_f64() * 1000.0;
    let effect: Value = serde_json::from_str(
        &tokio::time::timeout(TIMEOUT, lines.next_line())
            .await
            .expect("no independent Win32 effect")
            .unwrap()
            .unwrap(),
    )
    .unwrap();
    assert_eq!(effect["event"], "marker_clicked");
    assert_eq!(effect["token"], token);
    assert_eq!(effect["pid"], pid);
    assert_eq!(effect["hwnd"], hwnd);
    assert_eq!(effect["button_hwnd"], target);
    assert_eq!(effect["count"], 1);
    assert!(
        tokio::time::timeout(Duration::from_millis(350), lines.next_line())
            .await
            .is_err(),
        "unplanned fixture event or duplicated input"
    );
    chooser.await.unwrap();
    child.kill().await.unwrap();
    println!(
        "{}",
        json!({"case":"owned-cua-adapter", "choice_ms":choice_ms, "ms":done_ms,
        "model":"deterministic loopback protocol fixture", "observed_clicks":1})
    );
}

/// Opt in with RUSTDIVE_SMOKE_PYTHON, RUSTDIVE_CUA_DRIVER, and
/// RUSTDIVE_SMOKE_JEV_ENDPOINT. RUSTDIVE_SMOKE_JEV_MODEL defaults to
/// `kev-latest`; it is independent of the production model setting.
#[tokio::test]
#[ignore = "requires an interactive Windows desktop, vetted CUA Driver, Python 3, and a live loopback Jev endpoint"]
async fn cua_owned_win32_button_live_choice() {
    let python =
        std::env::var_os("RUSTDIVE_SMOKE_PYTHON").expect("absolute Python executable needed");
    let driver = std::env::var_os("RUSTDIVE_CUA_DRIVER").expect("vetted CUA Driver needed");
    let endpoint = std::env::var("RUSTDIVE_SMOKE_JEV_ENDPOINT")
        .expect("explicit live loopback Jev endpoint needed");
    let model =
        std::env::var("RUSTDIVE_SMOKE_JEV_MODEL").unwrap_or_else(|_| "kev-latest".to_owned());
    assert!(Path::new(&python).is_absolute());
    let witness = Path::new(env!("CARGO_MANIFEST_DIR")).join("tools/rustdive_pc_fixture.py");

    // A fresh, owned background fixture per choice; neither run focuses a window
    // or moves the cursor. The fixture emits marker_clicked for both controls.
    for (goal, control_id) in [("zoom in", 1001_u64), ("zoom out", 1002_u64)] {
        let token = uuid::Uuid::new_v4().simple().to_string();
        let mut child = Command::new(&python)
            .arg(&witness)
            .args(["--token", &token, "--background"])
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .stdin(Stdio::null())
            .kill_on_drop(true)
            .spawn()
            .expect("owned GUI fixture");
        let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();
        let ready: Value = serde_json::from_str(
            &tokio::time::timeout(TIMEOUT, lines.next_line())
                .await
                .expect("fixture readiness timeout")
                .expect("fixture readiness read failed")
                .expect("fixture exited before ready"),
        )
        .expect("fixture readiness JSON");
        assert_eq!(ready["event"], "ready");
        assert_eq!(ready["token"], token);
        let pid = child.id().expect("fixture PID");
        assert_eq!(ready["pid"], pid);
        let hwnd = ready["hwnd"]
            .as_u64()
            .filter(|&n| n != 0)
            .expect("parent HWND");
        let target = ready["buttons"][control_id.to_string()]
            .as_u64()
            .filter(|&n| n != 0)
            .expect("exact child HWND");

        // Starts before the driver's initial snapshot; the receipt clock stops
        // immediately after its independent WM_COMMAND line is read. It includes
        // snapshot, live selection, fresh observation, dispatch and read latency,
        // but not fixture startup or receipt validation. Post-dispatch observation
        // can overlap the read, but the timer does not wait for it to finish.
        let start = Instant::now();
        let click = prepare_click_at(Path::new(&driver), &endpoint, &model, pid, hwnd, goal)
            .await
            .expect("real CUA driver and live Jev boundary")
            .expect("live choice abstained, was uncertain, or no eligible control");
        let choice_ms = start.elapsed().as_secs_f64() * 1000.0;
        let (execution, receipt) = tokio::join!(
            async {
                click
                    .refresh()
                    .await
                    .expect("fresh identical UIA target")
                    .execute()
                    .await
            },
            async {
                let line = tokio::time::timeout(TIMEOUT, lines.next_line())
                    .await
                    .expect("no independent Win32 effect")
                    .expect("fixture receipt read failed")
                    .expect("fixture exited before receipt");
                let received = Instant::now();
                (line, received)
            }
        );
        execution.expect("background UIA execution and post-dispatch observation");
        let (line, received) = receipt;
        let effect: Value = serde_json::from_str(&line).expect("fixture receipt JSON");
        assert_eq!(effect["event"], "marker_clicked");
        assert_eq!(effect["token"], token);
        assert_eq!(effect["pid"], pid);
        assert_eq!(effect["hwnd"], hwnd);
        assert_eq!(effect["button_hwnd"], target);
        assert_eq!(effect["button_id"], control_id);
        assert_eq!(effect["count"], 1);
        assert!(
            tokio::time::timeout(Duration::from_millis(350), lines.next_line())
                .await
                .is_err(),
            "unplanned fixture event or duplicated input"
        );
        let receipt_ms = received.duration_since(start).as_secs_f64() * 1000.0;
        child.kill().await.expect("stop owned fixture");
        println!(
            "{}",
            json!({"case":"owned-cua-live-choice", "goal":goal, "model":model,
                "choice_ms":choice_ms, "receipt_ms":receipt_ms,
                "timing_edge":"before initial CUA observation to independent WM_COMMAND receipt read",
                "control_id":control_id, "observed_clicks":1})
        );
    }
}

fn hosted_smoke_focus() -> Option<(u64, u64)> {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GUITHREADINFO, GetForegroundWindow, GetGUIThreadInfo,
    };

    let mut info = GUITHREADINFO {
        cbSize: std::mem::size_of::<GUITHREADINFO>() as u32,
        ..Default::default()
    };
    // Read the foreground thread's active/focused windows without activating anything.
    unsafe {
        let foreground = GetForegroundWindow();
        if foreground.is_null()
            || GetGUIThreadInfo(0, &mut info) == 0
            || info.hwndActive != foreground
            || GetForegroundWindow() != foreground
        {
            return None;
        }
        Some((foreground as u64, info.hwndFocus as u64))
    }
}

fn hosted_smoke_button_bounds(
    pid: u32,
    hwnd: u64,
    button: u64,
    button_id: i32,
    nonce: &str,
) -> Option<Bounds> {
    use crate::desktop::win32::gdi::PhysicalPixels;
    use windows_sys::Win32::{
        Foundation::{HWND, RECT},
        UI::WindowsAndMessaging::{
            GA_ROOT, GetAncestor, GetClassNameW, GetDlgItem, GetParent, GetWindowRect,
            GetWindowThreadProcessId,
        },
    };

    let hwnd = usize::try_from(hwnd).ok()? as HWND;
    let button = usize::try_from(button).ok()? as HWND;
    let class = format!("RustDiveFixture_{nonce}");
    // UIA reports physical pixels. The synchronous guard restores thread DPI on return.
    let _dpi = PhysicalPixels::enter().ok()?;
    let mut parent_pid = 0;
    let mut button_pid = 0;
    let mut rect = RECT::default();
    unsafe {
        let parent_thread = GetWindowThreadProcessId(hwnd, &mut parent_pid);
        if parent_thread == 0
            || GetWindowThreadProcessId(button, &mut button_pid) != parent_thread
            || parent_pid != pid
            || button_pid != pid
            || GetAncestor(hwnd, GA_ROOT) != hwnd
            || GetDlgItem(hwnd, button_id) != button
            || GetParent(button) != hwnd
        {
            return None;
        }
        let mut name = [0; 128];
        for (handle, expected) in [(hwnd, class.as_str()), (button, "Button")] {
            let len = GetClassNameW(handle, name.as_mut_ptr(), name.len() as i32);
            if len <= 0
                || !name[..len as usize]
                    .iter()
                    .copied()
                    .eq(expected.encode_utf16())
            {
                return None;
            }
        }
        if GetWindowRect(button, &mut rect) == 0 {
            return None;
        }
    }
    let width = u32::try_from(rect.right.checked_sub(rect.left)?).ok()?;
    let height = u32::try_from(rect.bottom.checked_sub(rect.top)?).ok()?;
    (width != 0 && height != 0).then_some((rect.left, rect.top, width, height))
}

async fn assert_hosted_smoke_quiet(lines: &mut tokio::io::Lines<BufReader<ChildStdout>>) {
    assert!(
        tokio::time::timeout(Duration::from_millis(350), lines.next_line())
            .await
            .is_err(),
        "unexpected fixture event, duplicate input, or lost witness"
    );
}

#[tokio::test]
#[ignore = "manual only: hosted TypeSafe request (charges may apply) and owned background invoke"]
async fn cua_owned_win32_button_typesafe_choice() {
    use windows_sys::Win32::System::Threading::CREATE_NO_WINDOW;

    const GOAL: &str = "zoom in";
    const BUTTON_ID: i32 = 1001;
    assert!(
        matches!(std::env::var("RUSTDIVE_TYPESAFE_SMOKE").as_deref(), Ok("1")),
        "set RUSTDIVE_TYPESAFE_SMOKE=1 to run the manual hosted smoke"
    );
    assert!(
        matches!(
            std::env::var("RUSTDIVE_JEV_PROVIDER").as_deref(),
            Ok("typesafe")
        ),
        "set RUSTDIVE_JEV_PROVIDER=typesafe to opt in"
    );
    assert!(
        std::env::var_os("RUSTDIVE_JEV_ENDPOINT").is_none(),
        "unset the loopback endpoint so it cannot satisfy this smoke"
    );
    let python =
        std::env::var_os("RUSTDIVE_SMOKE_PYTHON").expect("absolute Python executable needed");
    let driver = std::env::var_os("RUSTDIVE_CUA_DRIVER").expect("vetted CUA Driver needed");
    assert!(Path::new(&python).is_absolute() && Path::new(&python).is_file());
    assert!(Path::new(&driver).is_absolute() && Path::new(&driver).is_file());

    let focus = hosted_smoke_focus().expect("no stable foreground in the interactive session");
    let witness = Path::new(env!("CARGO_MANIFEST_DIR")).join("tools/rustdive_pc_fixture.py");
    let nonce = uuid::Uuid::new_v4().simple().to_string();
    let mut command = Command::new(python);
    command
        .args(["-I", "-B"])
        .arg(witness)
        .args(["--token", &nonce, "--background"])
        .creation_flags(CREATE_NO_WINDOW)
        .env_clear()
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true);
    // Child-only allowlist: Python sees no API key or other provider settings.
    for name in ["SystemRoot", "WINDIR"] {
        if let Some(value) = std::env::var_os(name) {
            command.env(name, value);
        }
    }
    let mut child = command.spawn().expect("spawn owned background fixture");
    let pid = child.id().expect("spawned fixture PID");
    let mut lines = BufReader::new(child.stdout.take().expect("fixture stdout")).lines();
    let ready: Value = serde_json::from_str(
        &tokio::time::timeout(TIMEOUT, lines.next_line())
            .await
            .expect("fixture readiness timeout")
            .expect("fixture readiness read failed")
            .expect("fixture exited before ready"),
    )
    .expect("fixture readiness JSON");
    assert_eq!(ready["event"], "ready");
    assert_eq!(ready["token"], nonce);
    assert_eq!(ready["pid"], pid);
    let hwnd = ready["hwnd"]
        .as_u64()
        .filter(|&n| n != 0)
        .expect("fixture HWND");
    let button = ready["buttons"][BUTTON_ID.to_string()]
        .as_u64()
        .filter(|&n| n != 0 && n != hwnd)
        .expect("fixture zoom-in child HWND");

    let still_owned = || hosted_smoke_button_bounds(pid, hwnd, button, BUTTON_ID, &nonce);
    let background = || hosted_smoke_focus() == Some(focus) && focus.0 != hwnd && focus.1 != button;
    let prepared = async {
        if child
            .try_wait()
            .map_err(|_| "fixture liveness read failed")?
            .is_some()
            || !background()
            || still_owned().is_none()
        {
            return Err("fixture identity or unchanged background focus not proven");
        }
        // Drive the production provider selection with no local endpoint and no test responder.
        let click = prepare_click(pid, hwnd, GOAL)
            .await
            .map_err(|error| {
                eprintln!("TypeSafe preparation refused: {error}");
                "production TypeSafe preparation failed"
            })?
            .ok_or("production TypeSafe preparation refused")?;
        let bounds = click.bounds();
        if click.pid != pid
            || click.window != hwnd
            || click.candidate.label != GOAL
            || click.candidate.role != "button"
            || still_owned() != Some(bounds)
            || !background()
        {
            return Err("prepared UIA candidate does not match the owned Win32 button");
        }
        let dispatch = click
            .refresh()
            .await
            .map_err(|_| "fresh UIA target refused")?;
        Ok((dispatch, bounds))
    }
    .await;

    // Preparation and refresh are read-only, including the refusal path.
    assert_hosted_smoke_quiet(&mut lines).await;
    let (dispatch, bounds) = prepared.unwrap_or_else(|reason| panic!("{reason}; no invoke issued"));
    assert!(
        dispatch.pid == pid
            && dispatch.window == hwnd
            && child.try_wait().expect("fixture liveness").is_none()
            && still_owned() == Some(bounds)
            && background(),
        "fixture identity or focus changed after refresh; no invoke issued"
    );
    let execution = dispatch.execute().await;
    let focus_after_invoke = background();
    let effect: Value = serde_json::from_str(
        &tokio::time::timeout(TIMEOUT, lines.next_line())
            .await
            .expect("no independent WM_COMMAND after the single invoke attempt")
            .expect("fixture receipt read failed")
            .expect("fixture exited before receipt"),
    )
    .expect("fixture receipt JSON");
    assert_eq!(effect["event"], "marker_clicked");
    assert_eq!(effect["token"], nonce);
    assert_eq!(effect["pid"], pid);
    assert_eq!(effect["hwnd"], hwnd);
    assert_eq!(effect["button_hwnd"], button);
    assert_eq!(effect["button_id"], BUTTON_ID);
    assert_eq!(effect["count"], 1);
    assert_hosted_smoke_quiet(&mut lines).await;
    assert!(
        focus_after_invoke && background(),
        "foreground window or focused control changed"
    );
    assert!(
        execution.is_ok(),
        "driver did not confirm the single background invoke"
    );
    child.kill().await.expect("stop owned fixture");
    println!(
        "{}",
        json!({"scope":"synthetic-owned-win32-adapter", "provider":"typesafe", "model":"jev-latest",
            "goal":GOAL, "control_id":BUTTON_ID, "observed_clicks":effect["count"]})
    );
}
