# Enable repository-tracked Git pre-commit guardrails and verify oversized-file blocking.
param(
    [switch]$SkipSelfTest
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

Push-Location -LiteralPath $RepoRoot
try {
    git config core.hooksPath 'scripts/git-hooks'
    Write-Output '[Hooks] Configured git core.hooksPath = scripts/git-hooks'

    if (-not $SkipSelfTest) {
        $probeFile = Join-Path $RepoRoot '_hook_size_probe.tmp.py'
        $py = Join-Path $RepoRoot 'venv\Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $py)) { $py = 'python' }
        $checker = Join-Path $RepoRoot 'scripts\git-hooks\pre_commit_check.py'

        try {
            # 1) Oversized file (>20 KB) MUST be rejected.
            $bigText = ('x = "' + ('a' * 100) + '"' + "`n") * 220
            Set-Content -LiteralPath $probeFile -Value $bigText -Encoding ASCII
            git add -f -- '_hook_size_probe.tmp.py'
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $probeOut = & $py $checker 2>&1
            $blockedExit = $LASTEXITCODE
            $ErrorActionPreference = $prevEap
            git reset -q HEAD -- '_hook_size_probe.tmp.py'
            if ($blockedExit -eq 0) {
                throw 'Self-test FAILED: oversized file (>20 KB) was NOT blocked!'
            }
            Write-Output '[Hooks] Self-test 1/2 PASS: oversized file (>20 KB) blocked as expected.'

            # 2) Small split file (<20 KB) MUST pass.
            Set-Content -LiteralPath $probeFile -Value "x = 'ok'`n" -Encoding ASCII
            git add -f -- '_hook_size_probe.tmp.py'
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $probeOut2 = & $py $checker 2>&1
            $passExit = $LASTEXITCODE
            $ErrorActionPreference = $prevEap
            git reset -q HEAD -- '_hook_size_probe.tmp.py'
            if ($passExit -ne 0) {
                Write-Output ($probeOut2 | Out-String)
                throw 'Self-test FAILED: small file (<20 KB) was unexpectedly rejected!'
            }
            Write-Output '[Hooks] Self-test 2/2 PASS: split small file (<20 KB) passed.'
        } finally {
            if (Test-Path -LiteralPath $probeFile) {
                Remove-Item -LiteralPath $probeFile -Force
            }
        }
    }
} finally {
    Pop-Location
}
