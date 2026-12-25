#!/usr/bin/env pwsh
<#
.SYNOPSIS
    One-command Kimiko installer & AI provider setup (Windows PowerShell).
.DESCRIPTION
    Creates .env if missing, prompts for your preferred AI provider
    (Ollama, OpenRouter, NVIDIA NIM, OpenCode, OpenAI, Anthropic, Gemini, Groq, etc.),
    and optionally starts the Docker Compose stack.
#>
$ErrorActionPreference = "Stop"

Write-Host "=== Kimiko Installer ===" -ForegroundColor Cyan

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example" -ForegroundColor Green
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
    $apiKey = Read-Host "Enter $varName"
    if (-not [string]::IsNullOrWhiteSpace($apiKey)) {
        Add-Content -Path ".env" -Value "`n$varName=$apiKey"
        Write-Host "Saved $varName to .env" -ForegroundColor Green
    }
}

Write-Host ""
$launch = Read-Host "Start Kimiko with Docker Compose (with web UI)? [y/N]"
if ($launch -match "^[Yy]") {
    docker compose --profile web up -d --build
    Write-Host "Kimiko API: http://localhost:8000 | Web UI: http://localhost:3000/providers" -ForegroundColor Green
} else {
    Write-Host "Setup complete. Run 'docker compose --profile web up -d' or start locally with uvicorn & npm run dev." -ForegroundColor Cyan
}
