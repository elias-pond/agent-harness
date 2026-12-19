#!/usr/bin/env bash
set -euo pipefail

resource_group="${1:-}"
location="${2:-}"
name="${3:-agent-harness}"
key_file="${4:-$HOME/.ssh/id_ed25519.pub}"
size="${5:-Standard_B2ats_v2}"
if [[ -z "$resource_group" || -z "$location" || ! -r "$key_file" ]]; then
  echo "Usage: $0 RESOURCE_GROUP LOCATION [NAME] [SSH_PUBLIC_KEY_FILE] [VM_SIZE]" >&2
  exit 2
fi
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
az account show --output table
az group create --name "$resource_group" --location "$location" --output none
az deployment group create --resource-group "$resource_group" --template-file "$script_dir/main.bicep" \
  --parameters "location=$location" "name=$name" "vmSize=$size" "sshPublicKey=$(< "$key_file")" --output table
echo "VM deployed. Install Tailscale using Azure VM Run Command as described in docs/AZURE_TAILSCALE_SETUP.md."
