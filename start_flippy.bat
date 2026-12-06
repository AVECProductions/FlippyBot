@echo off
REM FLIPPY v2 — start everything locally (backend API + admin, v2 worker, frontend).
REM Database: %USERPROFILE%\FlippyData\flippy.sqlite3  (USE_LOCAL_DB=True in backend\.env and worker\.env)

cd /d "%~dp0"

start "FLIPPY backend" cmd /k "cd backend && python manage.py runserver 127.0.0.1:8000"
start "FLIPPY worker v2" cmd /k "cd worker && python main_v2.py"
start "FLIPPY frontend" cmd /k "cd frontend && npm run dev"

echo.
echo  Backend + admin : http://127.0.0.1:8000/  (admin lives at your ADMIN_URL path)
echo  Frontend        : http://localhost:5173/
echo  Worker logs     : worker\logs\worker_v2.log
echo.
