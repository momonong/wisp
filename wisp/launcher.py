#!/usr/bin/env python3
"""A small, explicit entry point into official Hermes Desktop or Webapp."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

if sys.platform == 'linux':
    if __package__:
        from . import profile_migration
    else:
        import profile_migration

VERSION = '0.1.4'
ENGINE_VERSIONS = ('0.23.1', '0.23.2', '0.23.3')


def config_path(*, resolve=True) -> Path:
    if os.environ.get('WISP_CONFIG'):
        path = Path(os.environ['WISP_CONFIG']).expanduser()
        return path.resolve() if resolve else path.absolute()
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA', Path.home()/'AppData/Local'))/'Wisp/config.json'
    return Path(os.environ.get('XDG_CONFIG_HOME', Path.home()/'.config'))/'wisp/config.json'


def load_config(path: Path, *, raw: bytes | None = None) -> dict:
    if raw is None and path.is_file() and path.stat().st_size <= 65536:
        raw = path.read_bytes()
    if raw is None or len(raw) > 65536:
        raise ValueError(f'找不到有效的 Wisp 設定：{path}。請先執行安裝程式。')
    config = json.loads(raw.decode('utf-8'))
    if not isinstance(config, dict) or config.get('schema_version') != 1:
        raise ValueError('Wisp 設定版本不支援；不會改用全域 Hermes。')
    for key in ('hermes','hermes_home','desktop_data','webapp_dist'):
        value = config.get(key)
        if key == 'webapp_dist' and value is None:
            continue
        if not isinstance(value,str) or not value or not Path(value).is_absolute():
            raise ValueError(f'設定 {key} 必須是完整絕對路徑。')
    if not Path(config['hermes']).is_file():
        raise ValueError('找不到設定的 Hermes。請安裝官方 Hermes，再重新指定執行檔。')
    if not Path(config['hermes_home']).is_dir():
        raise ValueError('Wisp 專用 Hermes 資料目錄不存在；不會改用全域資料。')
    desktop=config.get('desktop')
    if desktop is not None:
        if not isinstance(desktop,dict): raise ValueError('desktop 設定必須是物件。')
        for key in ('executable','app','hermes_root','cwd'):
            value=desktop.get(key)
            if not isinstance(value,str) or not value or not Path(value).is_absolute():
                raise ValueError(f'desktop.{key} 必須是完整絕對路徑。')
        if not isinstance(desktop.get('version'),str) or not re.fullmatch(r'[0-9][0-9A-Za-z.+-]{0,63}',desktop['version']):
            raise ValueError('desktop.version 必須是明確的版本號。')
    return config


def engine_env(config: dict) -> dict:
    env=dict(os.environ)
    # Desktop overrides can replace the backend, renderer or authentication.
    # Only this installation's explicit desktop settings are restored below.
    for key in tuple(env):
        if key.startswith('HERMES_DESKTOP_'): env.pop(key)
    # Inherited profile/config overrides must not escape this installation.
    for key in ('HERMES_PROFILE','HERMES_PROFILE_NAME','HERMES_CONFIG','HERMES_ENV',
                'HERMES_RUNTIME_DIR','HERMES_WEB_DIST','ELECTRON_RUN_AS_NODE'):
        env.pop(key,None)
    env['HERMES_HOME']=config['hermes_home']
    env['HERMES_DESKTOP_USER_DATA_DIR']=config['desktop_data']
    env.pop('HERMES_WEBAPP_DIST',None)
    if config.get('webapp_dist'): env['HERMES_WEBAPP_DIST']=config['webapp_dist']
    return env


def open_desktop(config: dict) -> int:
    desktop=config.get('desktop')
    if not desktop: raise ValueError('尚未設定桌面入口；可使用 wisp webapp。')
    executable=Path(desktop['executable']); app=Path(desktop['app'])
    if not executable.is_file() or not os.access(executable,os.X_OK):
        raise ValueError('桌面執行檔不存在或不可執行；不會自動改用瀏覽器。')
    if not (app/'package.json').is_file() or not (app/'dist/electron-main.mjs').is_file():
        raise ValueError('桌面成品不完整；請恢復已驗證版本。')
    if not all(Path(desktop[k]).is_dir() for k in ('hermes_root','cwd')):
        raise ValueError('桌面引擎來源或工作目錄不存在。')
    env=engine_env(config)
    env['HERMES_DESKTOP_HERMES_ROOT']=desktop['hermes_root']
    env['HERMES_DESKTOP_CWD']=desktop['cwd']
    log_dir=Path(config['desktop_data'])/'logs'; log_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
    log_path=log_dir/'wisp-desktop.log'
    flags=os.O_WRONLY|os.O_CREAT|os.O_APPEND|getattr(os,'O_NOFOLLOW',0)
    with os.fdopen(os.open(log_path,flags,0o600),'ab') as log:
        os.fchmod(log.fileno(),0o600)
        process=subprocess.Popen([str(executable),str(app)],cwd=desktop['cwd'],env=env,
                                 stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    try: code=process.wait(timeout=1)
    except subprocess.TimeoutExpired: code=None
    if code not in (None,0):
        print(f'Wisp：桌面程序啟動失敗（{code}），私人日誌：{log_path}',file=sys.stderr)
        return code if code>0 else 128-code
    print(f'已送出 Wisp 桌面啟動要求（Hermes {desktop["version"]}）；這不代表介面已完成載入。')
    return 0


def safe_output(text: str) -> str:
    # A failed browser launch can print a one-use credential. Keep it local unless
    # the person deliberately requested a terminal link with --no-open.
    return re.sub(r'https?://[^\s<>]+[?#][^\s<>]*',
                  '[私人啟動連結已隱藏；請在自己的終端執行 wisp --no-open]',text)


def secretary_command(argv):
    parser = argparse.ArgumentParser(prog='wisp secretary', description='用本機模型產生待審草稿。')
    parser.add_argument('--engines', action='store_true', help='列出已註冊的本機引擎')
    parser.add_argument('--engine', default='local-secretary-v1')
    parser.add_argument('--input-json', action='store_true', help='從 stdin 讀取多輪 messages JSON')
    parser.add_argument('--output', type=Path, help='新建 0600 私人結果檔')
    parser.add_argument('--profile', type=Path, help='使用指定 profile 驗證開發副本')
    args = parser.parse_args(argv)
    try:
        if args.profile is None:
            profile = Path(load_config(config_path())['hermes_home'])
            module = profile / 'plugins/wisp-core/local_secretary.py'
        else:
            profile = args.profile.resolve(strict=True)
            module = Path(__file__).with_name('extensions') / 'core' / 'local_secretary.py'
        spec = importlib.util.spec_from_file_location('_wisp_local_secretary_cli', module)
        engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(engine)
        return engine.cli(profile, args)
    except (ValueError, OSError, ImportError):
        print('SECRETARY_UNAVAILABLE', file=sys.stderr)
        return 1


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == 'secretary':
        return secretary_command(argv[1:])
    parser=argparse.ArgumentParser(prog='wisp',description='開啟 Wisp：沿用 Hermes 的原生對話、工具與開發介面。以 wisp secretary 使用本機秘書。')
    parser.add_argument('command',nargs='?',choices=['open','desktop','webapp','status','doctor','prepare','smoke','migrate-profile','install-desktop','native-app'],default='open')
    parser.add_argument('--no-open',action='store_true',help='只在自己的終端顯示一次性登入連結；請勿分享')
    parser.add_argument('--offline',action='store_true',help='執行 smoke 的隔離離線案例')
    parser.add_argument('--json', action='store_true', help='以 JSON 輸出 doctor 的主機就緒檢查')
    parser.add_argument('--require-gmail', action='store_true', help='doctor 同時要求 Gmail 本機授權就緒')
    parser.add_argument('--dry-run',action='store_true',help='預覽 profile 遷移，不變更資料')
    parser.add_argument('--destination',type=Path,help='指定 profile 遷移目的地')
    parser.add_argument('--version',action='version',version=f'Wisp {VERSION}')
    args=parser.parse_args(argv)
    args.app_mode = not argv and native_linux()
    if args.json and args.command != 'doctor': parser.error('--json 只用於 doctor')
    if args.require_gmail and args.command != 'doctor': parser.error('--require-gmail 只用於 doctor')
    if args.no_open and args.command not in ('open','webapp'): parser.error('--no-open 只用於開啟 Webapp')
    if args.command=='smoke' and not args.offline: parser.error('smoke 需要 --offline')
    if args.offline and args.command!='smoke': parser.error('--offline 只用於 smoke')
    if (args.dry_run or args.destination) and args.command!='migrate-profile':
        parser.error('--dry-run 和 --destination 只用於 migrate-profile')
    try:
        if args.command=='migrate-profile':
            if sys.platform!='linux':
                raise ValueError('migrate-profile 目前支援 Linux／WSL。')
            return profile_migration.migrate(config_path(resolve=False), load_config,
                                             destination=args.destination, dry_run=args.dry_run)
        path=config_path()
        if sys.platform=='linux' and path.parent.is_dir():
            with profile_migration.launch_guard(path, load_config) as config:
                return run_command(args, path, config)
        return run_command(args, path, load_config(path))
    except (ValueError, OSError, ImportError, subprocess.TimeoutExpired) as exc:
        if args.command == 'doctor':
            failure = {'schema': 1, 'ready': False, 'checks': {
                'configuration': {'status': 'fail', 'detail': 'configuration_or_engine_unavailable'}}}
            print(json.dumps(failure) if args.json else 'Wisp：無法檢查設定或引擎。')
            return 1
        if isinstance(exc, subprocess.TimeoutExpired):
            print('Wisp：啟動狀態尚未確認。請先執行 wisp status；不自動重啟或重送工作。',file=sys.stderr)
            return 124
        print(f'Wisp：{exc}',file=sys.stderr); return 1



def run_command(args, path, config):
    if args.app_mode or args.command in ('native-app', 'install-desktop'):
        if not native_linux():
            raise ValueError('install-desktop 目前支援原生 Linux 桌面。')
        if __package__:
            from . import app_mode
        else:
            import app_mode
        if args.command == 'install-desktop':
            return app_mode.install_desktop()
        if __package__:
            from . import native_desktop
        else:
            import native_desktop
        return app_mode.open_app(config, lambda cfg: native_desktop.launch(cfg, engine_env(cfg)),
                                 native_only=args.command == 'native-app')
    if args.command == 'doctor' and sys.platform == 'linux':
        if __package__:
            from .host_doctor import diagnose
        else:
            from host_doctor import diagnose
        report = diagnose(config, engine_env(config))
        gmail = report['capabilities']['gmail_oauth']
        if args.require_gmail and not gmail['ready']:
            report['ready'] = False
        if args.json:
            print(json.dumps(report, ensure_ascii=False))
            return 0 if report['ready'] else 1
        print(f'Wisp {VERSION}\n設定：{path}\nHermes 資料：{config["hermes_home"]}')
        if config.get('desktop'):
            print(f'wisp open：Desktop（Hermes {config["desktop"]["version"]}）')
        for name, item in report['checks'].items():
            print(f"{name}  {item['status']}  {item['detail']}")
        print(f"Gmail OAuth  {gmail['state']}（本機授權檢查）")
        engine_version = report['checks']['engine']['detail']
        if report['checks']['engine']['status'] == 'ok' and engine_version not in ENGINE_VERSIONS:
            print('此 Hermes 版本未列入實測範圍。', file=sys.stderr)
        if config.get('desktop') and config['desktop']['version'] != report['checks']['engine']['detail']:
            print('桌面與後端版本不同。', file=sys.stderr)
        # Existing launcher-only installations can still diagnose Hermes.
        # A configured development profile must pass every readiness check.
        installed = (Path(config['hermes_home']) / 'plugins/wisp-core').exists()
        unsafe = any(item['status'] == 'fail' for item in report['checks'].values())
        return int(unsafe or ((installed or args.require_gmail) and not report['ready']))
    if args.command == 'doctor' and args.json:
        print(json.dumps({'schema': 1, 'ready': False, 'checks': {
            'platform': {'status': 'fail', 'detail': 'requires_native_linux'}}}))
        return 1
    if args.command=='smoke':
        plugin=Path(config['hermes_home'])/'plugins/wisp-core'
        return subprocess.call([sys.executable,'-I','-B',str(Path(__file__).with_name('smoke.py')),str(plugin)])
    if args.command=='desktop' or (args.command=='open' and config.get('desktop') and not args.no_open):
        return open_desktop(config)
    if args.command in ('open','webapp','prepare'):
        dist=config.get('webapp_dist')
        if dist and not (Path(dist)/'index.html').is_file():
            raise ValueError('設定的 Webapp 成品不存在；請恢復該成品，不會修改原 Hermes 安裝。')
    if args.command=='prepare':
        env=engine_env(config)
        probe=subprocess.run([config['hermes'],'--version'],env=env,capture_output=True,
                             text=True,encoding='utf-8',errors='replace',timeout=15)
        if probe.returncode and 'no dependency environment is committed' in probe.stdout+probe.stderr:
            print('首次準備這個 Wisp profile 的官方 Hermes 依賴；不搬動原登入。',flush=True)
            repair=subprocess.run([config['hermes'],'pm','repair'],env=env,capture_output=True,
                                  text=True,encoding='utf-8',errors='replace',timeout=1200)
            print(safe_output(repair.stdout+repair.stderr),end='')
            if repair.returncode: return repair.returncode
            probe=subprocess.run([config['hermes'],'--version'],env=env,capture_output=True,
                                 text=True,encoding='utf-8',errors='replace',timeout=15)
        if probe.returncode:
            print(safe_output(probe.stdout+probe.stderr),end=''); return probe.returncode
        if config.get('webapp_dist'):
            print('依賴可用，已指定預建的 Webapp，不需建置。'); return 0
        print('準備官方 Webapp 成品；首次可能下載依賴，請稍候。',flush=True)
    command={'open':['webapp','--skip-build'], 'webapp':['webapp','--skip-build'], 'status':['webapp','--status'],
             'doctor':['--version'], 'prepare':['webapp','--build-only']}[args.command]
    if args.no_open: command.append('--no-open')
    result=subprocess.run([config['hermes'],*command],env=engine_env(config),
                          capture_output=True,text=True,encoding='utf-8',errors='replace',
                          timeout=15 if args.command=='doctor' else 1200 if args.command=='prepare' else 120)
    if args.command=='doctor':
        print(f'Wisp {VERSION}\n設定：{path}\nHermes 資料：{config["hermes_home"]}')
        desktop=config.get('desktop')
        print(f'預設入口：Desktop（Hermes {desktop["version"]}）' if desktop else '預設入口：Webapp')
        print('診斷只查版本與路徑，不啟動模型或變更登入。')
    output=result.stdout+result.stderr
    print(output if args.no_open else safe_output(output),end='' if output.endswith('\n') else '\n')
    if args.command=='doctor' and result.returncode==0:
        if not any(v in output for v in ENGINE_VERSIONS):
            print(f'此 Hermes 版本未列入實測範圍（{", ".join(ENGINE_VERSIONS)}）。',file=sys.stderr)
        if config.get('desktop') and config['desktop']['version'] not in output:
            print('桌面與後端版本不同；請先對齊版本再更新入口。',file=sys.stderr)
    return result.returncode


def native_linux():
    return (sys.platform == 'linux' and not os.environ.get('WSL_DISTRO_NAME')
            and 'microsoft' not in platform.release().lower())


if __name__ == '__main__': raise SystemExit(main())
