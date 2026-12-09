"""Build Wisp on Windows from an existing Electron and Hermes Desktop build."""
import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile

WISP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WISP))
from launcher import VERSION
from native_desktop import write_package


def set_executable_icon(executable, png):
    # A PNG-backed Windows icon group, also used as the desktop's relaunch icon.
    width, height = struct.unpack_from('>II', png, 16)
    if not png.startswith(b'\x89PNG\r\n\x1a\n') or not 0 < width < 256 or not 0 < height < 256:
        raise ValueError('Expected the bundled Wisp icon PNG below 256 px.')
    item = (width, height, 0, 0, 1, 32, len(png))
    icon_header = struct.pack('<3H', 0, 1, 1)
    group = icon_header + struct.pack('<4B2HIH', *item, 50001)
    ico = icon_header + struct.pack('<4B2HII', *item, 22) + png
    (executable.parent / 'resources/icon.ico').write_bytes(ico)

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    begin, update, end = kernel.BeginUpdateResourceW, kernel.UpdateResourceW, kernel.EndUpdateResourceW
    begin.argtypes, begin.restype = [wintypes.LPCWSTR, wintypes.BOOL], wintypes.HANDLE
    update.argtypes, update.restype = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p, wintypes.DWORD
    ], wintypes.BOOL
    end.argtypes, end.restype = [wintypes.HANDLE, wintypes.BOOL], wintypes.BOOL
    resource = begin(str(executable), False)
    if not resource:
        raise ctypes.WinError(ctypes.get_last_error())
    for kind, ident, data in ((3, 50001, png), (14, 1, group)):
        if not update(resource, kind, ident, 1033, ctypes.create_string_buffer(data), len(data)):
            error = ctypes.get_last_error()
            end(resource, True)
            raise ctypes.WinError(error)
    if not end(resource, False):
        raise ctypes.WinError(ctypes.get_last_error())


def build(engine, output):
    if os.name != 'nt' or output.exists() or not output.parent.is_dir():
        raise ValueError('Choose a new Windows package path within an existing directory.')
    desktop = engine / 'apps/desktop'
    runtime = desktop / 'node_modules/electron/dist'
    renderer = desktop / 'release/win-unpacked/resources/app.asar.unpacked/dist'
    required = (runtime/'electron.exe', renderer/'electron-main.mjs', renderer/'electron-preload.js',
                renderer/'index.html', renderer/'preview-guest-preload.js')
    if not all(path.is_file() for path in required):
        raise ValueError('Prepare the pinned Windows Hermes Desktop build first.')
    with tempfile.TemporaryDirectory(prefix='.wisp-package-', dir=output.parent) as temp:
        package = Path(temp) / 'Wisp'
        shutil.copytree(runtime, package)
        executable = package / 'Wisp.exe'
        (package / 'electron.exe').rename(executable)
        write_package(package/'resources/app', renderer, VERSION, copy_bundle=True)
        set_executable_icon(executable, (WISP/'pwa/wisp-icon-192.png').read_bytes())
        package.rename(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        build(args.engine.resolve(strict=True), args.output.absolute())
    except (ValueError, OSError) as error:
        parser.exit(1, f'Wisp Desktop: {error}\n')
    print(args.output.absolute() / 'Wisp.exe')
