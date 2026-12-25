#!/usr/bin/env pwsh
<#
.SYNOPSIS
    One-command Kimiko installer & AI provider setup (Windows PowerShell).
.DESCRIPTION
    Creates/updates .env idempotently, generates API secrets if missing,
    prompts securely for your preferred AI provider API key,
    and optionally starts the Docker Compose stack.
#>
$ErrorActionPreference = "Stop"

function Set-DotEnvKey {
    param([string]$Path, [string]$Key, [string]$Value)
    $escaped = $Value.Replace('"', '\"')
    $line = "$Key=`"$escaped`""
    $lines = if (Test-Path $Path) { @(Get-Content $Path) } else { @() }
    $pattern = "^$([regex]::Escape($Key))="
    $updated = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match $pattern) {
            $lines[$i] = $line
            $updated = $true
            break
        }
    }
    if (-not $updated) {
        $lines += $line
    }
    Set-Content -Path $Path -Value $lines -Encoding utf8
}

Write-Host "=== Kimiko Installer ===" -ForegroundColor Cyan

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example" -ForegroundColor Green
}

# Ensure matching API secret keys exist
$secret = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object { [char]$_ })
$envContent = Get-Content ".env" -Raw
if ($envContent -match "replace-with-a-long-random-value") {
    Set-DotEnvKey -Path ".env" -Key "KIMIKO_API_SECRET_KEY" -Value $secret
    Set-DotEnvKey -Path ".env" -Key "KIMIKO_API_KEY" -Value $secret
    Write-Host "Generated KIMIKO_API_SECRET_KEY and KIMIKO_API_KEY in .env" -ForegroundColor Green
}

Write-Host ""
Write-Host "Select your default AI provider:"
Write-Host "  1) Ollama (local, default)"
Write-Host "  2) OpenRouter"
Write-Host "  3) NVIDIA NIM"
Write-Host "  4) OpenCode"
Write-Host "  5) OpenAI"
Write-Host "  6) Anthropic Claude"
Write-Host "  7) Google Gemini"
Write-Host "  8) Groq"
Write-Host "  9) DeepSeek"
Write-Host " 10) Together AI"
Write-Host " 11) Mistral AI"
$choice = Read-Host "Enter number [1]"
if ([string]::IsNullOrWhiteSpace($choice)) { $choice = "1" }

$envKeyMap = @{
    "2"  = "OPENROUTER_API_KEY"
    "3"  = "NVIDIA_API_KEY"
    "4"  = "OPENCODE_API_KEY"
    "5"  = "OPENAI_API_KEY"
    "6"  = "ANTHROPIC_API_KEY"
    "7"  = "GEMINI_API_KEY"
    "8"  = "GROQ_API_KEY"
    "9"  = "DEEPSEEK_API_KEY"
    "10" = "TOGETHER_API_KEY"
    "11" = "MISTRAL_API_KEY"
}

if ($envKeyMap.ContainsKey($choice)) {
    $varName = $envKeyMap[$choice]
    $secKey = Read-Host "Enter $varName" -AsSecureString
    $ptr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secKey)
    try {
        $apiKey = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($ptr)
    } finally {
        [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    }
    if (-not [string]::IsNullOrWhiteSpace($apiKey)) {
        Set-DotEnvKey -Path ".env" -Key $varName -Value $apiKey
        Write-Host "Saved $varName to .env" -ForegroundColor Green
    }
}

Write-Host ""
$launch = Read-Host "Start Kimiko with Docker Compose (with web UI)? [y/N]"
if ($launch -match "^[Yy]") {
    docker compose --profile web up -d --build
    Write-Host "Kimiko API: http://localhost:8000 | Web UI: http://localhost:3000/providers" -ForegroundColor Green
} else {
    Write-Host "Setup complete. Local run: 'cd backend && uvicorn kimiko.main:app --reload' and 'cd frontend && npm run dev'." -ForegroundColor Cyan
}
