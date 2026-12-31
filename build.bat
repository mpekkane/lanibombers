@echo off
setlocal

REM ---- Config ----
set PY=python
set PI=%PY% -m PyInstaller

REM ---- Verify the dependency used by optional DMX lighting ----
if "%1"=="clean" goto clean
%PY% -c "from pyenttec import DMXConnection"
if errorlevel 1 (
    echo Missing DMX build dependency. Install dependencies with:
    echo   %PY% -m pip install -r requirements-win.txt
    goto failed
)

REM ---- Target dispatcher ----
if "%1"=="" goto all
if "%1"=="all" goto all
if "%1"=="init" goto init
if "%1"=="complete" goto complete
if "%1"=="server-init" goto server_init
if "%1"=="server-all" goto server_all
if "%1"=="server" goto server
if "%1"=="client-init" goto client_init
if "%1"=="client-all" goto client_all
if "%1"=="client" goto client
if "%1"=="map-editor" goto map_editor
if "%1"=="clean" goto clean

echo Unknown target: %1
goto failed

REM ---- Targets ----

:all
call "%~f0" server || exit /b 1
call "%~f0" client || exit /b 1
call "%~f0" map-editor || exit /b 1
goto end

:init
call "%~f0" server-init || exit /b 1
call "%~f0" client-init || exit /b 1
goto end

:complete
call "%~f0" init || exit /b 1
call "%~f0" all || exit /b 1
goto end

:server_all
call "%~f0" server-init || exit /b 1
goto server

:server_init
echo === Building server (init) ===
%PI% --onefile --windowed --name "server" --icon "server.ico" --additional-hooks-dir "pyinstaller_hooks" --add-data "cfg;cfg" --add-data "assets;assets" --add-data "common/room_templates;common/room_templates" server.py
exit /b %errorlevel%

:server
echo === Building server (spec) ===
%PI% server.spec
exit /b %errorlevel%

:client_all
call "%~f0" client-init || exit /b 1
goto client

:client_init
echo === Building client (init) ===
%PI% --onefile --windowed --name "gui_client" --icon "client.ico" --additional-hooks-dir "pyinstaller_hooks" --add-data "cfg;cfg" --add-data "assets;assets" gui_client.py
exit /b %errorlevel%

:client
echo === Building client (spec) ===
%PI% gui_client.spec
exit /b %errorlevel%

:map_editor
echo === Building map editor (spec) ===
%PI% map_editor.spec
exit /b %errorlevel%

:clean
echo === Cleaning build artifacts ===
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
goto end

:failed
endlocal
exit /b 1

:end
endlocal
exit /b 0
