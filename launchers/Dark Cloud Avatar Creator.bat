@echo off
cd /d "%~dp0ModManager"
where pyw >nul 2>&1 && (start "" pyw dcck_world.py --avatar & exit /b)
where pythonw >nul 2>&1 && (start "" pythonw dcck_world.py --avatar & exit /b)
echo Python 3 isn't installed yet. Run Setup_Chronicle.bat first (it offers to install it), then try again.
pause
