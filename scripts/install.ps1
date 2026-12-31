$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$version = if ($env:RUSTDIVE_VERSION) { $env:RUSTDIVE_VERSION } else { 'latest' }
$repo = 'https://github.com/DrGekoz/RustDive'
$base = if ($env:RUSTDIVE_BASE_URL) {
    $env:RUSTDIVE_BASE_URL.TrimEnd('/')
} elseif ($version -eq 'latest') {
    "$repo/releases/latest/download"
} else {
    "$repo/releases/download/$version"
}
$bin = if ($env:RUSTDIVE_INSTALL_DIR) {
    if ([IO.Path]::IsPathRooted($env:RUSTDIVE_INSTALL_DIR)) {
        $env:RUSTDIVE_INSTALL_DIR
    } else {
        [IO.Path]::Combine($ExecutionContext.SessionState.Path.CurrentFileSystemLocation.ProviderPath, $env:RUSTDIVE_INSTALL_DIR)
    }
} else {
    Join-Path $env:LOCALAPPDATA 'RustDive\bin'
}
$asset = 'rustdive-x86_64-pc-windows-msvc.zip'
$bin = [IO.Directory]::CreateDirectory($bin).FullName
$stage = [IO.Directory]::CreateDirectory((Join-Path $bin ([IO.Path]::GetRandomFileName()))).FullName
try {
    $archive = Join-Path $stage $asset
    $manifest = Join-Path $stage 'SHA256SUMS'
    Invoke-WebRequest -UseBasicParsing -Uri "$base/$asset" -OutFile $archive
    Invoke-WebRequest -UseBasicParsing -Uri "$base/SHA256SUMS" -OutFile $manifest
    $pattern = '^([0-9a-fA-F]{64})\s+\*?(?:\./)?' + [regex]::Escape($asset) + '$'
    $expected = @(foreach ($line in Get-Content -LiteralPath $manifest) {
        if ($line -cmatch $pattern) { $Matches[1] }
    })
    if ($expected.Count -ne 1) { throw "Missing or invalid SHA256SUMS entry for $asset." }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash
    if ($hash -ne $expected[0]) { throw "SHA256 mismatch for $asset." }
    Write-Output "SHA256 verified: $asset"

    $unpacked = Join-Path $stage 'unpacked'
    Expand-Archive -LiteralPath $archive -DestinationPath $unpacked
    $files = @(Get-ChildItem -LiteralPath $unpacked -Recurse -File | Where-Object { $_.Name -ceq 'RustDive.exe' })
    if ($files.Count -ne 1 -or $files[0].Length -eq 0) {
        throw "Expected one RustDive.exe in $asset."
    }
    $destination = Join-Path $bin 'RustDive.exe'
    if ([IO.File]::Exists($destination)) {
        [IO.File]::Replace($files[0].FullName, $destination, (Join-Path $stage 'previous.exe'))
    } else {
        [IO.File]::Move($files[0].FullName, $destination)
    }
    Write-Output "Installed $destination"
} finally {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (($userPath -split ';') -notcontains $bin) {
    Write-Warning 'The install directory is not on your user PATH. For this session, run:'
    Write-Output ('$env:Path = ''' + $bin.Replace("'", "''") + ';'' + $env:Path')
}
Write-Output 'Next step: RustDive doctor'
