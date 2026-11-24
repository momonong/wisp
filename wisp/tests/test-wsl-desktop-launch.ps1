$ErrorActionPreference = 'Stop'
$launcher = Join-Path $PSScriptRoot '..\examples\windows-wsl\launch-wsl-desktop.ps1'
if (!(Select-String -LiteralPath $launcher -Pattern '^function Resolve-WslDesktopConnection\(' -Quiet)) {
    throw 'The launcher does not expose the offline WSL connection resolver yet.'
}
. $launcher

function Assert-Equal($Actual, $Expected) {
    if ($Actual -cne $Expected) { throw 'Unexpected WSL launch result.' }
}

function Assert-Throws([scriptblock]$Action) {
    try { & $Action } catch { return }
    throw 'Expected this WSL launch to be rejected.'
}

$testRoot = Join-Path ([IO.Path]::GetTempPath()) ('wisp-desktop-launch-' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($testRoot)
try {
    $client = Join-Path $testRoot desktop-wsl-client
    $origin = 'https://wisp.example.test'
    $official = "Open the Webapp and sign in with your dashboard account: $origin/"
    $ticket = 'a' * 43
    $token = 'b' * 43
    $ticketOutput = "http://127.0.0.1:18769/webapp/launch#ticket=$ticket"

    $local = Resolve-WslDesktopConnection @('starting', $ticketOutput) $client {
        param($Method, $Path, $TicketValue)
        Assert-Equal $Method POST
        Assert-Equal $Path '/webapp/window-session'
        Assert-Equal $TicketValue $ticket
        @{ token = $token }
    }
    Assert-Equal $local.Origin 'http://127.0.0.1:18769'
    Assert-Equal $local.UserData (Join-Path $client desktop)
    Assert-Equal $local.Token $token
    Assert-Equal (Test-Path -LiteralPath $client) $false

    $calls = New-Object 'System.Collections.Generic.List[string]'
    $health = {
        param($Method, $Path, $TicketValue)
        Assert-Equal $Method GET
        Assert-Equal $Path '/api/health'
        Assert-Equal ([string]$TicketValue) ''
        $calls.Add($Path)
        @{ ok = $true; auth_required = $true }
    }
    $remote = Resolve-WslDesktopConnection @('starting', $official) $client $health
    $remoteAgain = Resolve-WslDesktopConnection @($official) $client $health
    Assert-Equal $calls.Count 2
    Assert-Equal $remote.Origin $origin
    Assert-Equal ([string]$remote.Token) ''
    Assert-Equal $remote.UserData $remoteAgain.UserData
    Assert-Equal (Split-Path $remote.UserData) $client
    Assert-Equal (Test-Path -LiteralPath $local.UserData) $false
    $file = Join-Path $remote.UserData connection.json
    $first = [IO.File]::ReadAllText($file)
    $config = $first | ConvertFrom-Json
    Assert-Equal $config.mode remote
    Assert-Equal $config.remote.url $origin
    Assert-Equal $config.remote.authMode oauth
    Assert-Equal ([string]$config.remote.token) ''
    Assert-Equal ([IO.File]::ReadAllBytes($file)[0]) 123

    $fakeExe = Join-Path $testRoot 'Hermes.exe'
    $env:HERMES_DESKTOP_REMOTE_TOKEN = 'inherited test fixture'
    $env:HERMES_DESKTOP_REMOTE_URL = 'https://inherit.example.test/'
    $remoteStart = New-WslDesktopStartInfo $fakeExe $testRoot $client $remote
    Assert-Equal ($remoteStart.EnvironmentVariables.ContainsKey('HERMES_DESKTOP_REMOTE_TOKEN')) $false
    Assert-Equal ($remoteStart.EnvironmentVariables.ContainsKey('HERMES_DESKTOP_REMOTE_URL')) $false
    Assert-Equal $remoteStart.EnvironmentVariables['HERMES_HOME'] (Join-Path $client hermes)
    $localStart = New-WslDesktopStartInfo $fakeExe $testRoot $client $local
    Assert-Equal $localStart.EnvironmentVariables['HERMES_DESKTOP_REMOTE_TOKEN'] $token
    Assert-Equal $localStart.EnvironmentVariables['HERMES_DESKTOP_REMOTE_URL'] 'http://127.0.0.1:18769'

    $neverHttp = { throw 'Invalid output must be rejected before any HTTP request.' }
    $invalid = @('', 'https://wisp.example.test/', "$official#ticket=$ticket", "$official`?ticket=$ticket",
        'Open the Webapp and sign in with your dashboard account: https://someone@wisp.example.test/',
        'Open the Webapp and sign in with your dashboard account: http://wisp.example.test/',
        'Open the Webapp and sign in with your dashboard account: https://wisp.example.test/path')
    foreach ($bad in $invalid) {
        Assert-Throws { Resolve-WslDesktopConnection @($bad) $client $health }
    }
    Assert-Throws { Resolve-WslDesktopConnection @($ticketOutput, $official) $client $health }
    Assert-Throws { Resolve-WslDesktopConnection @($official, $official) $client $health }
    Assert-Equal $calls.Count 2
    $untouched = Join-Path $testRoot 'unready-client'
    Assert-Throws { Resolve-WslDesktopConnection @($official) $untouched { @{ ok = $true; auth_required = $false } } }
    Assert-Throws { Resolve-WslDesktopConnection @($official) $untouched { @{ ok = $true; auth_required = 'true' } } }
    Assert-Throws { Resolve-WslDesktopConnection @($official) $untouched $neverHttp }
    Assert-Equal (Test-Path -LiteralPath $untouched) $false

    $mismatch = '{"mode":"remote","remote":{"url":"https://different.example.test","authMode":"oauth"}}'
    [IO.File]::WriteAllText($file, $mismatch)
    Assert-Throws { Resolve-WslDesktopConnection @($official) $client $health }
    Assert-Equal ([IO.File]::ReadAllText($file)) $mismatch

    Write-Output 'WISP_WSL_DESKTOP_LAUNCH_OK: loopback ticket, HTTPS OAuth, and refusal paths'
} finally {
    Remove-Item Env:\HERMES_DESKTOP_REMOTE_TOKEN, Env:\HERMES_DESKTOP_REMOTE_URL -ErrorAction SilentlyContinue
    $resolvedRoot = [IO.Path]::GetFullPath($testRoot)
    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    if ($resolvedRoot.StartsWith($tempRoot + 'wisp-desktop-launch-', [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $resolvedRoot -Recurse -Force
    }
}
