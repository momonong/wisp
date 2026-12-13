#!/usr/bin/env python3
"""Build and verify the Wisp Android preview with a persistent local signing key."""

import argparse
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen
from xml.etree import ElementTree
from zipfile import ZIP_STORED, ZipFile


ROOT = Path(__file__).resolve().parent
PREVIEW_ALIAS = 'androiddebugkey'
PASSWORD_ENV = 'WISP_ANDROID_KEYSTORE_PASSWORD'
ANDROID = '{http://schemas.android.com/apk/res/android}'
DEFAULT_UPDATE_FEED = 'https://momonong.me/sites/wisp/android/latest.json'


def release_version(apk):
    manifest = ElementTree.parse(ROOT / 'AndroidManifest.xml').getroot()
    version = manifest.get(ANDROID + 'versionName')
    code = int(manifest.get(ANDROID + 'versionCode'))
    if not re.fullmatch(r'[0-9]{1,6}(\.[0-9]{1,6}){2}', version) or not 1 <= code <= 2100000000:
        raise SystemExit('Use a three-part numeric versionName and a valid versionCode.')
    filename = f'Wisp-Android-{version}.apk'
    if apk.name != filename:
        raise SystemExit(f'Name the APK {filename} when emitting an update manifest.')
    return {'versionCode': code, 'versionName': version, 'file': filename}


# The mobile client uses the gateway's existing WebSocket protocol. Pin build
# inputs so Windows signing and Linux verification package the same libraries.
MAVEN_ARTIFACTS = {
    'org/java-websocket/Java-WebSocket/1.6.0/Java-WebSocket-1.6.0.jar':
        'eae29213e4f16515639c28957200f011b3967fffcada1962cf0255d24919c22f',
    'org/slf4j/slf4j-api/2.0.16/slf4j-api-2.0.16.jar':
        'a12578dde1ba00bd9b816d388a0b879928d00bab3c83c240f7013bf4196c579a',
}


def mobile_libraries():
    cache = Path(os.environ.get('WISP_ANDROID_DEPENDENCIES') or Path.home() / '.cache/wisp-android')
    cache.mkdir(parents=True, exist_ok=True)
    paths = []
    for artifact, digest in MAVEN_ARTIFACTS.items():
        path = cache / Path(artifact).name
        if not path.exists():
            with urlopen('https://repo.maven.apache.org/maven2/' + artifact, timeout=30) as response:
                data = response.read(1024 * 1024)
            if hashlib.sha256(data).hexdigest() != digest:
                raise SystemExit('Android dependency download digest mismatch: ' + path.name)
            with tempfile.NamedTemporaryFile(dir=cache, delete=False) as temp:
                temp.write(data)
            os.replace(temp.name, path)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise SystemExit('Android dependency cache digest mismatch: ' + path.name)
        paths.append(path)
    return paths


def build(args):
    release = None
    if args.emit_latest:
        if args.emit_latest.name != 'latest.json':
            raise SystemExit('Name the update manifest latest.json.')
        if not args.preview_keystore.is_file():
            raise SystemExit('An existing signing key is required to build an update.')
        release = release_version(args.output)
    suffix = '.exe' if os.name == 'nt' else ''
    java, javac, keytool = (args.java_home / 'bin' / (name + suffix) for name in ('java', 'javac', 'keytool'))
    aapt2, zipalign = (args.build_tools / (name + suffix) for name in ('aapt2', 'zipalign'))
    d8 = args.build_tools / 'lib/d8.jar'
    signer = args.build_tools / 'lib/apksigner.jar'
    for path in (java, javac, keytool, aapt2, zipalign, d8, signer, args.android_jar):
        if not path.is_file():
            raise SystemExit(f'Android build dependency missing: {path}')

    password = os.environ.get(PASSWORD_ENV) or getpass('Android preview keystore password: ')
    if not password:
        raise SystemExit('A keystore password is required.')
    signing_env = {**os.environ, PASSWORD_ENV: password}
    if not args.preview_keystore.exists():
        args.preview_keystore.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([keytool, '-genkeypair', '-keystore', args.preview_keystore, '-storetype', 'PKCS12',
                        '-alias', PREVIEW_ALIAS, '-storepass:env', PASSWORD_ENV, '-keypass:env', PASSWORD_ENV,
                        '-keyalg', 'RSA', '-keysize', '2048', '-validity', '10000',
                        '-dname', 'CN=Wisp Android Preview,O=Wisp'], check=True, env=signing_env)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    feed = urlsplit(args.update_feed)
    if (feed.scheme != 'https' or not feed.hostname or feed.username is not None or feed.password is not None
            or feed.query or feed.fragment or not feed.path.endswith('/latest.json')):
        raise SystemExit('Use an HTTPS URL ending in /latest.json for the update feed.')
    with tempfile.TemporaryDirectory(prefix='wisp-android-', dir=args.output.parent) as temporary:
        stage = Path(temporary)
        shutil.copytree(ROOT / 'res', stage / 'res')
        drawable = stage / 'res/drawable-nodpi'
        drawable.mkdir()
        shutil.copyfile(ROOT.parent / 'pwa/wisp-icon-192.png', drawable / 'wisp_icon.png')
        compiled, unsigned, aligned, signed = (stage / name for name in
                                                   ('res.zip', 'unsigned.apk', 'aligned.apk', 'signed.apk'))
        classes, generated, dex = (stage / name for name in ('classes', 'generated', 'dex'))
        for directory in (classes, generated, dex):
            directory.mkdir()
        subprocess.run([aapt2, 'compile', '--dir', stage / 'res', '-o', compiled], check=True)
        subprocess.run([aapt2, 'link', '-I', args.android_jar, '--manifest', ROOT / 'AndroidManifest.xml',
                        '--java', generated, '-o', unsigned, compiled], check=True)
        (generated / 'UpdateSource.java').write_text(
            'package me.momonong.wisp;\nfinal class UpdateSource {\n'
            f'    static final String MANIFEST = {json.dumps(args.update_feed)};\n'
            '    private UpdateSource() {}\n}\n', encoding='utf-8')
        libraries = mobile_libraries()
        sources = sorted((*ROOT.joinpath('src').rglob('*.java'), *generated.rglob('*.java')))
        subprocess.run([javac, '-encoding', 'UTF-8', '--release', '8', '-cp', os.pathsep.join(map(str, (args.android_jar, *libraries))),
                        '-d', classes, *sources], check=True)
        subprocess.run([java, '-cp', d8, 'com.android.tools.r8.D8', '--lib', args.android_jar,
                        '--min-api', '26', '--output', dex, *sorted(classes.rglob('*.class')), *libraries], check=True)
        with ZipFile(unsigned, 'a', compression=ZIP_STORED) as apk:
            apk.write(dex / 'classes.dex', 'classes.dex')
            for notice in sorted((ROOT / 'licenses').glob('*.txt')):
                apk.write(notice, 'META-INF/wisp-licenses/' + notice.name)
        subprocess.run([zipalign, '-f', '4', unsigned, aligned], check=True)
        subprocess.run([java, '-jar', signer, 'sign', '--ks', args.preview_keystore, '--ks-key-alias', PREVIEW_ALIAS,
                        '--ks-pass', f'env:{PASSWORD_ENV}', '--key-pass', f'env:{PASSWORD_ENV}',
                        '--out', signed, aligned], check=True, env=signing_env)
        subprocess.run([java, '-jar', signer, 'verify', '--verbose', '--print-certs', signed], check=True)
        subprocess.run([zipalign, '-c', '4', signed], check=True)
        signed.replace(args.output)
    if release is not None:
        release['sha256'] = hashlib.sha256(args.output.read_bytes()).hexdigest()
        release['size'] = args.output.stat().st_size
        args.emit_latest.parent.mkdir(parents=True, exist_ok=True)
        args.emit_latest.write_text(json.dumps(release, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--java-home', type=Path, required=True)
    cli.add_argument('--build-tools', type=Path, required=True)
    cli.add_argument('--android-jar', type=Path, required=True)
    cli.add_argument('--preview-keystore', type=Path, required=True,
                     help='Local preview key file outside Git. Reuse it for later APK updates.')
    cli.add_argument('--output', type=Path, required=True)
    cli.add_argument('--update-feed', default=DEFAULT_UPDATE_FEED)
    cli.add_argument('--emit-latest', type=Path, help='Write metadata for the APK built by this command.')
    build(cli.parse_args())
