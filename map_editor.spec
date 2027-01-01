# -*- mode: python ; coding: utf-8 -*-

import sys


a = Analysis(
    ['map_editor.py'],
    datas=[('assets/sprites', 'assets/sprites')],
    hookspath=['pyinstaller_hooks'],
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='map_editor',
    console=False,
    icon='map_editor.ico' if sys.platform == 'win32' else None,
)
