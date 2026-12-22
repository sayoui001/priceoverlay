import os
import shutil

# used by build.bat
a = Analysis(['app.py'], datas=[('anchor.png', '.'), ('icon.ico', '.'), ('corner.png', '.'), ('runes.png', '.'), ('recipes.json', '.'), ('example-*.png', '.'), ('stash.json', '.')], excludes=['unittest', 'pydoc', 'PIL'])
a.binaries = [b for b in a.binaries if 'videoio_ffmpeg' not in b[0]]    # video codecs, not used
# no UPX: packed programs set off virus scanners. No uac_admin: it never needs administrator rights
look = dict(name='PriceOverlay', icon='icon.ico', console=False, upx=False)
pyz = PYZ(a.pure)
# One file: unpacks itself on every start. Not in Temp, where cleaners delete files ("Failed to import encodings module").
EXE(pyz, a.scripts, a.binaries, a.datas, runtime_tmpdir='%LOCALAPPDATA%\\PriceOverlay\\run', **look)
# The same as a zipped folder that never unpacks itself, for PCs where the one file does not start
folder = COLLECT(EXE(pyz, a.scripts, exclude_binaries=True, **look), a.binaries, a.datas, name='PriceOverlay-folder', upx=False)
shutil.make_archive(folder.name, 'zip', os.path.dirname(folder.name), os.path.basename(folder.name))
shutil.rmtree(folder.name)
