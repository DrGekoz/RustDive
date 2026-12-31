//! Actual CUA Driver and Win32 controls with a loopback protocol fixture.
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
