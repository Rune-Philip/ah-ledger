@echo off
rem Copies new scans from the AH Ledger addon to Documents\AH Ledger\Scans and sends them to your server.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ah-ledger.ps1" -Scans
if errorlevel 1 pause
