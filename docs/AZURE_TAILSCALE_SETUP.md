# Azure and Tailscale preparation

The current desktop connects to its local single-user orchestrator. The optional hosted API accepts bearer-authenticated clients. Windows worker dispatch and desktop bearer support are planned post-v1.

1. Activate Azure for Students and confirm the offer, credit balance, spending limit, and subscription status in the Azure portal.
2. Install the Azure CLI, run `az login`, and choose the subscription interactively with `az account set --subscription <subscription-name-or-id>`. Keep subscription identifiers out of the repository.
3. Compare availability in candidate regions with `az vm list-skus --location <region> --size Standard_B2ats_v2 --all --output table` and repeat for `Standard_B2ts_v2`. Availability and quota must also be checked for the subscription.
4. Install Tailscale on Windows and on the Linux machine through the official installers. Sign in interactively and review access controls in the Tailscale admin console.
5. Keep the Windows FastAPI listener on `127.0.0.1:8765`. The desktop currently connects to its local orchestrator.

Azure budgets send alerts and do not stop consumption. Cost information can arrive 8–24 hours late. A VM deallocation also leaves other resources, including disks, potentially billable. No local script can guarantee zero out-of-pocket charges. Check the offer's spending-limit behavior and current cost information before deploying. [Microsoft Cost Management budgets](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-acm-create-budgets)

Azure Container Apps can scale compute to zero. Its persistent state requires a separate storage design, and the existing scheduler only runs while the API process is alive. [Container Apps storage](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts) [Container Apps workload profiles](https://learn.microsoft.com/en-us/azure/container-apps/workload-profiles-overview)

## Deploy a VM

Remaining on Azure for Students without upgrading to pay-as-you-go keeps the offer's credit spending limit for eligible services. Confirm the spending-limit status and exclusions in the Azure portal. Microsoft disables the subscription after the credit is exhausted or expires. Some purchases are excluded from the limit. [Student subscription](https://learn.microsoft.com/en-us/azure/cost-management-billing/manage/azurestudents-subscription-disabled), [spending-limit exclusions](https://learn.microsoft.com/en-us/azure/cost-management-billing/manage/spending-limit).

Install the Azure CLI, sign in with `az login`, and select the intended subscription using `az account set --subscription <name-or-id>`. After checking region and quota, generate an SSH key with `ssh-keygen -t ed25519` if needed. From the repository root:

```powershell
.\infra\azure\deploy_student_vm.ps1 -ResourceGroup <resource-group> -Location <region> -SshPublicKeyFile "$env:USERPROFILE\.ssh\id_ed25519.pub"
```

On Linux, use `./infra/azure/deploy_student_vm.sh <resource-group> <region> [name] [public-key-file] [vm-size]`. The VM has a public IP for outbound connectivity and an NSG denying all inbound traffic. The public IP and disk can incur charges. No subscription identifier is embedded in either script.

Install [Tailscale for Windows](https://tailscale.com/download/windows) and sign in. In the Azure portal, use VM Run Command to execute the [official Tailscale Linux installation command](https://tailscale.com/download/linux), then run `sudo tailscale up` and complete the authorization URL in your browser. Review device approvals and tailnet access rules. On Windows, connect with `ssh harness@<tailscale-ip>`.

Install Docker Engine and Compose on the VM following Docker's Ubuntu instructions, and copy or clone this repository there. In the VM repository root:

```bash
export HARNESS_API_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export HARNESS_PUBLISH_ADDRESS="$(tailscale ip -4)"
export HARNESS_ALLOWED_HOSTS="$HARNESS_PUBLISH_ADDRESS"
docker compose -f infra/docker/docker-compose.yml up -d --build control-plane
```

Save the generated token in a password manager if it is needed on another device. Supply the address and token again when recreating the container. Requests require `Authorization: Bearer <token>` on every route, including health, SSE and the OAuth callback. The current desktop and browser EventSource do not supply this token, so use a bearer-capable API client over Tailscale. The container has an independent persistent volume and no Docker socket, Windows project checkout, provider credentials or model catalog. It cannot dispatch to the Windows worker.

## Container Apps and cost guard

The optional `containerapp` Bicep profile requires a published image built from `infra/docker/Dockerfile.control-plane` and a securely supplied API token. It uses internal ingress and zero to one replicas. It requires an accessible client inside the Container Apps environment or additional private networking. Its `/tmp/harness` state is ephemeral and is lost on scale-down or restart. Scheduled work runs only while the process is active. Durable state and always-on scheduling need additional design.

`infra/azure/budget_guard.sh START_DATE THRESHOLD [RESOURCE_GROUP VM_NAME]` queries reported USD subscription cost from the given date. It exits with status 3 at the threshold and optionally requests VM deallocation. Empty responses and non-USD billing fail with an error. Run it from a separate scheduled machine with Azure CLI, jq, and suitable permissions. Cost data arrives late. The helper does not read the remaining student credit or stop storage and public IP charges.
