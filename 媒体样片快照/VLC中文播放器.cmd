@echo off
rem ============================================================
rem  VLC Simplified Chinese UI launcher (portable build)
rem  Double-click to open VLC, or drag a video file onto this
rem  file to play it with Chinese menus.
rem  Reason: VLC reads only the locale env var, so LC_ALL is
rem  required, otherwise the UI stays English.
rem ============================================================
set "LC_ALL=zh_CN"
set "LANG=zh_CN"
start "" "C:\Users\43594\.workbuddy\tools\vlc-portable\vlc-3.0.24\vlc.exe" --no-qt-privacy-ask --no-qt-updates-notif %*
