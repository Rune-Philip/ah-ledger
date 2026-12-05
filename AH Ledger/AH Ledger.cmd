@echo off
rem Double-click to start AH Ledger. Keep it open while you play; it closes after WoW closes.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ah-ledger.ps1"
if errorlevel 1 pause
