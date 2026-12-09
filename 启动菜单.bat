@echo off
chcp 65001 >nul
cd /d "%~dp0"
:menu
cls
echo ================= 检测站 =================
echo   0  报告中心网站 (所有项目报告汇总 + 网页发起检测)  ^<-- 主入口
echo.
echo  1  dubias Web + CLI    (3.5k, integer fingerprint)
echo  2  ModelTrace          (2.3k, 7860 web)
echo  3  meow                (1.5k, 8765 web)
echo  4  LLMprobe-engine     (96 probes)
echo  5  ccfingerprint       (drift monitoring)
echo  6  veridrop CLI        (811)
echo  7  veridrop Web        (8000)
echo  8  casbin-gateway      (Go probe, A-F grade)
echo  9  api-relay-audit     (939)
echo 10  julius              (Go, identify upstream)
echo 11  stealthprint
echo 12  relaycheck
echo 13  model-provenance-kit (needs torch)
echo.
echo   S  拉取 / 更新上游检测项目
echo   ★  帮到你请点个 Star: github.com/lianghua1/ai-relay-detection-station
echo   Q  退出
echo ==========================================
set /p n=Select: 
if "%n%"=="0" goto station
if "%n%"=="1" call :run "01-fingerprint\dubias\启动.bat" "dubias"
if "%n%"=="2" call :run "01-fingerprint\ModelTrace\启动.bat" "ModelTrace"
if "%n%"=="3" call :run "01-fingerprint\meow\启动.bat" "meow"
if "%n%"=="4" call :run "02-hybrid\LLMprobe-engine\启动.bat" "LLMprobe-engine"
if "%n%"=="5" call :run "02-hybrid\ccfingerprint\启动.bat" "ccfingerprint"
if "%n%"=="6" call :run "03-protocol\veridrop\启动.bat" "veridrop"
if "%n%"=="7" call :run "03-protocol\veridrop\启动Web.bat" "veridrop Web"
if "%n%"=="8" call :run "03-protocol\casbin-gateway\启动.bat" "casbin-gateway"
if "%n%"=="9" call :run "04-audit\api-relay-audit\启动.bat" "api-relay-audit"
if "%n%"=="10" call :run "04-audit\julius\启动.bat" "julius"
if "%n%"=="11" call :run "05-others\stealthprint\启动.bat" "stealthprint"
if "%n%"=="12" call :run "05-others\relaycheck\启动.bat" "relaycheck"
if "%n%"=="13" call :run "05-others\model-provenance-kit\启动.bat" "model-provenance-kit"
if /i "%n%"=="S" call :setup
if /i "%n%"=="Q" exit /b
if "%n%"=="exit" exit /b
goto menu

:station
call "%~dp0报告中心\启动.bat"
goto menu

:run
if exist "%~1" (
  call "%~1"
) else (
  echo.
  echo [提示] 未找到 %~2 的启动脚本。
  echo        请先运行 scripts\setup-upstreams.bat 拉取上游检测项目。
  echo.
  pause
)
goto menu

:setup
call "%~dp0scripts\setup-upstreams.bat"
goto menu