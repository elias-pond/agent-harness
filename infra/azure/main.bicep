targetScope = 'resourceGroup'

@description('Azure region selected for the subscription.')
param location string
@allowed(['vm', 'containerapp'])
param profile string = 'vm'
param name string = 'agent-harness'
@allowed(['Standard_B2ats_v2', 'Standard_B2ts_v2'])
param vmSize string = 'Standard_B2ats_v2'
param adminUsername string = 'harness'
@description('SSH public key, required for the VM profile.')
param sshPublicKey string = ''
@description('Container image accessible to Azure Container Apps.')
param containerImage string = ''
@secure()
@description('API bearer token for the container app.')
param apiToken string = ''

resource nsg 'Microsoft.Network/networkSecurityGroups@2023-11-01' = if (profile == 'vm') {
  name: '${name}-nsg'
  location: location
  properties: {
    securityRules: [
      {
        name: 'deny-inbound'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Deny'
          protocol: '*'
          sourcePortRange: '*'
          destinationPortRange: '*'
          sourceAddressPrefix: '*'
          destinationAddressPrefix: '*'
        }
      }
    ]
  }
}
resource vnet 'Microsoft.Network/virtualNetworks@2023-11-01' = if (profile == 'vm') {
  name: '${name}-vnet'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.47.0.0/16'] }
    subnets: [
      {
        name: 'vm'
        properties: {
          addressPrefix: '10.47.0.0/24'
          networkSecurityGroup: { id: nsg.id }
        }
      }
    ]
  }
}
resource publicIp 'Microsoft.Network/publicIPAddresses@2023-11-01' = if (profile == 'vm') {
  name: '${name}-outbound'
  location: location
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}
resource nic 'Microsoft.Network/networkInterfaces@2023-11-01' = if (profile == 'vm') {
  name: '${name}-nic'
  location: location
  properties: {
    ipConfigurations: [
      {
        name: 'primary'
        properties: {
          subnet: { id: '${vnet.id}/subnets/vm' }
          privateIPAllocationMethod: 'Dynamic'
          publicIPAddress: { id: publicIp.id }
        }
      }
    ]
  }
}
resource vm 'Microsoft.Compute/virtualMachines@2023-09-01' = if (profile == 'vm') {
  name: name
  location: location
  properties: {
    hardwareProfile: { vmSize: vmSize }
    osProfile: {
      computerName: name
      adminUsername: adminUsername
      linuxConfiguration: {
        disablePasswordAuthentication: true
        ssh: {
          publicKeys: [
            {
              path: '/home/${adminUsername}/.ssh/authorized_keys'
              keyData: sshPublicKey
            }
          ]
        }
      }
    }
    storageProfile: {
      imageReference: {
        publisher: 'Canonical'
        offer: '0001-com-ubuntu-server-jammy'
        sku: '22_04-lts-gen2'
        version: 'latest'
      }
      osDisk: { createOption: 'FromImage', managedDisk: { storageAccountType: 'Standard_LRS' }, diskSizeGB: 30 }
    }
    networkProfile: { networkInterfaces: [{ id: nic.id }] }
  }
}

resource environment 'Microsoft.App/managedEnvironments@2023-05-01' = if (profile == 'containerapp') {
  name: '${name}-environment'
  location: location
  properties: {}
}
resource app 'Microsoft.App/containerApps@2023-05-01' = if (profile == 'containerapp') {
  name: name
  location: location
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      ingress: { external: false, targetPort: 8765, transport: 'http' }
      secrets: [{ name: 'api-token', value: apiToken }]
    }
    template: {
      containers: [{
        name: 'control'
        image: containerImage
        env: [
          { name: 'HARNESS_BIND_HOST', value: '0.0.0.0' }
          { name: 'HARNESS_API_TOKEN', secretRef: 'api-token' }
          { name: 'HARNESS_ALLOWED_HOSTS', value: name }
          { name: 'HARNESS_DATA_DIR', value: '/tmp/harness' }
        ]
        resources: { cpu: json('0.5'), memory: '1Gi' }
      }]
      scale: { minReplicas: 0, maxReplicas: 1 }
    }
  }
}
output vmName string = profile == 'vm' ? vm.name : ''
output containerAppName string = profile == 'containerapp' ? app.name : ''
