@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul 2>&1
title Video Downloader
cd /d "%~dp0"

set "PYEXE=runtime\python\python.exe"
set "YTDLP=bin\yt-dlp.exe"
set "FFMPEG=bin\ffmpeg.exe"
set "DENO=bin\deno.exe"
set "PORT=8756"

echo.
echo   ============================================
echo      Video Downloader  -  first run setup
echo   ============================================
echo.

if not exist bin mkdir bin
if not exist runtime mkdir runtime

where curl >nul 2>&1
if errorlevel 1 (
  echo   [!] curl not found. Windows 10 build 1803 or newer is required.
  pause
  exit /b 1
)

rem ---------- 1) yt-dlp ----------
if not exist "%YTDLP%" (
  echo   [1/4] Downloading the download engine ... please wait
  curl -L --fail --retry 3 --retry-delay 2 -o "%YTDLP%" "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
  if not exist "%YTDLP%" goto neterr
) else (
  echo   [1/4] Engine found. Checking for updates ...
  "%YTDLP%" -U >nul 2>&1
)

rem ---------- 2) ffmpeg ----------
if not exist "%FFMPEG%" (
  echo   [2/4] Downloading ffmpeg ... about 200 MB, one time only
  curl -L --fail --retry 3 -o "%TEMP%\vdl-ffmpeg.zip" "https://github.com/yt-dlp/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip"
  if not exist "%TEMP%\vdl-ffmpeg.zip" (
    echo        First link failed, trying the backup link ...
    curl -L --fail --retry 2 -o "%TEMP%\vdl-ffmpeg.zip" "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
  )
  if not exist "%TEMP%\vdl-ffmpeg.zip" goto neterr
  echo        Unpacking ffmpeg ...
  if not exist "%TEMP%\vdl-ff" mkdir "%TEMP%\vdl-ff"
  tar -xf "%TEMP%\vdl-ffmpeg.zip" -C "%TEMP%\vdl-ff" >nul 2>&1
  if not exist "%TEMP%\vdl-ff\ffmpeg-master-latest-win64-gpl\bin\ffmpeg.exe" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Force '%TEMP%\vdl-ffmpeg.zip' '%TEMP%\vdl-ff'" >nul 2>&1
  )
  for /r "%TEMP%\vdl-ff" %%F in (ffmpeg.exe) do copy /y "%%F" "bin\ffmpeg.exe" >nul 2>&1
  for /r "%TEMP%\vdl-ff" %%F in (ffprobe.exe) do copy /y "%%F" "bin\ffprobe.exe" >nul 2>&1
  rmdir /s /q "%TEMP%\vdl-ff" >nul 2>&1
  del /q "%TEMP%\vdl-ffmpeg.zip" >nul 2>&1
  if not exist "%FFMPEG%" (
    echo   [!] ffmpeg could not be unpacked. Video+audio merging will not work.
  )
)

rem ---------- 3) python ----------
if not exist "%PYEXE%" (
  echo   [3/4] Setting up Python ... one time only
  curl -L --fail --retry 3 -o "%TEMP%\vdl-py.zip" "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"
  if not exist "%TEMP%\vdl-py.zip" goto neterr
  if not exist "runtime\python" mkdir "runtime\python"
  tar -xf "%TEMP%\vdl-py.zip" -C "runtime\python" >nul 2>&1
  if not exist "%PYEXE%" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Force '%TEMP%\vdl-py.zip' 'runtime\python'" >nul 2>&1
  )
  del /q "%TEMP%\vdl-py.zip" >nul 2>&1
  if not exist "%PYEXE%" (
    echo   [!] Python could not be set up. Check your internet connection.
    pause
    exit /b 1
  )
)

rem ---------- 4) deno (helps YouTube) ----------
if not exist "%DENO%" (
  echo   [4/4] Downloading the YouTube helper ... one time only
  curl -L --fail --retry 2 -o "%TEMP%\vdl-deno.zip" "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"
  if exist "%TEMP%\vdl-deno.zip" (
    if not exist "%TEMP%\vdl-dn" mkdir "%TEMP%\vdl-dn"
    tar -xf "%TEMP%\vdl-deno.zip" -C "%TEMP%\vdl-dn" >nul 2>&1
    if exist "%TEMP%\vdl-dn\deno.exe" copy /y "%TEMP%\vdl-dn\deno.exe" "bin\" >nul 2>&1
    rmdir /s /q "%TEMP%\vdl-dn" >nul 2>&1
    del /q "%TEMP%\vdl-deno.zip" >nul 2>&1
  )
)

echo.
echo   Starting ... the browser will open by itself.
echo   Keep this window open. To stop the program, close it.
echo.
set "PORT=%PORT%"
"%PYEXE%" server.py
echo.
echo   The program stopped.
pause
exit /b 0

:neterr
echo.
echo   [!] Download failed. Check your internet connection and run start.bat again.
pause
exit /b 1
