param(
    [string]$Repository = (Join-Path $PSScriptRoot 'PUIInstaller'),
    [string]$AndroidSdk = (Join-Path $env:LOCALAPPDATA 'Android\Sdk'),
    [string]$Jdk = (Join-Path $env:USERPROFILE '.gradle\jdks\eclipse_adoptium-21-amd64-windows.2'),
    [string]$Keys = (Join-Path $PSScriptRoot 'signing-aosp-testkey'),
    [switch]$SignOnly
)
$ErrorActionPreference = 'Stop'
$utf8 = [System.Text.UTF8Encoding]::new($false)
$project = (Resolve-Path -LiteralPath $Repository).Path
$buildTools = Join-Path $AndroidSdk 'build-tools\37.0.0'
$gradleFile = Join-Path $project 'composeApp\build.gradle.kts'
$gradleText = [System.IO.File]::ReadAllText($gradleFile)
if ($gradleText -notmatch 'applicationId\s*=\s*"com\.miui\.packageinstaller"') { throw 'Source applicationId is not com.miui.packageinstaller' }
$version = [regex]::Match($gradleText, 'versionName\s*=\s*"([^"]+)"').Groups[1].Value
$code = [regex]::Match($gradleText, 'versionCode\s*=\s*(\d+)').Groups[1].Value
if (!$version -or !$code) { throw 'Version not found' }
$env:JAVA_HOME = (Resolve-Path -LiteralPath $Jdk).Path
$env:ANDROID_SDK_ROOT = (Resolve-Path -LiteralPath $AndroidSdk).Path
[System.IO.File]::WriteAllText((Join-Path $project 'local.properties'), ('sdk.dir=' + $env:ANDROID_SDK_ROOT.Replace('\','/') + "`n"), $utf8)
if (!$SignOnly) {
    Push-Location -LiteralPath $project
    try {
        & .\gradlew.bat :composeApp:assembleRelease --console=plain --no-daemon --max-workers=4 *> (Join-Path $PSScriptRoot 'pui-build.log')
        if ($LASTEXITCODE -ne 0) { throw 'Gradle failed; see pui-build.log' }
    } finally { Pop-Location }
}
$outDir = Join-Path $PSScriptRoot 'pui-miui-out'
New-Item -ItemType Directory -Path $outDir -Force | Out-Null
$inputApk = Join-Path $project 'composeApp\build\outputs\apk\release\composeApp-release.apk'
$alignedApk = Join-Path $outDir 'aligned.apk'
$outputApk = Join-Path $outDir ("PUIInstaller-MIUI-$version-$code.apk")
& (Join-Path $buildTools 'zipalign.exe') -f -P 16 4 $inputApk $alignedApk
if ($LASTEXITCODE -ne 0) { throw 'zipalign failed' }
& (Join-Path $env:JAVA_HOME 'bin\java.exe') -jar (Join-Path $buildTools 'lib\apksigner.jar') sign --key (Join-Path $Keys 'testkey.pk8') --cert (Join-Path $Keys 'testkey.x509.pem') --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true --out $outputApk $alignedApk
if ($LASTEXITCODE -ne 0) { throw 'APK signing failed' }
& (Join-Path $env:JAVA_HOME 'bin\java.exe') -jar (Join-Path $buildTools 'lib\apksigner.jar') verify $outputApk
if ($LASTEXITCODE -ne 0) { throw 'APK signature verification failed' }
& (Join-Path $buildTools 'zipalign.exe') -c -P 16 4 $outputApk
if ($LASTEXITCODE -ne 0) { throw 'APK alignment verification failed' }
& (Join-Path $buildTools 'aapt2.exe') dump badging $outputApk > (Join-Path $outDir 'apk-badging.txt')
if ($LASTEXITCODE -ne 0) { throw 'APK manifest verification failed' }
$badging = Get-Content -LiteralPath (Join-Path $outDir 'apk-badging.txt') -Raw
if ($badging -notmatch "package: name='com.miui.packageinstaller'") { throw 'Wrong package in built APK' }
if ($badging -notmatch ("versionCode='" + [regex]::Escape($code) + "'")) { throw 'Built APK versionCode differs from source' }
Remove-Item -LiteralPath $alignedApk -Force
Get-Item -LiteralPath $outputApk | Select-Object FullName, Length
