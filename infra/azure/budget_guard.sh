#!/usr/bin/env bash
set -euo pipefail

# Costs are delayed and may exclude some charges. This is an early warning.
# Usage: budget_guard.sh START_DATE THRESHOLD_USD [RESOURCE_GROUP VM_NAME]
start="${1:-}"
threshold="${2:-}"
group="${3:-}"
vm="${4:-}"
if [[ ! "$start" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ || ! "$threshold" =~ ^[0-9]+([.][0-9]+)?$ || ( -n "$group" && -z "$vm" ) || ( -z "$group" && -n "$vm" ) ]]; then
  echo "Usage: $0 START_DATE THRESHOLD_USD [RESOURCE_GROUP VM_NAME]" >&2
  exit 2
fi
command -v jq >/dev/null
subscription="$(az account show --query id --output tsv)"
end="$(date -u +%F)"
body="$(jq -nc --arg start "$start" --arg end "$end" '{type:"ActualCost",timeframe:"Custom",timePeriod:{from:$start,to:$end},dataset:{granularity:"None",aggregation:{totalCost:{name:"Cost",function:"Sum"}}}}')"
result="$(az rest --method post --url "https://management.azure.com/subscriptions/$subscription/providers/Microsoft.CostManagement/query?api-version=2023-03-01" --body "$body" --output json)"
cost="$(jq -er '
  [.properties.rows[]?] as $rows
  | if ($rows | length) == 0 then error("No cost rows returned")
    elif any($rows[]; .[-1] != "USD" or (.[0] | type) != "number")
      then error("Expected numeric costs in USD")
    else [$rows[][0]] | add end
' <<<"$result")"
echo "Reported subscription cost since $start: USD $cost. Check the Azure credit balance separately."
if jq -ne --argjson cost "$cost" --argjson threshold "$threshold" '$cost >= $threshold' >/dev/null; then
  echo "Budget threshold reached. Cost data is delayed. Storage and other resources may continue to incur charges." >&2
  if [[ -n "$vm" ]]; then
    az vm deallocate --resource-group "$group" --name "$vm" --output none
    echo "Requested VM deallocation." >&2
  fi
  exit 3
fi
