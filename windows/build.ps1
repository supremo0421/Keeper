$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$temp = Join-Path $env:TEMP 'photoselect-exe-build'
[void][IO.Directory]::CreateDirectory($temp)
$exe = Join-Path $temp 'Keeper.exe'
$icon = Join-Path $PSScriptRoot '..\static\keeper.ico'
& $compiler /nologo /target:winexe /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll "/out:$exe" "/win32icon:$icon" (Join-Path $PSScriptRoot 'PhotoSelect.cs')
if ($LASTEXITCODE) { throw "Keeper build failed ($LASTEXITCODE)." }
Copy-Item -LiteralPath $exe -Destination (Join-Path $root 'Keeper.exe') -Force
