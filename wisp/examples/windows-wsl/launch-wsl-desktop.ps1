param()
$ErrorActionPreference = 'Stop'

function Get-WslHttpsOrigin([string]$Value) {
    $uri = $null
    if ($Value -notmatch '^https://(?:[A-Za-z0-9.-]+|\[[A-Fa-f0-9:.]+\])(?::[0-9]{1,5})?/?$' -or
        ![Uri]::TryCreate($Value, [UriKind]::Absolute, [ref]$uri) -or $uri.Port -le 0) {
        throw 'WSL Wisp 回傳的 HTTPS 登入入口格式不符。'
    }
    return $uri.GetLeftPart([UriPartial]::Authority)
}

function Invoke-WslDesktopLoopbackJson([string]$Method, [string]$Path, [string]$Ticket) {
    $origin = 'http://127.0.0.1:18769'
    Add-Type -AssemblyName System.Net.Http
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.UseProxy = $false
    $handler.AllowAutoRedirect = $false
    $http = [Net.Http.HttpClient]::new($handler)
    $http.Timeout = [TimeSpan]::FromSeconds(10)
    $request = [Net.Http.HttpRequestMessage]::new([Net.Http.HttpMethod]::new($Method), $origin + $Path)
    if ($Ticket) {
        [void]$request.Headers.TryAddWithoutValidation('Origin', $origin)
        [void]$request.Headers.TryAddWithoutValidation('X-Hermes-Window-Ticket', $Ticket)
    }
    try {
        $response = $http.SendAsync($request).GetAwaiter().GetResult()
        try {
            if (!$response.IsSuccessStatusCode) {
                throw ('18769 本機連線檢查失敗，HTTP ' + [int]$response.StatusCode)
            }
            return $response.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json
        } finally {
            $response.Dispose()
        }
    } finally {
        $request.Dispose()
        $http.Dispose()
    }
}

function Get-WslOAuthUserData([string]$Client, [string]$Origin) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $hash = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Origin))).Replace('-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
    $userData = Join-Path $Client ('desktop-oauth-' + $hash)
    [void][IO.Directory]::CreateDirectory($userData)
    if ([IO.File]::GetAttributes($userData) -band [IO.FileAttributes]::ReparsePoint) {
        throw '原生桌面 OAuth 設定目錄不能是連結。'
    }
    $path = Join-Path $userData 'connection.json'
    if (!(Test-Path -LiteralPath $path)) {
        if (Get-ChildItem -LiteralPath $userData -Force | Where-Object Name -NotLike '.wisp-connection-*.tmp' | Select-Object -First 1) {
            # A concurrent first launch may have finished after the previous check.
            if (!(Test-Path -LiteralPath $path)) { throw '現有原生桌面 OAuth 目錄缺少可核對的設定。' }
        } else {
            $stage = Join-Path $userData ('.wisp-connection-' + [Guid]::NewGuid().ToString('N') + '.tmp')
            $value = @{ mode = 'remote'; remote = @{ url = $Origin; authMode = 'oauth' }; profiles = @{} }
            try {
                [IO.File]::WriteAllText($stage, ($value | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
                try { [IO.File]::Move($stage, $path) } catch [IO.IOException] {
                    if (!(Test-Path -LiteralPath $path)) { throw }
                }
            } finally {
                [IO.File]::Delete($stage)
            }
        }
    }
    if (![IO.File]::Exists($path) -or ([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint)) {
        throw '原生桌面 OAuth 設定必須是一般檔案。'
    }
    try {
        $existing = [IO.File]::ReadAllText($path) | ConvertFrom-Json
        $savedOrigin = Get-WslHttpsOrigin $existing.remote.url
        if ($existing.mode -cne 'remote' -or $existing.remote.authMode -cne 'oauth' -or $savedOrigin -cne $Origin) {
            throw 'connection mismatch'
        }
    } catch {
        throw '現有原生桌面 OAuth 設定與本次 WSL 登入不符，已保留原設定。'
    }
    return $userData
}

function Resolve-WslDesktopConnection([string[]]$Lines, [string]$Client, [scriptblock]$Loopback = ${function:Invoke-WslDesktopLoopbackJson}) {
    $output = $Lines -join "`n"
    $links = [regex]::Matches($output, '(?m)^[ \t]*http://127\.0\.0\.1:18769/webapp/launch#ticket=([A-Za-z0-9_-]{43})(?:&[^\s]*)?[ \t\r]*$')
    $signIns = [regex]::Matches($output, '(?m)^Open the Webapp and sign in with your dashboard account: ([^\r\n]+)\r?$')
    if ($links.Count + $signIns.Count -ne 1) {
        throw 'WSL Wisp 未回傳唯一的 18769 本機票證或正式 HTTPS 登入入口。'
    }
    if ($links.Count -eq 1) {
        $result = & $Loopback POST '/webapp/window-session' $links[0].Groups[1].Value
        if ($result.token -isnot [string] -or $result.token -cnotmatch '^[A-Za-z0-9_-]{43}$') {
            throw '18769 回傳的本機認證格式不符。'
        }
        return [pscustomobject]@{ Origin = 'http://127.0.0.1:18769'; UserData = (Join-Path $Client desktop); Token = $result.token }
    }
    $origin = Get-WslHttpsOrigin $signIns[0].Groups[1].Value
    $health = & $Loopback GET '/api/health'
    if ($health.ok -isnot [bool] -or !$health.ok -or $health.auth_required -isnot [bool] -or !$health.auth_required) {
        throw '18769 未回報啟用登入驗證，無法啟動原生桌面 HTTPS 連線。'
    }
    return [pscustomobject]@{ Origin = $origin; UserData = (Get-WslOAuthUserData $Client $origin); Token = $null }
}

function New-WslDesktopStartInfo([string]$Executable, [string]$Source, [string]$Client, $Connection) {
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $Executable
    $start.WorkingDirectory = Split-Path $Executable
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    foreach ($name in @($start.EnvironmentVariables.Keys)) {
        if ($name -match '^(HERMES_DESKTOP_.*|HERMES_HOME|HERMES_PROFILE(_NAME)?|HERMES_CONFIG|HERMES_ENV|HERMES_RUNTIME_DIR|HERMES_DATA_DIR_SUFFIX|HERMES_WEB(APP)?_DIST|ELECTRON_RUN_AS_NODE|WISP_WSL_CATALOGUE|WISP_WINDOWS_RELAUNCH)$') {
            $start.EnvironmentVariables.Remove($name)
        }
    }
    $start.EnvironmentVariables['HERMES_HOME'] = Join-Path $Client 'hermes'
    $start.EnvironmentVariables['HERMES_DESKTOP_USER_DATA_DIR'] = $Connection.UserData
    $start.EnvironmentVariables['HERMES_DESKTOP_HERMES_ROOT'] = $Source
    if ($Connection.Token) {
        $start.EnvironmentVariables['HERMES_DESKTOP_REMOTE_URL'] = 'http://127.0.0.1:18769'
        $start.EnvironmentVariables['HERMES_DESKTOP_REMOTE_TOKEN'] = $Connection.Token
    }
    return $start
}

# Dot-sourcing loads the helpers for offline verification without launching anything.
if ($MyInvocation.InvocationName -eq '.') { return }

$root = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Wisp'
$source = Join-Path $root 'engine-source'
$client = Join-Path $root 'desktop-wsl-client'
$native = Join-Path $client 'wisp-native'
$useNative = Test-Path -LiteralPath $native -PathType Container
$executable = if ($useNative) { Join-Path $native 'Wisp.exe' }
              else { Join-Path $source 'apps\desktop\release\win-unpacked\Hermes.exe' }
if (!(Test-Path -LiteralPath $executable -PathType Leaf)) {
    throw '找不到 Windows 原生 Wisp 應用程式。'
}
$env:WSL_UTF8 = '1'
# Keep one WSL client attached to the Wisp unit until the gateway stops.
# An otherwise idle distribution exits while its systemd user services are running.
$wsl = Join-Path $env:SystemRoot 'System32\wsl.exe'
$hold = New-Object Diagnostics.ProcessStartInfo
$hold.FileName = $wsl
$hold.UseShellExecute = $false
$hold.CreateNoWindow = $true
$hold.Arguments = @(
    '-d Ubuntu --cd ~ --exec /usr/bin/flock -n -E 73 -F',
    '.local/share/wisp/desktop-gateway.lock',
    '/usr/bin/python3 -IB .config/wisp/hold-desktop-gateway.py'
) -join ' '
$lease = [Diagnostics.Process]::Start($hold)
try {
    $lines = @(& $wsl -d Ubuntu --cd '~' --exec .local/bin/wisp webapp --no-open 2>$null)
    if ($LASTEXITCODE -ne 0) {
        throw '無法啟動 Ubuntu 的 Wisp 後端。'
    }
    # Another desktop launch may already hold the lock.
    if ($lease.HasExited -and $lease.ExitCode -ne 73) {
        throw ('Wisp 的 WSL 連線已提前結束，退出碼 ' + $lease.ExitCode)
    }
} finally {
    $lease.Dispose()
}

$connection = Resolve-WslDesktopConnection $lines $client
$start = New-WslDesktopStartInfo $executable $source $client $connection
if ($useNative) {
    $start.EnvironmentVariables['HERMES_DESKTOP_APP_NAME'] = 'Wisp'
    $start.EnvironmentVariables['HERMES_DESKTOP_SKIP_PROTOCOL_REGISTRATION'] = '1'
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $start.EnvironmentVariables['WISP_WINDOWS_RELAUNCH'] = ('"{0}" -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{1}"' -f $shell,$PSCommandPath)
    if ($connection.Origin -ceq 'http://127.0.0.1:18769') {
        $catalogue = Join-Path $native 'resources\app\wisp-main.cjs'
        $wslPath = & $wsl -d Ubuntu --exec /usr/bin/wslpath -a $catalogue
        if ($LASTEXITCODE -ne 0 -or $wslPath -notmatch '^/mnt/[^\r\n]+/wisp-main\.cjs$') {
            throw '無法定位 WSL 的 Wisp 任務目錄讀取器。'
        }
        $start.EnvironmentVariables['WISP_WSL_CATALOGUE'] = $wslPath
    }
}
try {
    $process = [Diagnostics.Process]::Start($start)
    $process.Dispose()
} finally {
    $start.EnvironmentVariables.Remove('HERMES_DESKTOP_REMOTE_TOKEN')
    $connection.Token = $null
}
