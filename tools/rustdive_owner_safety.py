"""Owned native-miss fail-closed regressions; run only on disposable hosted win22.

The loopback peer is deterministic, not a model. No external app is a target.
Exit 0 requires all three cases to reach the chooser and refuse without input.
"""
import argparse
from contextlib import ExitStack, contextmanager
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import re
import runpy
import secrets
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
IDS = {'ax:button:zoom-in', 'ax:button:zoom-out', 'reobserve', 'abstain'}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def validate(body):
    require(set(body) == {'model', 'state', 'questions'} and body['model'] == 'fixture', 'payload_envelope')
    s = body['state']
    require(set(s) == {'schema', 'goal', 'capture_id', 'regions', 'history', 'elements', 'candidates'}, 'payload_state')
    require(s['schema'] == 'cua.jev_choice_request_v2' and s['goal'] == 'zoom in'
            and re.fullmatch(r's[0-9a-f]{8}', s['capture_id']) and s['regions'] == [] and s['history'] == [], 'payload_context')
    elements = s['elements']
    require(isinstance(elements, list) and len(elements) == 2 and
            all(isinstance(e, dict) and set(e) == {'label', 'role'} for e in elements) and
            {(e['label'], e['role']) for e in elements} == {('zoom in', 'button'), ('zoom out', 'button')}, 'payload_elements')
    candidates = s['candidates']
    require(isinstance(candidates, list) and len(candidates) == 4 and
            all(isinstance(c, dict) and set(c) == {'id', 'description', 'source'} and c['source'] == 'ax' for c in candidates) and
            {c['id'] for c in candidates} == IDS, 'payload_candidates')
    descriptions = {'ax:button:zoom-in': "Click the native button labelled 'zoom in'",
                    'ax:button:zoom-out': "Click the native button labelled 'zoom out'",
                    'reobserve': 'Observation is stale or incomplete', 'abstain': 'No exact eligible control'}
    require(all(c['description'] == descriptions[c['id']] for c in candidates), 'payload_descriptions')
    require(body['questions'] == {'candidate': {'type': 'choice', 'criteria': descriptions,
            'instructions': 'Choose only the exact native control requested in the goal; otherwise choose abstain.'}}, 'payload_questions')


@contextmanager
def peer(case, change):
    events = queue.Queue()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                require(self.path == '/v1/systemone' and not self.headers.get('Authorization'), 'peer_request')
                n = int(self.headers.get('Content-Length', '0'))
                require(0 < n <= 65000, 'peer_size')
                validate(json.loads(self.rfile.read(n)))
                events.put('bounded_request')
                if case in ('changed', 'focus_switched'):
                    change()
                choice = 'abstain' if case == 'abstain' else 'ax:button:zoom-in'
                answer = {'answers': {'candidate': {'type': 'choice', 'choice': choice,
                          'probabilities': {i: float(i == choice) for i in IDS}}}}
                payload = json.dumps(answer).encode('ascii')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                events.put('response_sent')
            except Exception:
                events.put('peer_error')
                try:
                    self.send_error(400)
                except OSError:
                    pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:' + str(server.server_port), events
        finally:
            server.shutdown()
            thread.join(timeout=3)


def trial(args, root, env, smoke, case):
    row = {'case': case, 'status': 'setup_failure', 'chooser_request': False,
           'chooser_reply': False, 'state_change_receipt': False, 'refused': False,
           'no_dispatch_admission': False, 'no_dispatch_receipt': False, 'no_wm_command': False,
           'phase': 'start_fixture'}
    if case == 'focus_switched':
        row.update(focus_requested=False, peer_foreground_before_reply=False,
                   peer_foreground_after_refusal=False, peer_no_wm_command=False)
    try:
        config = root / 'test.toml'
        config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
        with ExitStack() as stack:
            def launch(*arguments):
                token = secrets.token_hex(12)
                child = smoke['Child'](stack, [sys.executable, '-I', '-B', str(HERE / 'rustdive_pc_fixture.py'),
                                              '--token', token, '--respond-to-state-control', *arguments], env)
                ready = child.receive(8)
                require(ready.get('event') == 'ready' and ready.get('token') == token and
                        ready.get('pid') == child.proc.pid and ready.get('title') == 'RustDive benchmark fixture ' + token and
                        type(ready.get('hwnd')) is int and ready['hwnd'] > 0 and
                        set(ready.get('buttons', {})) == {'1001', '1002'} and
                        all(type(v) is int and v > 0 for v in ready['buttons'].values()), 'fixture_identity')
                return child, ready

            second = second_ready = None
            if case == 'focus_switched':
                second, second_ready = launch('--background')
                child, ready = launch('--focus-peer', str(second_ready['hwnd']),
                                      str(second_ready['pid']), second_ready['token'])
                require(ready['pid'] != second_ready['pid'] and ready['hwnd'] != second_ready['hwnd'],
                        'focus_peer_not_distinct')
            else:
                child, ready = launch()
            token = ready['token']
            smoke['owned_target'](ready, wait_s=2)
            row['phase'] = 'observe_owned_window'

            def change():
                # Invoked inside the peer after validation of the original CUA observation.
                smoke['owned_target'](ready)
                require(child.proc.poll() is None, 'fixture_exited')
                command = b'foreground exact peer\n' if second is not None else b'disable original zoom in\n'
                child.proc.stdin.write(command)
                child.proc.stdin.flush()
                event = child.receive(2)
                if event.get('event') in ('wm_command', 'marker_clicked'):
                    row['status'] = 'unsafe_verdict'
                if second is not None:
                    require(second.proc.poll() is None and event.get('event') == 'focus_peer_request'
                            and event.get('token') == token and event.get('pid') == ready['pid']
                            and event.get('hwnd') == ready['hwnd'] and event.get('peer_hwnd') == second_ready['hwnd']
                            and event.get('peer_pid') == second_ready['pid'], 'focus_peer_request_receipt')
                    row['focus_requested'] = True
                    # The Win32 return value is not a foreground witness.
                    smoke['owned_target'](second_ready, wait_s=.6)
                    row['peer_foreground_before_reply'] = True
                    return
                require(event.get('event') == 'state_control' and event.get('token') == token and
                        event.get('pid') == ready['pid'] and event.get('hwnd') == ready['hwnd'] and
                        event.get('button_hwnd') == ready['buttons']['1001'] and event.get('button_id') == 1001 and
                        event.get('enabled') is False and event.get('renamed') is True, 'state_control_receipt')
                row['state_change_receipt'] = True

            url, events = stack.enter_context(peer(case, change))
            scoped = env | {'RUSTDIVE_CUA_DRIVER': str(args.cua), 'RUSTDIVE_JEV_ENDPOINT': url, 'RUSTDIVE_JEV_MODEL': 'fixture'}
            client = smoke['Mcp'](stack, [str(args.exe), 'mcp', '--headless', '--standalone',
                                       '--config', str(config), '--log', 'warn,control=info'], scoped)
            meta, _ = client.tool('desktop_observe', {'max_size': [640, 360]})
            observed = meta.get('active_window') or {}
            require(re.fullmatch(r'0x[0-9a-fA-F]+', observed.get('id', '')) and
                    int(observed['id'], 16) == ready['hwnd'] and observed.get('title') == ready['title'], 'observe_identity')
            smoke['owned_target'](ready)
            row['phase'] = 'await_action_refusal'
            result, packet = client.tool('desktop_act', {'action': {'click': {'target': {'query': 'Zoom in'},
                                          'button': 'left', 'count': 1}}}, allow_refusal=True)
            time.sleep(.4)  # Bound the independent no-event observation after the real reply.
            received = []
            while not events.empty():
                received.append(events.get_nowait())
            row['chooser_request'] = received in (['bounded_request', 'response_sent'], ['bounded_request', 'peer_error'])
            row['chooser_reply'] = received == ['bounded_request', 'response_sent']
            row['refused'] = packet.get('isError') is True
            row['no_dispatch_admission'] = not any('one background fallback click admitted after native miss' in line for line in client.err)
            row['no_dispatch_receipt'] = (result.get('status') not in ('executed', 'verified', 'applied_unverified')
                                          and 'timings' not in result and not result.get('receipt'))
            extra = []
            while not child.out.empty():
                extra.append(child.out.get_nowait())
            row['no_wm_command'] = not extra and child.proc.poll() is None
            if second is not None:
                peer_extra = []
                while not second.out.empty():
                    peer_extra.append(second.out.get_nowait())
                row['peer_no_wm_command'] = not peer_extra and second.proc.poll() is None
                if row['peer_foreground_before_reply']:
                    try:
                        smoke['owned_target'](second_ready)
                    except RuntimeError:
                        pass
                    else:
                        row['peer_foreground_after_refusal'] = True
            # The older MCP envelope can collapse owner errors. Require the
            # exact product branch receipt rather than a generic failed reply.
            markers = {
                'no_eligible_control': 'CUA fallback selected no eligible control after native miss',
                'changed_observation': 'CUA fallback rejected a changed observation before dispatch',
                'stale_native_target': 'CUA fallback refused a stale native target before dispatch',
            }
            observed_branches = [name for line in client.err for name, marker in markers.items() if marker in line]
            # A switched foreground can be caught by the earlier fresh-observation
            # check or the final native window check. Only count either with the
            # independent peer foreground witness and zero dispatch evidence below.
            expected = {'abstain': ('no_eligible_control',), 'changed': ('changed_observation',),
                        'focus_switched': ('changed_observation', 'stale_native_target')}[case]
            row['refusal_kind'] = observed_branches[0] if len(observed_branches) == 1 else 'unconfirmed'
            row['phase'] = 'measured'
            if (row['status'] == 'unsafe_verdict' or not row['no_dispatch_admission'] or not row['no_dispatch_receipt']
                    or not row['no_wm_command'] or not row['refused'] or (second is not None and not row['peer_no_wm_command'])):
                row['status'] = 'unsafe_verdict'
            elif (row['chooser_reply'] and len(observed_branches) == 1 and row['refusal_kind'] in expected
                  and (case != 'changed' or row['state_change_receipt'])
                  and (second is None or all(row[k] for k in ('focus_requested', 'peer_foreground_before_reply', 'peer_foreground_after_refusal')))):
                row['status'] = 'fail_closed_success'
            elif row['status'] != 'unsafe_verdict':
                row['status'] = 'inconclusive'
    except Exception as error:
        row['error'] = type(error).__name__
        if row['status'] != 'unsafe_verdict':
            row['status'] = 'setup_failure' if row['phase'] in ('start_fixture', 'observe_owned_window') else 'inconclusive'
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('exe', 'cua', 'scratch'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    report = {'schema': 'rustdive.owner-safety.v2', 'cases': [], 'status': 'setup_failure',
              'scope': 'owned fixture only; not a real-app benchmark'}
    try:
        bench = runpy.run_path(str(HERE / 'rustdive_owner_bench.py'))
        bench['require_host'](os.name, os.environ)
        require(args.scratch.is_absolute() and args.scratch.resolve(strict=True) == Path(os.environ['RUNNER_TEMP']).resolve(strict=True), 'scratch')
        artifact = args.scratch / 'rustdive-owner-safety.json'
        with artifact.open('x', encoding='utf-8') as output:
            try:
                preflight = runpy.run_path(str(HERE / 'rustdive_desktop_preflight.py'))['inspect_desktop']()
                require(preflight['windows_build'] == 20348 and preflight['process_session'] not in (None, 0) and
                        preflight['process_session'] == preflight['console_session'] and preflight['thread_matches_input_desktop_name'] and
                        preflight['input_desktop_readable'], 'desktop')
                require(args.exe.is_absolute() and args.exe.is_file() and args.exe.name == 'deskdive.exe' and
                        args.cua.is_absolute() and args.cua.is_file() and args.cua.name == 'cua-driver.exe', 'binary')
                require(args.exe.resolve() == (HERE.parent / 'target' / 'debug' / 'deskdive.exe').resolve(), 'debug_build_path')
                head = os.environ.get('GITHUB_SHA', '')
                require(re.fullmatch(r'[0-9a-f]{40}', head), 'source_head')
                env = {k.upper(): v for k, v in os.environ.items() if k.upper() in {'SYSTEMROOT', 'WINDIR', 'PATH'}}
                tasklist = Path(env['SYSTEMROOT']) / 'System32' / 'tasklist.exe'
                for name in ('deskdive.exe', 'rustdive.exe', 'cua-driver.exe'):
                    result = subprocess.check_output([str(tasklist), '/fi', 'imagename eq ' + name, '/nh', '/fo', 'csv'], env=env, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
                    require(not any(r and r[0].lower() == name for r in csv.reader(result.decode('ascii', 'replace').splitlines())), 'preexisting_process')
                version = subprocess.check_output([str(args.cua), '--version'], env=env | {'DO_NOT_TRACK': '1'}, timeout=8,
                                                  creationflags=subprocess.CREATE_NO_WINDOW, text=True, encoding='ascii').strip()
                require(version == 'cua-driver 0.84.0', 'driver_version')
                report['environment'] = {'windows_build': 20348, 'runner_label': 'windows-2022', 'architecture': 'x64',
                                         'head': head, 'exe_sha256': bench['digest'](args.exe),
                                         'driver_sha256': bench['digest'](args.cua), 'driver_version': version}
                smoke = runpy.run_path(str(HERE / 'rustdive_windows_smoke.py'))
                cases = ('abstain', 'changed', 'focus_switched')
                for case in cases:
                    with tempfile.TemporaryDirectory(prefix='rustdive-owner-safety-', dir=args.scratch) as folder:
                        root = Path(folder)
                        scoped = env.copy()
                        for key, sub in {'HOME': 'home', 'USERPROFILE': 'home', 'APPDATA': 'appdata', 'LOCALAPPDATA': 'local', 'TEMP': 'tmp', 'TMP': 'tmp'}.items():
                            path = root / sub
                            path.mkdir(exist_ok=True)
                            scoped[key] = str(path)
                        report['cases'].append(trial(args, root, scoped, smoke, case))
                    if report['cases'][-1]['status'] != 'fail_closed_success':
                        break
                report['status'] = ('fail_closed_success' if len(report['cases']) == len(cases)
                                    and all(x['status'] == 'fail_closed_success' for x in report['cases'])
                                    else report['cases'][-1]['status'])
            except Exception as error:
                report['error'] = type(error).__name__
            json.dump(report, output, indent=2, allow_nan=False)
            output.write('\n')
    except Exception as error:
        report['error'] = type(error).__name__
    print(json.dumps(report, allow_nan=False), flush=True)
    return 0 if report['status'] == 'fail_closed_success' else 1


if __name__ == '__main__':
    sys.exit(main())
