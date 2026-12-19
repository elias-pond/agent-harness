param(
    [Parameter(Mandatory=$true)][string]$ResourceGroup,
    [Parameter(Mandatory=$true)][string]$Location,
    [string]$Name = "agent-harness",
    [string]$SshPublicKeyFile = "$env:USERPROFILE\.ssh\id_ed25519.pub",
    [ValidateSet("Standard_B2ats_v2", "Standard_B2ts_v2")][string]$VmSize = "Standard_B2ats_v2"
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $SshPublicKeyFile -PathType Leaf)) { throw "SSH public key file not found." }
$publicKey = (Get-Content -Raw -LiteralPath $SshPublicKeyFile).Trim()
az account show --output table
if ($LASTEXITCODE -ne 0) { throw "Azure login required." }
az group create --name $ResourceGroup --location $Location --output none
if ($LASTEXITCODE -ne 0) { throw "Resource group creation failed." }
az deployment group create --resource-group $ResourceGroup --template-file "$PSScriptRoot/main.bicep" --parameters "location=$Location" "name=$Name" "vmSize=$VmSize" "sshPublicKey=$publicKey" --output table
if ($LASTEXITCODE -ne 0) { throw "Deployment failed." }
Write-Host "VM deployed. See docs/AZURE_TAILSCALE_SETUP.md for Tailscale bootstrap."
