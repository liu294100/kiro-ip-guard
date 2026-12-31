# -*- mode: python ; coding: utf-8 -*-
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files

sys.path.insert(0, SPECPATH)
from ip_guard.features import MODEL_TRACE

is_mac = sys.platform == 'darwin'
icon = 'assets/kiro-ip-guard.icns' if is_mac else 'assets/kiro-ip-guard.ico'
datas, binaries, hiddenimports = collect_all('pystray')
datas += collect_data_files('certifi')
datas += [('assets', 'assets'), ('ip_guard/aitools/hubproc/hub.py', 'ip_guard/aitools/hubproc'),
          ('build_feat.cfg', '.')]
excludes = []
if MODEL_TRACE:
    from importlib.util import find_spec
    if find_spec('numpy') is None:
        raise SystemExit('ModelTrace requires NumPy; install requirements-build.txt first')
    datas += [('ip_guard/modeltrace/' + name, 'ip_guard/modeltrace') for name in ('unified_bank.json', 'LICENSE')]
else:
    excludes += ['ip_guard.model_trace', 'ip_guard.modeltrace', 'numpy']

print('ModelTrace:', 'enabled' if MODEL_TRACE else 'disabled')
a = Analysis(
    ['run_guard.py'],
    pathex=[SPECPATH],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='KiroIPGuard',
    console=False,
    icon=icon,
)
if is_mac:
    app = BUNDLE(exe, name='KiroIPGuard.app', icon=icon, bundle_identifier='KiroIPGuard')
