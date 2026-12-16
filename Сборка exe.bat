@echo off
rem Собирает Яйцечист.exe (нужны: pip install pywebview pystray pillow pyinstaller)
rem пути абсолютные: при --specpath относительные считаются от папки spec
chcp 65001 >nul
cd /d "%~dp0"
if not exist "%TEMP%\gameboost-build" mkdir "%TEMP%\gameboost-build"
rem сведения о файле (версия, название, автор): exe без них антивирусы чаще принимают за вирус
python -c "import re,sys;v=re.search(r'^VERSION = \"([\d.]+)\"',open(sys.argv[1],encoding='utf-8').read(),re.M)[1];t=tuple(map(int,v.split('.')))+(0,);s=lambda k,x:f'StringStruct(\"{k}\",\"{x}\")';open(sys.argv[2],'w',encoding='utf-8').write(f'VSVersionInfo(ffi=FixedFileInfo(filevers={t},prodvers={t},mask=0x3f,flags=0x0,OS=0x40004,fileType=0x1,subtype=0x0,date=(0,0)),kids=[StringFileInfo([StringTable(\"041904B0\",[{s(\"CompanyName\",\"fggtf24-cyber\")},{s(\"FileDescription\",\"Яйцечист — очистка и ускорение Windows\")},{s(\"FileVersion\",v)},{s(\"InternalName\",\"Yaytsechist\")},{s(\"LegalCopyright\",\"fggtf24-cyber\")},{s(\"OriginalFilename\",\"Yaytsechist.exe\")},{s(\"ProductName\",\"Яйцечист\")},{s(\"ProductVersion\",v)}])]),VarFileInfo([VarStruct(\"Translation\",[0x419,1200])])])')" "%~dp0gameboost.py" "%TEMP%\gameboost-build\version.txt" || exit /b 1
python -m PyInstaller --noconfirm --onefile --windowed --name Яйцечист --icon "%~dp0icon.ico" ^
  --version-file "%TEMP%\gameboost-build\version.txt" ^
  --add-data "%~dp0ui.html;." --add-data "%~dp0fonts;fonts" --add-data "%~dp0icon.ico;." ^
  --hidden-import pystray._win32 --distpath "%~dp0." ^
  --exclude-module numpy --exclude-module setuptools --exclude-module pkg_resources --exclude-module yaml ^
  --exclude-module PIL.AvifImagePlugin --exclude-module PIL.WebPImagePlugin --exclude-module PIL.ImageCms ^
  --workpath "%TEMP%\gameboost-build" --specpath "%TEMP%\gameboost-build" "%~dp0gameboost.py"
pause
