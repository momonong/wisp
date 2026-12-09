"""Provision Wisp's native Electron package around the configured desktop engine."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

if os.name != 'nt':
    if __package__:
        from .app_mode import desktop_state_root, private_directory, user_data_home
    else:
        from app_mode import desktop_state_root, private_directory, user_data_home


def desktop_assets():
    source = Path(__file__).resolve().parent
    icon = source / 'wisp-icon-512.png'
    if not icon.exists():
        icon = source / 'pwa/wisp-icon-512.png'
    return icon, [source / name for name in ('wisp-main.cjs', 'wisp-home.js', 'wisp-home.css')]


def write_package(package, dist, version, *, copy_bundle=False):
    icon, assets = desktop_assets()
    index = (dist / 'index.html').read_text(encoding='utf-8')
    if '</head>' not in index:
        raise ValueError('Wisp 無法載入此桌面引擎的本機對話介面。')
    bundle = package / 'dist'
    bundle.mkdir(parents=True)
    (package / 'assets').mkdir()
    shutil.copyfile(icon, package / 'assets/icon.png')
    shutil.copyfile(icon, bundle / 'apple-touch-icon.png')
    for child in dist.iterdir():
        if child.name in ('index.html', 'electron-preload.js', 'apple-touch-icon.png'):
            continue
        destination = bundle / child.name
        if not copy_bundle:
            destination.symlink_to(child)
        elif child.is_dir():
            shutil.copytree(child, destination)
        else:
            shutil.copy2(child, destination)
    (package / 'package.json').write_text(json.dumps({
        'name': 'wisp', 'productName': 'Wisp', 'version': version, 'main': 'wisp-main.cjs'
    }))
    for asset in assets:
        shutil.copyfile(asset, (package if asset.suffix == '.cjs' else bundle) / asset.name)
    tags = '<link rel="stylesheet" href="./wisp-home.css"><script src="./wisp-home.js"></script>'
    (bundle / 'index.html').write_text(index.replace('<title>Hermes</title>', '<title>Wisp</title>')
                                      .replace('sizes="180x180" href="./apple-touch-icon.png"',
                                               'sizes="512x512" href="./apple-touch-icon.png"')
                                      .replace('</head>', tags + '</head>', 1), encoding='utf-8')
    bridge = b"""
;(() => {
      const {contextBridge, ipcRenderer} = require('electron');
      contextBridge.exposeInMainWorld('wispDesktop', {tasks: () => ipcRenderer.invoke('wisp:list-tasks')});
    })();
"""
    (bundle / 'electron-preload.js').write_bytes((dist / 'electron-preload.js').read_bytes() + bridge)


def prepare_package(desktop, root):
    runtime = Path(desktop['app']).resolve()
    dist = runtime / 'dist'
    index = dist / 'index.html'
    preload = dist / 'electron-preload.js'
    if not all(p.is_file() for p in (index, preload, dist / 'electron-main.mjs', dist / 'preview-guest-preload.js')):
        raise ValueError('Wisp 的本機桌面引擎不完整。')
    icon, assets = desktop_assets()
    index_text = index.read_text(encoding='utf-8')
    if '</head>' not in index_text:
        raise ValueError('Wisp 無法載入此桌面引擎的本機對話介面。')
    preload_data = preload.read_bytes()
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for content in [os.fsencode(runtime), desktop['version'].encode(), index_text.encode(), preload_data,
                    icon.read_bytes(), *(asset.read_bytes() for asset in assets)]:
        digest.update(hashlib.sha256(content).digest())
    packages = root / 'packages'
    private_directory(packages)
    target = packages / digest.hexdigest()[:24]
    if target.is_dir():
        return target
    with tempfile.TemporaryDirectory(dir=packages) as staging:
        package = Path(staging) / 'Wisp'
        write_package(package, dist, desktop['version'])
        try:
            package.rename(target)
        except OSError:
            if not target.is_dir():
                raise
    return target


def launch(config, env):
    desktop = config.get('desktop')
    if not desktop:
        raise ValueError('此安裝尚未設定原生 Wisp 桌面所需的本機引擎。')
    executable = Path(desktop['executable'])
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError('Wisp 的本機桌面執行檔無法啟動。')
    root = desktop_state_root(user_data_home())
    package = prepare_package(desktop, root)
    profile_id = hashlib.sha256(os.fsencode(Path(config['hermes_home']).resolve())).hexdigest()[:16]
    state = root / ('native-' + profile_id)
    private_directory(state)
    workspace = state / 'workspace'
    private_directory(workspace)
    env.update(HERMES_DESKTOP_USER_DATA_DIR=str(state), HERMES_DESKTOP_APP_NAME='Wisp',
               HERMES_DESKTOP_HERMES_ROOT=desktop['hermes_root'], HERMES_DESKTOP_CWD=str(workspace),
               HERMES_DESKTOP_SKIP_PROTOCOL_REGISTRATION='1', CHROME_DESKTOP='wisp.desktop')
    args = [str(executable), '--class=wisp', '--name=wisp', '--force-renderer-accessibility', str(package)]
    proc = subprocess.Popen(args, cwd=workspace, env=env, start_new_session=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        code = proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        return 0
    if code:
        raise ValueError(f'Wisp 桌面程序未能啟動（{code}）。')
    return 0
