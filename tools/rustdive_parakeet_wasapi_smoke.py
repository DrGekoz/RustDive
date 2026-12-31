#!/usr/bin/env python3
"""Opt-in Windows audio QA: exclusive VB-CABLE fixture into Rust's native capture.

No device installs, default changes, physical microphones, network, or saved PCM.
Requires an existing idle VB-CABLE device pair and Python sounddevice.
"""

from array import array
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import subprocess
import sys
import threading
import time
import wave

FIXTURE_SHA256 = '6e0ed5c22b926f062a02505604c8c27f6226885cd85684e0df2848efcb9a8e58'
MODEL_NAME = 'parakeet-unified-en-0.6b-Q8_0.gguf'
TEST_NAME = 'owned_vb_cable_reaches_live_parakeet'
PREFIX = 'RUSTDIVE_VBCABLE '
RATE = 48000
TAIL = 2 * RATE
SAFE_CHILD_FAILURES = (
    'controller admission is required', 'native capture returned an error',
    'unexpected native capture packet format', 'unexpected signal before controller release',
    'speech test timed out', 'speech adapter returned an error',
    'final text did not match fixture', 'unexpected speech event ordering',
    'speech event stream ended before a verified final', 'speech ended before an exact final',
    'no qualifying signal after release', 'two-word partial missing before exact final',
    'no qualifying signal in six seconds of released capture',
)


class ProbeError(RuntimeError):
    pass


def must(condition, label):
    if not condition:
        raise ProbeError(label)


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def fixture(path, expected_sha):
    must(path.stat().st_size <= 150000 and digest(path) == expected_sha, 'unreviewed WAV: digest or size mismatch')
    with wave.open(str(path), 'rb') as source:
        count = source.getnframes()
        must((source.getnchannels(), source.getsampwidth(), source.getframerate(),
              source.getcomptype()) == (1, 2, 16000, 'NONE') and 16000 <= count <= 64000,
             'unreviewed WAV: format mismatch')
        pcm = array('h', source.readframes(count))
    must(sys.byteorder == 'little' and len(pcm) == count, 'unsupported or truncated WAV')
    stereo = array('h', [0]) * (2 * (RATE // 4))
    for index, sample in enumerate(pcm):
        following = pcm[min(index + 1, len(pcm) - 1)]
        for phase in range(3):
            value = ((3 - phase) * sample + phase * following) // 3
            stereo.extend((value, value))
    stereo.extend(array('h', [0]) * (2 * TAIL))
    return stereo.tobytes(), count / 16


def unique_wasapi_output(sd, exact_name):
    devices = [i for i, d in enumerate(sd.query_devices())
               if d['name'] == exact_name and d['max_output_channels'] == 2
               and sd.query_hostapis(d['hostapi'])['name'] == 'Windows WASAPI']
    must(len(devices) == 1, 'exact two-channel WASAPI render device not unique')
    return devices[0]


def identity(state):
    return state['capture_id'], state['render_id']


def qualify_in_mta(qualify, **kwargs):
    # PortAudio can already have initialized COM in a different apartment on
    # this thread. The MMDevice checks always run in their own balanced MTA.
    with ThreadPoolExecutor(max_workers=1) as worker:
        return worker.submit(qualify, **kwargs).result(timeout=5)


def wait_for_owned_ready(path, child, token):
    deadline = time.monotonic() + 15
    while not path.is_file():
        must(child.poll() is None, 'test process exited before quiet capture readiness')
        must(time.monotonic() < deadline, 'test process did not report quiet capture readiness')
        time.sleep(0.025)
    ready = json.loads(path.read_text(encoding='utf-8'))
    must(ready.pop('token', None) == token and ready.pop('pid', None) == child.pid,
         'capture readiness not tied to the owned test process')
    must(ready.get('quiet_frames') == 20 and 0 <= ready.get('quiet_peak', -1) <= 128
         and ready.get('input_rate_hz') == 16000, 'native silence or format control did not pass')
    return ready


def playback(sd, device, extra, payload, release, child):
    position = 0
    problems = []
    finished = threading.Event()

    def callback(out, frames, _timing, status):
        nonlocal position
        if status:
            problems.append('WASAPI reported an output stream timing error')
        size = frames * 4
        part = payload[position:position + size]
        out[:] = part + bytes(size - len(part))
        position += len(part)
        if position == len(payload):
            raise sd.CallbackStop

    # The exclusive stream owns only the named non-default render endpoint.
    with sd.RawOutputStream(device=device, channels=2, dtype='int16', samplerate=RATE,
                            extra_settings=extra, callback=callback,
                            finished_callback=finished.set):
        must(child.poll() is None, 'capture process exited before playback')
        with release.open('x'):
            pass
        must(finished.wait(8), 'exclusive output timed out')
        must(position == len(payload), 'exclusive output did not deliver entire checked fixture')
        must(not problems, problems[0] if problems else '')


def receipt(stdout, stderr, child_code, token):
    if child_code != 0:
        text = stdout + stderr
        label = next((x for x in SAFE_CHILD_FAILURES if x in text), 'test process failed (nonzero exit)')
        raise ProbeError(label)
    must('1 passed; 0 failed; 0 ignored;' in stdout, 'exact integration test did not pass')
    # libtest can prefix the first line with `test <name> ... ` under --nocapture.
    lines = [line.partition(PREFIX)[2] for line in stdout.splitlines()
             if line.startswith((PREFIX, f'test {TEST_NAME} ... {PREFIX}'))]
    must(len(lines) == 1, 'expected exactly one test receipt')
    data = json.loads(lines[0])
    must(data.pop('token', None) == token, 'test receipt not tied to the owned run')
    must(data.get('exact_final') is True and data.get('speech_ended') is True
         and 0 < data.get('first_two_words_ms', 0) < data.get('exact_final_ms', 0)
         and data.get('partial_count', 0) > 0, 'test receipt does not show partial before exact final')
    return data


def run(args, report):
    import sounddevice as sd
    from tempfile import TemporaryDirectory

    audio = runpy.run_path(str(Path(__file__).with_name('rustdive_vbcable_preflight.py')))
    qualify, refused = audio['qualify'], audio['Refused']
    report['stage'] = 'fixture_validation'
    must(args.exe.suffix == '.exe' and args.exe.name.startswith('rustdive_parakeet_wasapi-'),
         'requires the Cargo integration test executable')
    must(args.model.name == MODEL_NAME and args.model.is_file(), 'requires the local GGUF fixture')
    payload, fixture_ms = fixture(args.wav, args.wav_sha256)
    if args.silence_control:
        payload = bytes(len(payload))
    report.update(wav_sha256=args.wav_sha256, model_sha256=digest(args.model), test_exe_sha256=digest(args.exe),
                  fixture_ms=fixture_ms, render_rate_hz=RATE, render_mode='exclusive',
                  stimulus='silence-control' if args.silence_control else 'checked-synthetic-speech',
                  physical_microphone_opened=False, default_device_changed=False)
    report['stage'] = 'idle_endpoint_preflight'
    try:
        before = qualify_in_mta(qualify)
        device = unique_wasapi_output(sd, audio['RENDER'])
        extra = sd.WasapiSettings(exclusive=True)
        sd.check_output_settings(device=device, channels=2, dtype='int16', samplerate=RATE,
                                 extra_settings=extra)
        report['non_default_for_all_roles'] = before['non_default_for_all_roles']
        report['idle_before'] = not any(before['active_session_counts'].values())
        with TemporaryDirectory(prefix='rustdive-owned-audio-', dir=args.scratch) as name:
            root = Path(name)
            token = secrets.token_hex(16)
            env = {k: v for k, v in os.environ.items() if k.upper() in {'SYSTEMROOT', 'WINDIR', 'PATH'}}
            env.update(TEMP=name, TMP=name, HOME=name, USERPROFILE=name, APPDATA=name, LOCALAPPDATA=name,
                       RUSTDIVE_VBCABLE_RUN_DIR=name, RUSTDIVE_VBCABLE_TOKEN=token,
                       RUSTDIVE_PARAKEET_MODEL=str(args.model))
            (root / 'admission.json').write_text(json.dumps({'token': token, 'capture_id': before['capture_id']}),
                                                encoding='utf-8')
            command = [str(args.exe), '--ignored', '--exact', TEST_NAME, '--nocapture', '--test-threads=1']
            with (root / 'stdout').open('wb') as stdout, (root / 'stderr').open('wb') as stderr:
                child = subprocess.Popen(command, cwd=root, env=env, stdout=stdout, stderr=stderr,
                                         stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
                try:
                    report['stage'] = 'quiet_capture'
                    report.update(wait_for_owned_ready(root / 'ready.json', child, token))
                    report['stage'] = 'owned_endpoint_recheck'
                    during = qualify_in_mta(qualify, capture_pid=child.pid)
                    must(identity(during) == identity(before), 'virtual endpoint changed during capture')
                    report['other_active_sessions_at_release'] = 0
                    report['owned_active_capture_sessions_at_release'] = during['active_session_counts'][audio['CAPTURE']]
                    report['stage'] = 'exclusive_fixture_playback'
                    playback(sd, device, extra, payload, root / 'release', child)
                    report['stage'] = 'local_decoder_result'
                    child.wait(timeout=16)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=5)
            code = child.returncode
            out_text = (root / 'stdout').read_text(encoding='utf-8', errors='replace')
            err_text = (root / 'stderr').read_text(encoding='utf-8', errors='replace')
        after = qualify_in_mta(qualify)
        must(identity(after) == identity(before), 'virtual endpoint changed after shutdown')
        report['idle_after'] = not any(after['active_session_counts'].values())
        report.update(receipt(out_text, err_text, code, token))
        must(not args.silence_control, 'unexpected exact speech from the silence control')
    except refused as error:
        raise ProbeError(str(error)) from None
    except sd.PortAudioError as error:
        code = error.args[1] if len(error.args) > 1 and type(error.args[1]) is int else 'unknown'
        raise ProbeError(f'WASAPI audio I/O failed (PortAudio {code})') from None
    report.update(stage='complete', passed=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('exe', 'model', 'wav', 'scratch', 'report'):
        parser.add_argument(f'--{key}', required=True, type=Path)
    parser.add_argument('--wav-sha256', default=FIXTURE_SHA256,
                        help='reviewed synthetic-WAV SHA-256 (defaults to the reference fixture)')
    parser.add_argument('--silence-control', action='store_true',
                        help='send silence instead; the speech check must fail with no qualifying signal')
    args = parser.parse_args()
    for key in ('exe', 'model', 'wav', 'scratch', 'report'):
        if not getattr(args, key).is_absolute():
            parser.error('all paths must be absolute')
    if not re.fullmatch('[0-9a-f]{64}', args.wav_sha256):
        parser.error('WAV SHA-256 must be exactly 64 lowercase hexadecimal characters')
    if sys.platform != 'win32' or not args.scratch.is_dir():
        parser.error('requires Windows and an existing private scratch directory')
    if not args.report.parent.is_dir():
        parser.error('report parent must exist')
    report = {'case': 'windows-owned-vbcable-live-parakeet', 'passed': False,
              'windows_build': sys.getwindowsversion().build, 'stage': 'initialization'}
    with args.report.open('x', encoding='utf-8', newline='\n') as result:
        try:
            run(args, report)
        except ProbeError as error:
            report['reason'] = str(error)
        except (OSError, ImportError, ValueError, subprocess.TimeoutExpired) as error:
            report['reason'] = type(error).__name__
        finally:
            print(json.dumps(report, indent=2, sort_keys=True), file=result)
    print(json.dumps(report, sort_keys=True), flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
