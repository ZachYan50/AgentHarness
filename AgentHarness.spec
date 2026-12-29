# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files,collect_dynamic_libs,copy_metadata
from pathlib import Path

root=Path(SPECPATH)
assets=[("scripts/agent.ico","."),("ui/dist","ui/dist"),("skills","skills"),("runtime","runtime")]
assets+=collect_data_files("uiautomation",include_py_files=False)
assets+=collect_dynamic_libs("uiautomation")
assets+=copy_metadata("mcp")
assets+=copy_metadata("mcp-types")
a=Analysis(["app.py"],pathex=[str(root)],binaries=[],datas=assets,
 hiddenimports=["win32timezone","webview.platforms.winforms","webview.platforms.edgechromium",
 "win32job","win32crypt","win32ui","comtypes.client","comtypes.gen","clr","pythonnet"],
 hookspath=[],hooksconfig={},runtime_hooks=[],
 excludes=["matplotlib","numpy","scipy","pandas","tkinter","IPython","pytest","notebook","webview.platforms.qt","webview.platforms.gtk","webview.platforms.cef"],
 noarchive=False,optimize=1)
# Browser automation launches an installed Edge or Chrome. Do not ship
# Playwright's browser installation scripts for any operating system.
a.datas = [
    entry for entry in a.datas
    if not Path(entry[0]).as_posix().startswith("playwright/driver/package/bin/")
]
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name="AgentHarness",debug=False,bootloader_ignore_signals=False,strip=False,
 upx=False,console=False,disable_windowed_traceback=False,argv_emulation=False,target_arch=None,
 codesign_identity=None,entitlements_file=None,icon="scripts/agent.ico", version=str(root / "scripts/windows-version.txt"))
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name="AgentHarness")
