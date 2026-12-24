@echo off
REM ==============================================================================
REM Windows Task Scheduler Installer for IPO Tracker & GMP Alert System
REM Creates 2 scheduled tasks:
REM   1. IPO_Tracker_Morning_8AM    -> Runs daily at 08:00 AM IST
REM   2. IPO_Tracker_Reminder_1230PM-> Runs daily at 12:30 PM IST
REM   3. IPO_Tracker_Reminder_330PM -> Runs daily at 03:30 PM IST
REM   4. IPO_Tracker_Allotment_10PM -> Runs daily at 10:00 PM IST
REM ==============================================================================

echo ====================================================================
echo  Setting up Windows Task Scheduler for Indian IPO Tracker...
echo ====================================================================

REM Locate python executable
for /f "delims=" %%i in ('where python') do set PYTHON_EXE=%%i & goto :found_python
:found_python

if not defined PYTHON_EXE (
    echo [ERROR] Python was not found in your PATH! Please install Python.
    pause
    exit /b 1
)

set SCRIPT_DIR=%~dp0
set RUN_NOW_CMD=\"%PYTHON_EXE%\" \"%SCRIPT_DIR%main.py\" --run-now --skip-if-already-dispatched
set REMINDER_CMD=\"%PYTHON_EXE%\" \"%SCRIPT_DIR%main.py\" --run-reminder --skip-if-already-dispatched
set AFTERNOON_CMD=\"%PYTHON_EXE%\" \"%SCRIPT_DIR%main.py\" --run-afternoon-reminder --skip-if-already-dispatched
set ALLOTMENT_CMD=\"%PYTHON_EXE%\" \"%SCRIPT_DIR%main.py\" --check-allotment

echo Python Path: %PYTHON_EXE%
echo Project Dir: %SCRIPT_DIR%
echo.

echo Registering Task 1: IPO_Tracker_Morning_8AM (08:00 AM Daily)...
schtasks /create /tn "IPO_Tracker_Morning_8AM" /tr "%RUN_NOW_CMD%" /sc daily /st 08:00 /f
if %ERRORLEVEL% equ 0 (
    echo [OK] Morning 8:00 AM task registered successfully!
) else (
    echo [WARNING] Failed to register morning task. You may need to Run as Administrator.
)

echo.
echo Registering Task 2: IPO_Tracker_Reminder_1230PM (12:30 PM Daily)...
schtasks /create /tn "IPO_Tracker_Reminder_1230PM" /tr "%REMINDER_CMD%" /sc daily /st 12:30 /f
if %ERRORLEVEL% equ 0 (
    echo [OK] Midday 12:30 PM task registered successfully!
) else (
    echo [WARNING] Failed to register 12:30 PM task. You may need to Run as Administrator.
)

echo.
echo Registering Task 3: IPO_Tracker_Reminder_330PM (03:30 PM Daily)...
schtasks /create /tn "IPO_Tracker_Reminder_330PM" /tr "%AFTERNOON_CMD%" /sc daily /st 15:30 /f
if %ERRORLEVEL% equ 0 (
    echo [OK] Final 3:30 PM task registered successfully!
) else (
    echo [WARNING] Failed to register 3:30 PM task. You may need to Run as Administrator.
)

echo.
echo Registering Task 4: IPO_Tracker_Allotment_10PM (10:00 PM Daily)...
schtasks /create /tn "IPO_Tracker_Allotment_10PM" /tr "%ALLOTMENT_CMD%" /sc daily /st 22:00 /f
if %ERRORLEVEL% equ 0 (
    echo [OK] Nightly 10:00 PM allotment task registered successfully!
) else (
    echo [WARNING] Failed to register allotment task. You may need to Run as Administrator.
)

echo.
echo Configuring power and wake settings...
powershell -Command "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -WakeToRun -StartWhenAvailable; Set-ScheduledTask -TaskName 'IPO_Tracker_Morning_8AM' -Settings $s; Set-ScheduledTask -TaskName 'IPO_Tracker_Reminder_1230PM' -Settings $s; Set-ScheduledTask -TaskName 'IPO_Tracker_Reminder_330PM' -Settings $s; Set-ScheduledTask -TaskName 'IPO_Tracker_Allotment_10PM' -Settings $s" >nul 2>&1
echo ====================================================================
echo  Setup Complete! Your IPO Tracker will now run daily at:
echo   - 08:00 AM IST (Morning Alert for GMP ^> 10%%)
echo   - 12:30 PM IST (Midday Reminder Alert)
echo   - 03:30 PM IST (Final Reminder Alert before 4 PM HNI / 5 PM Retail)
echo   - 10:00 PM IST (Nightly Allotment Declaration Alert)
echo ====================================================================
pause
