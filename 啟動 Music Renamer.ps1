# Parameterized entry point: invoke directly from Windows PowerShell 5.1+.
[CmdletBinding(PositionalBinding=$false)]
param(
    [AllowEmptyString()][string]$Folder,
    # Internal rejection gate for the no-argument batch entry point.
    [switch]$BatchOnly,
    [Parameter(ValueFromRemainingArguments=$true)]
    [AllowEmptyString()][string[]]$UnsupportedArguments
)

$ErrorActionPreference='Stop'
if ($BatchOnly -and ($PSBoundParameters.Count -ne 1)) {
    [Console]::Error.WriteLine('The batch launcher accepts no arguments. Invoke the .ps1 launcher directly with -Folder instead.')
    exit 64
}
if ($PSBoundParameters.ContainsKey('UnsupportedArguments') -or
    ($PSBoundParameters.ContainsKey('BatchOnly') -and -not $BatchOnly)) {
    [Console]::Error.WriteLine('Unknown launcher arguments. Use -Folder <absolute-directory-path>.')
    exit 2
}

function ConvertTo-MusicRenamerWindowsArgument([string]$Value) {
    # Windows CRT argv: double trailing backslashes before the closing quote;
    # before a literal quote, emit 2*n+1 backslashes. Never shell-evaluate data.
    $result=[Text.StringBuilder]::new()
    [void]$result.Append('"')
    $slashes=0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq '\') { $slashes++; continue }
        if ($character -eq '"') {
            [void]$result.Append(('\' * (2*$slashes+1)))
        } else {
            [void]$result.Append(('\' * $slashes))
        }
        [void]$result.Append($character)
        $slashes=0
    }
    [void]$result.Append(('\' * (2*$slashes)))
    [void]$result.Append('"')
    return $result.ToString()
}

try {
    $python=Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        # Preserve the existing GUI launcher fallback, but resolve an explicit
        # application path rather than asking a shell to interpret a command.
        $python=(Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    }
    $arguments=@('-m','music_renamer_gui')
    if ($PSBoundParameters.ContainsKey('Folder')) { $arguments+=@('--folder',$Folder) }
    $info=[Diagnostics.ProcessStartInfo]::new()
    $info.FileName=$python
    $info.WorkingDirectory=$PSScriptRoot
    $info.Arguments=($arguments | ForEach-Object { ConvertTo-MusicRenamerWindowsArgument $_ }) -join ' '
    $info.UseShellExecute=$false
    $info.CreateNoWindow=$true
    $info.RedirectStandardOutput=$true
    $info.RedirectStandardError=$true
    $child=[Diagnostics.Process]::new()
    try {
        $child.StartInfo=$info
        [void]$child.Start()
        $output=$child.StandardOutput.ReadToEndAsync()
        $errors=$child.StandardError.ReadToEndAsync()
        $child.WaitForExit()
        [Console]::Out.Write($output.Result)
        [Console]::Error.Write($errors.Result)
        $code=$child.ExitCode
    } finally { $child.Dispose() }
    exit $code
} catch {
    [Console]::Error.WriteLine('Music Renamer launcher failed: '+$_.Exception.Message)
    exit 1
}
