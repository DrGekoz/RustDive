"""The read-only half of the RustDive/Hermes Ink integration.

The authenticated TUI supplies only the final reply projected by its own active
session. There is no transcript-path lookup, session enumeration, input or send
verb. The TUI owns mouse selection, lifetime and confirmation of any edit.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Lock


_CONTEXT_BYTES = 48 * 1024
_INSTRUCTION_BYTES = 512
_DRAFT_BYTES = 1024
# Literal numeric loopback only: no DNS, credentials, queries or redirects
# (the RustDive loopback route also disables HTTP redirects).
_ENDPOINT = re.compile(r"http://(127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/v1\Z", re.ASCII)
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z", re.ASCII)
_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}\Z", re.ASCII)


def _refuse(reason):
    return {"ok": False, "reason": reason}


def _plain_text(value, limit, *, multiline=False):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return False
    try:
        if len(value.encode("utf-8")) > limit:
            return False
    except UnicodeError:
        return False
    return all(ch.isprintable() or (multiline and ch in "\r\n\t") for ch in value)


def _eligible_draft(text):
    return (
        isinstance(text, str)
        and 0 < len(text) <= _DRAFT_BYTES
        and text == text.strip()
        and all(" " <= ch <= "~" for ch in text)
        and not text.startswith(("/", "!", "@"))
    )


def _run(exe, endpoint, model, instruction, context, root):
    # Don't inherit provider keys, proxies, RustDive settings, cwd or the user's home.
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR"}}
    env.update(dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP"), str(root)))
    config = root / "draft.toml"
    config.write_bytes(b"")
    return subprocess.run(
        [str(exe), "draft", "--config", str(config), "--provider", "loopback", "--endpoint", endpoint,
         "--model", model, "--instruction", instruction, "--context-stdin", "--for-staging", "--json"],
        input=context.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        cwd=root, env=env, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )


def _prepare(ctx, params, session_id):
    if not isinstance(session_id, str) or not _SESSION.fullmatch(session_id):
        return _refuse("active_session_required")
    # A request cannot point the plugin at another session, profile, path, program or endpoint.
    if not isinstance(params, dict) or set(params) != {"session_id", "context", "instruction"}:
        return _refuse("invalid_request")
    if params["session_id"] != session_id:
        return _refuse("session_changed")
    context, instruction = params["context"], params["instruction"]
    if not _plain_text(context, _CONTEXT_BYTES, multiline=True):
        return _refuse("completed_reply_required")
    if not _plain_text(instruction, _INSTRUCTION_BYTES) or instruction != instruction.strip():
        return _refuse("invalid_instruction")
    if ctx.get_config("enabled", False) is not True:
        return _refuse("disabled")

    endpoint = ctx.get_config("endpoint", "")
    match = _ENDPOINT.fullmatch(endpoint) if isinstance(endpoint, str) else None
    model = ctx.get_config("draft_model", "")
    binary = ctx.get_config("binary", "")
    if (not match or int(match[2]) > 65535 or not isinstance(model, str) or not _MODEL.fullmatch(model)
            or not isinstance(binary, str) or not binary):
        return _refuse("invalid_local_configuration")
    exe = Path(binary)
    if not exe.is_absolute() or exe.anchor.startswith(("\\\\", "//")) or exe.name.lower() not in {
        "rustdive", "rustdive.exe", "deskdive", "deskdive.exe",
    }:
        return _refuse("invalid_local_configuration")
    try:
        exe = exe.resolve(strict=True)
        if exe.anchor.startswith(("\\\\", "//")) or not exe.is_file():
            return _refuse("invalid_local_configuration")
        # The isolated plugin host serializes profile-scoped Paths as strings.
        data_dir = Path(ctx.state.data_dir)
        if not data_dir.is_absolute():
            return _refuse("draft_unavailable")
        data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="draft-", dir=data_dir) as directory:
            proc = _run(exe, endpoint, model, instruction, context, Path(directory))
        if proc.returncode or len(proc.stdout) > 8192:
            return _refuse("draft_refused")
        receipt = json.loads(proc.stdout.decode("utf-8"))
    except (AttributeError, OSError, TypeError, ValueError, RuntimeError, subprocess.SubprocessError):
        return _refuse("draft_unavailable")
    if (not isinstance(receipt, dict) or set(receipt) != {"draft", "submitted", "staging_eligible"}
            or receipt["submitted"] is not False or receipt["staging_eligible"] is not True
            or not _eligible_draft(receipt["draft"])):
        return _refuse("draft_refused")
    return {"ok": True, "draft": receipt["draft"], "submitted": False}


def register(ctx):
    # This pinned Hermes version exposes frontend RPC through the legacy native API.
    # There are no model tools or hooks. A queued/second call cannot race local generation.
    generation = Lock()

    def prepare(params, *, session_id, **_):
        if not generation.acquire(blocking=False):
            return _refuse("draft_busy")
        try:
            return _prepare(ctx, params, session_id)
        finally:
            generation.release()

    ctx.register_rpc("prepare", prepare)
