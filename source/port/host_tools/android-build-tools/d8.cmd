@echo off
setlocal enabledelayedexpansion

set "PROG_DIR=%~dp0"
set "JAR_PATH=%PROG_DIR%d8.jar"
if not exist "%JAR_PATH%" (
    set "JAR_PATH=%PROG_DIR%lib\d8.jar"
)
if not exist "%JAR_PATH%" (
    echo d8.cmd: can't find d8.jar 1>&2
    exit /b 1
)

set "JAVA_EXE=java"
if defined JAVA_HOME (
    if exist "%JAVA_HOME%\bin\java.exe" (
        set "JAVA_EXE=%JAVA_HOME%\bin\java.exe"
    )
)

set "DEFAULT_MX=-Xmx2G"
set "JAVA_OPTS="

:parse_jopts
set "ARG1=%~1"
if not defined ARG1 goto run_d8
if "!ARG1:~0,2!"=="-J" (
    set "OPT=!ARG1:~2!"
    set "JAVA_OPTS=!JAVA_OPTS! -!OPT!"
    if /i "!OPT:~0,3!"=="Xmx" set "DEFAULT_MX="
    shift
    goto parse_jopts
)

:run_d8
if defined DEFAULT_MX (
    set "JAVA_OPTS=%JAVA_OPTS% %DEFAULT_MX%"
)

"%JAVA_EXE%" %JAVA_OPTS% -cp "%JAR_PATH%" com.android.tools.r8.D8 %*
exit /b %ERRORLEVEL%
