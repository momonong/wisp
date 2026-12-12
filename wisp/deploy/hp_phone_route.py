#!/usr/bin/python3
"""One-time HP administrator operation for the Wisp 0.1.5 Android ingress."""
import argparse
import base64
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import tempfile

CADDY = Path('/etc/caddy/wisp.caddy')
SSH = Path('/etc/ssh/sshd_config.d/45-wisp-forward.conf')
KEYS = Path('/var/lib/wisp-forward/.ssh/authorized_keys')
MAIN = Path('/etc/caddy/Caddyfile')
BACKUP = Path('/var/backups/wisp-phone-0.1.5')
OLD_CADDY = '392d3c30f03e4b526ef8b8ddc88f68c43173a932a74b54164583a4178f085271'
NEW_CADDY = '7c193ae92ceb394026a39ac5c262af0f4818e2c6ca77586043a4d1860b8aa4a0'
OLD_SSH = '232d4a37c953d159faae3521df03d4d652b91242f2be07b85177b92ae5725eb9'
FORWARD_KEY = 'Z2r/H6TwGZSqr557qEQrIVkcD0EDKwVD1Yx3n/YazTc'
FILES = (SSH, KEYS, CADDY)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1 and not info.st_mode & 0o022,
            'Untrusted file: ' + path.name)
    return path.read_bytes()


def checked(args):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=25, env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LANG':'C','HOME':'/root'})
    require(result.returncode == 0, 'Command failed: ' + args[0] + ' ' + args[1])
    return result.stdout


def candidates(before, snippet):
    old_ssh, keys, old_caddy = before
    require(sha(old_ssh) == OLD_SSH and sha(old_caddy) == OLD_CADDY and sha(snippet) == NEW_CADDY,
            'Wisp infrastructure baseline or candidate changed')
    lines = [line for line in keys.splitlines() if line.strip() and not line.lstrip().startswith(b'#')]
    require(len(lines) == 1, 'Unexpected forwarding key count')
    fields = lines[0].split()
    require(len(fields)>=3 and fields[1]==b'ssh-ed25519', 'Unexpected key type')
    fingerprint = base64.b64encode(hashlib.sha256(base64.b64decode(fields[2], validate=True)).digest()).decode().rstrip('=')
    options = fields[0].split(b',')
    permit = b'permitlisten="127.0.0.1:18767"'
    require(fingerprint == FORWARD_KEY and {permit,b'restrict',b'port-forwarding'} <= set(options)
            and keys.count(permit) == 1 and b'19874' not in keys, 'Forwarding key restrictions differ')
    return (old_ssh.replace(b'PermitListen 127.0.0.1:18767',b'PermitListen 127.0.0.1:18767 127.0.0.1:19874'),
            keys.replace(permit,permit+b',permitlisten="127.0.0.1:19874"'), snippet)


def replace(path, expected, data):
    require(read(path) == expected, 'File changed: ' + path.name)
    info = path.stat()
    with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.wisp-phone-',delete=False) as f:
        temp = Path(f.name)
        try:
            os.fchown(f.fileno(),info.st_uid,info.st_gid)
            os.fchmod(f.fileno(),stat.S_IMODE(info.st_mode))
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temp.unlink()
            raise
    try:
        require(read(path)==expected, 'File changed: ' + path.name)
        os.replace(temp,path)
        fd = os.open(path.parent,os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        temp.unlink(missing_ok=True)


def validate_caddy(path):
    checked(['/usr/bin/caddy','validate','--adapter','caddyfile','--config',str(path)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['apply','rollback'])
    args = parser.parse_args()
    require(os.geteuid()==0 and socket.gethostname()=='hp-ubuntu2604-server','Run on HP from an administrator terminal')
    os.umask(0o077)
    snippet = read(Path(__file__).with_name('wisp-path.caddy'))
    with ExitStack() as stack:
        for directory,name in [(Path('/var/lib/hp-deploy-routes'),'lock'),(Path('/run/service-passwords'),'caddy.lock')]:
            directory.mkdir(mode=0o700,exist_ok=True)
            mode=directory.lstat()
            require(stat.S_ISDIR(mode.st_mode) and mode.st_uid==0 and not mode.st_mode & 0o077,'Unsafe lock directory')
            lockdir = os.open(directory,os.O_DIRECTORY|os.O_NOFOLLOW)
            stack.callback(os.close,lockdir)
            fd=os.open(name,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600,dir_fd=lockdir)
            stack.callback(os.close,fd)
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        state=Path('/var/lib/hp-deploy-routes/state.json')
        if state.exists(): require(not json.loads(read(state)).get('pending'),'An HP route operation is pending')
        main_bytes=read(MAIN)
        checked(['/usr/sbin/sshd','-t'])
        validate_caddy(MAIN)
        before=tuple(read(f) for f in FILES)
        if args.action=='apply':
            after=candidates(before,snippet)
            require(not BACKUP.exists(),'Backup already exists: inspect original operation first')
            with socket.socket() as sock:
                require(sock.connect_ex(('127.0.0.1',19874))!=0,'Phone port already in use')
        else:
            originals=tuple(read(BACKUP/f.name) for f in FILES)
            require(before==candidates(originals,snippet),'Rollback refused because live state differs')
            after=originals
        with tempfile.TemporaryDirectory(dir=MAIN.parent, prefix='.wisp-phone-') as tmp:
            staging=Path(tmp)
            (staging/'wisp.caddy').write_bytes(after[2])
            pattern=rb'(?m)^([ \t]*import[ \t]+)/etc/caddy/wisp\.caddy([ \t]*)$'
            testmain,num=re.subn(pattern,lambda m:m[1]+os.fsencode(staging/'wisp.caddy')+m[2],main_bytes)
            require(num==1, 'Wisp import changed')
            # Sibling imports remain relative to the original Caddyfile directory.
            with tempfile.NamedTemporaryFile(dir=MAIN.parent,prefix='.wisp-main-') as test:
                test.write(testmain);test.flush()
                validate_caddy(test.name)
        if args.action=='apply':
            BACKUP.mkdir(mode=0o700)
            for f,data in zip(FILES,before):
                (BACKUP/f.name).write_bytes(data)
        changed=[]
        try:
            for f,expected,data in zip(FILES,before,after):
                replace(f,expected,data)
                changed.append((f,expected,data))
            checked(['/usr/sbin/sshd','-t'])
            validate_caddy(MAIN)
            checked(['/usr/bin/systemctl','reload','ssh'])
            checked(['/usr/bin/systemctl','reload','caddy'])
            for unit in ['ssh','caddy']: checked(['/usr/bin/systemctl','is-active',unit])
        except BaseException:
            for f,expected,data in reversed(changed):
                replace(f,data,expected)
            checked(['/usr/sbin/sshd','-t'])
            validate_caddy(MAIN)
            checked(['/usr/bin/systemctl','reload','ssh'])
            checked(['/usr/bin/systemctl','reload','caddy'])
            raise
        print('Wisp phone HP ' + args.action + ' completed; ssh and caddy are active.')


if __name__=='__main__':
    main()
