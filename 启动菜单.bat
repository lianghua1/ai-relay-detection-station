@echo off
chcp 65001 >nul
cd /d "%~dp0"
:menu
cls
echo ================= 检测站 =================
echo   0  报告中心网站 (一键全检 + 所有项目报告汇总)  ^<-- 主入口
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
echo   S  拉取 / 更新上游检测项目（也可在报告中心右上角「上游」操作）
echo   ★  帮到你请点个 Star: github.com/lianghua1/ai-relay-detection-station
echo   Q  exit
echo ==========================================
set /p n=Select: 
if "%n%"=="0" goto station
if "%n%"=="1" call "01-fingerprint\dubias\启动.bat"
if "%n%"=="2" call "01-fingerprint\ModelTrace\启动.bat"
if "%n%"=="3" call "01-fingerprint\meow\启动.bat"
if "%n%"=="4" call "02-hybrid\LLMprobe-engine\启动.bat"
if "%n%"=="5" call "02-hybrid\ccfingerprint\启动.bat"
if "%n%"=="6" call "03-protocol\veridrop\启动.bat"
if "%n%"=="7" call "03-protocol\veridrop\启动Web.bat"
if "%n%"=="8" call "03-protocol\casbin-gateway\启动.bat"
if "%n%"=="9" call "04-audit\api-relay-audit\启动.bat"
if "%n%"=="10" call "04-audit\julius\启动.bat"
if "%n%"=="11" call "05-others\stealthprint\启动.bat"
if "%n%"=="12" call "05-others\relaycheck\启动.bat"
if "%n%"=="13" call "05-others\model-provenance-kit\启动.bat"
if /i "%n%"=="S" goto setup
if /i "%n%"=="Q" exit /b
if "%n%"=="exit" exit /b
goto menu

:station
call "%~dp0报告中心\启动.bat"
goto menu

:setup
call "%~dp0scripts\setup-upstreams.bat"
goto menu
