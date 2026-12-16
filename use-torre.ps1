# Enable the optional local reader in the current PowerShell session.
$entry = Join-Path $PSScriptRoot 'jdm.py'
$helper = if ($IsLinux -or $IsMacOS) { 'target/release/jdm' } else { 'target/release/jdm.exe' }
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $helper) -PathType Leaf)) {
    throw 'Run cargo build --release --locked in the JDM directory before using Torre.'
}
$env:TORRE_JDM = $entry
$dist = Join-Path $PSScriptRoot 'web/dist'
$missing = @('jdm.js','core.js','core_bg.wasm') | Where-Object {
    -not (Test-Path -LiteralPath (Join-Path $dist $_) -PathType Leaf)
}
if ($missing) {
    $env:TORRE_JDM_WEB = $null
    Write-Warning 'CLI ready. Build the JDM web reader before starting the Torre web build.'
} else {
    $env:TORRE_JDM_WEB = $dist
    Write-Output 'JDM enabled for Torre CLI and web builds in this shell.'
}
