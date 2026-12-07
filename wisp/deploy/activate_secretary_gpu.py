"""Switch only the Wisp GPU inference unit and its profile-local route during release."""
from contextlib import suppress
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

home = Path.home()
profile = home / ".local/share/wisp/profile"
repo = Path(__file__).resolve().parents[2]
vault = Path(os.environ["WISP_DEPLOY_BACKUP"])
data = home / ".local/share/wisp/runtimes/secretary-gpu"
unit = "wisp-secretary-gpu.service"
unit_file = home / ".config/systemd/user" / unit
config = profile / "plugin-data/wisp-core/local-secretary.json"
endpoint = Path("/run/user") / str(os.getuid()) / "wisp-secretary/review.sock"
before = vault / "secretary-before.json"
command = home / ".local/bin/local-secretary-v1"
cli = home / ".local/bin/wisp"

def systemd(*args, check=True):
    return subprocess.run(["systemctl", "--user", *args],check=check,capture_output=True,timeout=45)

def file_mode(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError("Invalid path ownership")
    return stat.S_IMODE(info.st_mode)

def write(path, content, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fp:
        temp = Path(fp.name)
        try:
            os.fchmod(fp.fileno(), mode)
            fp.write(content)
            fp.flush()
            os.fsync(fp.fileno())
            os.replace(temp, path)
        finally:
            with suppress(FileNotFoundError):
                temp.unlink()

def assert_catalog():
    deadline = time.monotonic() + 85
    while time.monotonic() < deadline:
        r = subprocess.run([str(cli), "secretary", "--engines"],capture_output=True,timeout=8)
        if r.returncode == 0:
            rows = json.loads(r.stdout).get("engines",[])
            if [(e["id"],e.get("status"),e.get("device")) for e in rows] == [
                    ("local-secretary-v1","configured","cuda"),("local-secretary-v2","configured","cuda")]:
                return
        if systemd("is-failed", unit, check=False).returncode == 0:
            break
        time.sleep(.5)
    raise RuntimeError("SECRETARY_GPU_HEALTH_FAILED")

def stage_assets():
    data.mkdir(exist_ok=True,mode=0o700)
    if data.is_symlink() or stat.S_IMODE(data.stat().st_mode) != 0o700:
        raise RuntimeError("SECRETARY_ASSET_DIRECTORY_UNSAFE")
    adapters = data / "adapters"
    source = repo / "models/adapters"
    desired = {Path(name)/file for name in ("secretary-v1","secretary-v2")
               for file in ("adapter_config.json","adapter_model.safetensors")}
    if not adapters.exists():
        with tempfile.TemporaryDirectory(prefix=".adapters-",dir=data) as work:
            scratch = Path(work) / "adapters"
            for name in sorted(desired):
                target = scratch / name
                target.parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(source / name,target)
                target.chmod(0o600)
            scratch.rename(adapters)
    for name in desired:
        a,b=adapters/name,source/name
        if file_mode(a) != 0o600 or a.read_bytes() != b.read_bytes():
            raise RuntimeError("SECRETARY_ASSET_CONTENT_MISMATCH")

def activate():
    if before.exists() or os.path.lexists(unit_file) or file_mode(config) != 0o600 or file_mode(command) != 0o700:
        raise RuntimeError("SECRETARY_PRODUCTION_CHANGED")
    registered = config.read_bytes()
    fields = json.loads(registered)
    installed = command.read_bytes()
    if fields.get("device") != "cpu" or b"wisp-runtime-54a03fc/launcher.py" not in installed:
        raise RuntimeError("SECRETARY_PRODUCTION_CHANGED")
    if systemd("is-enabled",unit,check=False).returncode == 0 or systemd("is-active",unit,check=False).returncode == 0:
        raise RuntimeError("SECRETARY_UNIT_ALREADY_PRESENT")
    stage_assets()
    write(vault/"secretary-settings",registered,0o600)
    write(vault/"secretary-command",installed,0o600)
    write(before,json.dumps({"unit_was_absent":True}).encode(),0o600)
    write(unit_file,(repo/"wisp/deploy"/unit).read_bytes(),0o644)
    systemd("daemon-reload")
    systemd("enable","--now",unit)
    write(config,(json.dumps({"socket":str(endpoint)})+"\n").encode(),0o600)
    assert_catalog()
    new = b'#!/bin/sh\nexec "'+os.fsencode(cli)+b'" secretary "$@"\n'
    write(command,new,0o700)
    print("Secretary GPU unit ready; installed CLI exposes both verified BF16 adapters",flush=True)

def rollback():
    if not before.exists():
        return
    systemd("disable","--now",unit,check=False)
    if systemd("is-active",unit,check=False).returncode == 0:
        raise RuntimeError("SECRETARY_ROLLBACK_STOP_FAILED")
    with suppress(FileNotFoundError):
        unit_file.unlink()
    systemd("daemon-reload")
    write(config,(vault/"secretary-settings").read_bytes(),0o600)
    write(command,(vault/"secretary-command").read_bytes(),0o700)
    print("Secretary CPU route and installed command restored",flush=True)

if __name__ == "__main__":
    os.umask(0o077)
    try:
        {"activate":activate,"rollback":rollback}[sys.argv[1]]()
    except BaseException as error:
        print(type(error).__name__,file=sys.stderr)
        raise SystemExit(1)
