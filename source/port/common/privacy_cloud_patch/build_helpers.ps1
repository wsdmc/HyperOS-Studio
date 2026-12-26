param(
    [string] $Jdk = 'C:/Program Files/Java/jdk-17',
    [string] $AndroidJar = 'E:/MIO/OnePlus13-HyperOS4-work/automation/OnePlus13-Port-Script/host_tools/android-sdk37/android.jar',
    [string] $D8 = 'C:/Users/a1510/AppData/Local/Android/Sdk/build-tools/37.0.0/lib/d8.jar',
    [string] $Apktool = 'E:/MIO/OnePlus13-HyperOS4-work/automation/OnePlus13-Port-Script/host_tools/apktool_3.0.3.jar'
)
$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$buildRoot = Join-Path $taskRoot 'helper-build'
foreach ($part in @('classes','dex','tool','tests')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $buildRoot $part) | Out-Null
}
$javac = Join-Path $Jdk 'bin/javac.exe'
$java = Join-Path $Jdk 'bin/java.exe'
& $javac -encoding UTF-8 -Xlint:-options -source 8 -target 8 -classpath $AndroidJar -d "$buildRoot/classes" "$taskRoot/helpers-src/org/oneplus13/port/securityui/BatteryPageDisplay.java"
if ($LASTEXITCODE -ne 0) { throw 'Helper javac failed' }
$helperClasses = @(Get-ChildItem -LiteralPath "$buildRoot/classes" -Filter '*.class' -Recurse | ForEach-Object { $_.FullName })
& $java -cp $D8 com.android.tools.r8.D8 --min-api 26 --lib $AndroidJar --output "$buildRoot/dex" @helperClasses
if ($LASTEXITCODE -ne 0) { throw 'Helper D8 failed' }
& $javac -encoding UTF-8 -classpath $Apktool -d "$buildRoot/tool" "$taskRoot/DisassembleHelpers.java"
if ($LASTEXITCODE -ne 0) { throw 'Disassembler javac failed' }
& $java -cp "$buildRoot/tool;$Apktool" DisassembleHelpers "$buildRoot/dex/classes.dex" "$taskRoot/templates/battery"
if ($LASTEXITCODE -ne 0) { throw 'Helper disassembly failed' }
& $javac -encoding UTF-8 -classpath "$buildRoot/classes;$AndroidJar" -d "$buildRoot/tests" "$taskRoot/tests/BatterySampleTest.java"
if ($LASTEXITCODE -ne 0) { throw 'Sample test javac failed' }
& $java -cp "$buildRoot/classes;$buildRoot/tests;$AndroidJar" BatterySampleTest "$taskRoot/test-work/numeric"
if ($LASTEXITCODE -ne 0) { throw 'Sample tests failed' }
