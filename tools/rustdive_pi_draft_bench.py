#!/usr/bin/env python3
"""Benchmark real Pi CLI output -> RustDive literal draft, not desktop input.

Runs Pi and an owned llama.cpp peer offline, only on loopback, against fixed
synthetic Python diagnostics. A separate witness verifies the exact agent stdout
and user instruction received by the composer. Reports contain no raw logs/text.
Exit 0: all cases accepted and timed; 1: case failed; 2: fixture/setup failed.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import runpy
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import urllib.request
from uuid import uuid4


CASES = runpy.run_path(str(Path(__file__).with_name('rustdive_draft_bench.py')))['CASES']
CONTEXT = 8192
MAX_AGENT_TOKENS = 100
AGENT_PROMPT = ('Describe the exact Python exception class or missing option name that blocked this '
                'invocation. Copy the identifier verbatim, preserving capitalization and punctuation. '
                'Write a single short diagnostic sentence. Do not fix or execute anything.\n\n')
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
CHAT = '/v1/chat/completions'


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha_path(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def ms(start):
    return (time.perf_counter_ns() - start) / 1_000_000


def run(argv, cwd, env, timeout, *, input_bytes=None):
    spec = {'stdin': subprocess.DEVNULL} if input_bytes is None else {'input': input_bytes}
    started = time.perf_counter_ns()
    result = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, timeout=timeout,
                            creationflags=subprocess.CREATE_NO_WINDOW, **spec)
    return result, ms(started)


def no_tools(payload):
    return not any(payload.get(name) for name in ('tools', 'functions', 'tool_choice', 'function_call'))


def single_line(text):
    return isinstance(text, str) and bool(text.strip()) and len(text) <= 4096 and all(32 <= ord(x) <= 126 for x in text)


def redact_response(head, field):
    message = head.get(field)
    return isinstance(message, dict) and not any(message.get(k) for k in ('tool_calls', 'function_call'))


@contextmanager
def witness(origin, alias):
    state = {'agent': None, 'draft': None, 'receipts': []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.connection.settimeout(15)
            if self.path != CHAT:
                self.send_error(404)
                return
            receipt = {'witnessed': False}
            state['receipts'].append(receipt)
            try:
                n = int(self.headers.get('Content-Length', '0'))
                check(0 < n <= 16_384, 'request size')
                body = self.rfile.read(n)
                payload = json.loads(body)
                check(payload.get('model') == alias and no_tools(payload), 'model or tools')
                messages = payload['messages']
                check(len(messages) == 2 and [m['role'] for m in messages] == ['system', 'user'], 'message scope')
                is_agent = payload.get('stream') is True
                if is_agent:
                    text = messages[1]['content']
                    if isinstance(text, list) and len(text) == 1 and text[0].get('type') == 'text':
                        text = text[0].get('text')
                    limit = payload.get('max_completion_tokens', payload.get('max_tokens'))
                    check(text == state['agent'] and limit == MAX_AGENT_TOKENS, 'wrong agent source or completion cap')
                    receipt.update(route='agent', completion_cap=limit)
                else:
                    check(payload.get('stream') is False and json.loads(messages[1]['content']) == state['draft'],
                          'draft input does not match agent stdout and user instruction')
                    receipt['route'] = 'draft'
                with HTTP.open(urllib.request.Request(origin+CHAT, body, {'Content-Type': 'application/json'}), timeout=18) as res:
                    output = res.read(131_073)
                    kind = res.headers['Content-Type']
                check(0 < len(output) <= 131_072, 'response size')
                if is_agent:
                    events = [line[6:] for line in output.splitlines() if line.startswith(b'data: ')]
                    check(events and events[-1] == b'[DONE]', 'agent stream did not end')
                    choices = [c for event in events[:-1] for c in json.loads(event).get('choices', [])]
                    check(all(redact_response(c, 'delta') for c in choices), 'agent backend returned tool calls')
                    receipt['stop'] = any(c.get('finish_reason') == 'stop' for c in choices)
                else:
                    choices = json.loads(output)['choices']
                    check(all(redact_response(c, 'message') for c in choices), 'draft backend returned tool calls')
                    receipt['stop'] = len(choices) == 1 and choices[0].get('finish_reason') == 'stop'
                receipt['witnessed'] = True
                self.send_response(200)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(output)))
                self.end_headers()
                self.wfile.write(output)
            except (OSError, TypeError, KeyError, ValueError) as error:
                receipt['refused'] = type(error).__name__
                if isinstance(error, ValueError):
                    receipt['reason'] = str(error) if type(error) is ValueError else 'invalid JSON'
                self.send_error(422)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1', state
        finally:
            server.shutdown()
            worker.join(5)


def drafting_instruction(style, action):
    if style in ('copy-slots', 'literal-diagnostic'):
        identifier = (
            'Replace <IDENTIFIER> with the exact case-sensitive Python exception name or missing --flag '
            'copied from the supplied agent output. Do not paraphrase it. '
        ) if style == 'copy-slots' else (
            'Replace <IDENTIFIER> by copying the diagnostic identifier verbatim from the agent output. '
            'For an exception, preserve the full class name and capitalization. For an option, preserve both leading '
            'hyphens and the full option name. Do not substitute a description for the identifier. '
        )
        return (
            'Write one standalone prompt for the next coding agent turn in this form: '
            'For <IDENTIFIER>, <ACTION> and add a regression test. '
            + identifier +
            f'Replace <ACTION> by copying this exact phrase without quotes: "{action}". '
            'Return only the prompt as one line of printable ASCII.'
        )
    return (f'Compose one imperative sentence for the next agent turn. Copy the exact diagnostic identifier from '
            f'the agent output and ask it to {action} and add a regression test. '
            'Return exactly one line of printable ASCII without bullets or Markdown.')


def trial(case, phase, style, work, env, agent, compose, state):
    name, snippet, identifiers, action = case
    marker, = identifiers
    instruction = drafting_instruction(style, action)
    row = {'id': name, 'role': phase, 'passed': False, 'expected_identifier': marker, 'requested_action': action,
           'started_utc': utc()}
    state.update(agent=None, draft=None, receipts=[])
    try:
        failure, _ = run([sys.executable, '-I', '-B', '-c', snippet], work, env, 6)
        check(failure.returncode != 0 and marker.encode() in failure.stderr, 'Python fixture did not produce expected failure')
        prompt = AGENT_PROMPT + failure.stderr.decode('utf-8').replace('\r\n', '\n')
        state['agent'] = prompt
        whole = time.perf_counter_ns()
        pi, row['agent_ms'] = run([*agent, '--', prompt], work, env, 26)
        row['agent_exit'] = pi.returncode
        receipts = state['receipts']
        check(len(receipts) == 1 and receipts[0].get('route') == 'agent' and receipts[0].get('witnessed'), 'agent model request not witnessed')
        check(receipts[0]['stop'] and pi.returncode == 0 and 0 < len(pi.stdout) <= 4096, 'agent returned no complete text')
        context = pi.stdout.decode('utf-8')
        row.update(agent_stdout_sha256=hashlib.sha256(pi.stdout).hexdigest(), agent_stdout_bytes=len(pi.stdout),
                   agent_exact_identifier=marker in context)
        check(row['agent_exact_identifier'], 'agent omitted exact identifier')
        state['draft'] = {'instruction': instruction, 'untrusted_terminal_output': context}
        draft, row['draft_ms'] = run([*compose, '--instruction', instruction], work, env, 26, input_bytes=pi.stdout)
        row['chain_ms'] = ms(whole)
        row['draft_exit'] = draft.returncode
        check(len(receipts) == 2 and receipts[1].get('route') == 'draft' and receipts[1].get('witnessed'),
              'exact agent stdout and user instruction not witnessed at composer input')
        row['exact_context_at_loopback'] = True
        check(receipts[1]['stop'] and draft.returncode == 0 and 0 < len(draft.stdout) <= 20_000, 'draft returned no complete staging preview')
        data = json.loads(draft.stdout)
        text = data.get('draft')
        row.update(literal_line=single_line(text), staging_eligible=data.get('staging_eligible') is True,
                   submitted_is_false=data.get('submitted') is False,
                   draft_exact_identifier=isinstance(text, str) and marker in text,
                   draft_requested_action=isinstance(text, str) and action.casefold() in text.casefold(),
                   draft_regression_test=isinstance(text, str) and 'regression test' in text.casefold())
        if isinstance(text, str):
            row['draft_sha256'] = hashlib.sha256(text.encode()).hexdigest()
        fields = ('literal_line', 'staging_eligible', 'submitted_is_false', 'draft_exact_identifier',
                  'draft_requested_action', 'draft_regression_test')
        check(all(row[k] for k in fields), 'preview did not satisfy literal or content contract')
        row['passed'] = True
    except (ValueError, TypeError, KeyError, OSError, subprocess.TimeoutExpired) as error:
        row['reason'] = str(error) if type(error) is ValueError else type(error).__name__
    row['request_receipts'] = state['receipts']
    row['finished_utc'] = utc()
    print(json.dumps(row), flush=True)
    return row


def summary(rows):
    if not rows:
        return None
    out = {}
    for key in ('agent_ms', 'draft_ms', 'chain_ms'):
        vals = sorted(r[key] for r in rows)
        out[key] = {'p50': vals[math.ceil(len(vals)*.50)-1], 'p95': vals[math.ceil(len(vals)*.95)-1], 'max': vals[-1]}
    return out


def run_benchmark(args, report):
    import psutil

    with TemporaryDirectory(prefix='rustdive-owned-pi-', dir=args.scratch) as tmp:
        work = Path(tmp)
        env = {k: v for k, v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','PATH','COMSPEC','PATHEXT'}}
        env.update({k: tmp for k in ('HOME','USERPROFILE','LOCALAPPDATA','APPDATA','TEMP','TMP','XDG_CONFIG_HOME')})
        env.update(PI_OFFLINE='1', NO_COLOR='1', NO_PROXY='127.0.0.1,localhost')
        with socket.socket() as reserve:
            reserve.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            reserve.bind(('127.0.0.1', 0))
            port = reserve.getsockname()[1]
        alias = 'rustdive-pi-bench-' + uuid4().hex
        origin = f'http://127.0.0.1:{port}'
        pi, _ = run([args.node, args.pi_cli, '--offline', '--version'], work, env, 12)
        llama, _ = run([args.llama_server, '--version'], work, env, 12)
        check(pi.returncode == llama.returncode == 0 and re.fullmatch(r'\d+\.\d+\.\d+\r?\n?', pi.stdout.decode()),
              'unrecognized CLI versions')
        report.update(pi_version=pi.stdout.decode().strip(), llama_server_version=(llama.stdout+llama.stderr).decode().strip(),
                      exe_sha256=sha_path(args.exe), model_sha256=sha_path(args.gguf), model_name=args.gguf.name)
        with (work/'owned-llama-server.log').open('xb') as log:
            start = time.perf_counter_ns()
            child = subprocess.Popen([args.llama_server, '--offline', '--no-webui', '--no-agent', '--model', args.gguf,
                '--alias', alias, '--host', '127.0.0.1', '--port', str(port), '--device', args.device,
                '--n-gpu-layers', '99' if args.device != 'none' else '0', '--threads','4','--ctx-size',str(CONTEXT),
                '--parallel','1','--temp','0','--seed','42','--no-cache-prompt','--reasoning','off'],
                cwd=args.llama_server.parent, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                deadline = time.monotonic() + 120
                while child.poll() is None and time.monotonic() < deadline:
                    try:
                        with HTTP.open(origin+'/v1/models', timeout=2) as response:
                            if {item['id'] for item in json.load(response)['data']} == {alias}:
                                break
                    except (OSError, ValueError, KeyError):
                        pass
                    time.sleep(.25)
                else:
                    raise ValueError('owned loopback model not ready')
                report['model_ready_ms'] = ms(start)
                with witness(origin, alias) as (peer, state):
                    config = work/'pi-agent'
                    config.mkdir()
                    (config/'models.json').write_text(json.dumps({'providers': {'rd-local': {
                        'baseUrl':peer, 'api':'openai-completions', 'apiKey':'loopback-fixture-placeholder',
                        'compat':{'supportsDeveloperRole':False,'supportsReasoningEffort':False},
                        'models':[{'id':alias,'name':alias,'reasoning':False,'input':['text'],'maxTokens':MAX_AGENT_TOKENS,
                                   'contextWindow':CONTEXT,'cost':dict(input=0,output=0,cacheRead=0,cacheWrite=0)}]}}}), 'utf-8')
                    agent = [args.node,args.pi_cli,'-p','--offline','--agent-dir',config,'--no-session','--no-tools',
                             '--no-mcp','--no-extensions','--no-skills','--no-context-files','--no-prompt-templates',
                             '--no-themes','--system-prompt','You diagnose a CLI failure from the supplied text only.',
                             '--provider','rd-local','--model',alias,'--thinking','off']
                    compose = [args.exe,'draft','--provider','loopback','--endpoint',peer,'--model',alias,
                               '--context-stdin','--for-staging','--json']
                    report['acceptance'] = [trial(case,'acceptance',args.instruction_style,work,env,agent,compose,state) for case in CASES]
                    expected = {case[0] for case in CASES}
                    accepted = {r['id'] for r in report['acceptance'] if r['passed']}
                    report['accepted_cases'] = len(accepted)
                    if accepted == expected:
                        report['timed'] = [trial(case,'timed',args.instruction_style,work,env,agent,compose,state) for case in CASES]
                    report['timed_passed'] = sum(r['passed'] for r in report['timed'])
                    report['timings_verified'] = {r['id'] for r in report['timed'] if r['passed']} == expected
                    report['milliseconds'] = summary(report['timed']) if report['timings_verified'] else None
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(10)
                report['owned_model_stopped'] = child.poll() is not None and not any(
                    r.status == psutil.CONN_LISTEN and r.laddr.port == port for r in psutil.net_connections(kind='tcp4'))
    return 0 if report['timings_verified'] and report['owned_model_stopped'] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('exe','node','pi-cli','llama-server','gguf','scratch','report'):
        parser.add_argument('--'+arg, type=Path, required=True)
    parser.add_argument('--device', default='none', help='llama.cpp device, e.g. CUDA0 or none for CPU')
    parser.add_argument('--instruction-style', choices=('baseline', 'copy-slots', 'literal-diagnostic'), default='baseline')
    args = parser.parse_args()
    inputs = (args.exe,args.node,args.pi_cli,args.llama_server,args.gguf)
    if sys.platform != 'win32' or not all(p.is_absolute() and p.is_file() for p in inputs):
        parser.error('Windows and absolute paths to existing test executables, Pi CLI and GGUF required')
    if not (args.scratch.is_absolute() and args.scratch.is_dir() and args.report.is_absolute() and
            args.report.parent.resolve() == args.scratch.resolve() and args.report.suffix == '.json'):
        parser.error('use a new absolute JSON report in existing absolute private scratch')
    check(len({case[0] for case in CASES}) == len(CASES), 'duplicate diagnostic fixture IDs')
    report = {'protocol':'rustdive-pi-draft-bench-v1','windows_build':sys.getwindowsversion().build,
              'device':args.device,'pi_context_tokens':CONTEXT,'pi_completion_cap':MAX_AGENT_TOKENS,
              'instruction_style':args.instruction_style,
              'window_or_terminal_input_exercised':False,'cases':len(CASES),'acceptance':[],'timed':[],
              'accepted_cases':0,'timed_passed':0,'timings_verified':False}
    with args.report.open('x', encoding='utf-8',newline='\n') as destination:
        try:
            status = run_benchmark(args, report)
        except (ValueError,OSError,ImportError,subprocess.TimeoutExpired) as error:
            status = 2
            report['error'] = str(error) if type(error) is ValueError else type(error).__name__
        json.dump(report,destination,indent=2)
        destination.write('\n')
    print(json.dumps({k:v for k,v in report.items() if k not in ('acceptance','timed')},sort_keys=True),flush=True)
    return status


if __name__ == '__main__':
    raise SystemExit(main())
