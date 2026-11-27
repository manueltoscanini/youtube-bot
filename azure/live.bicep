targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string = 'ytpilot'
param deployJob bool = false
param enabled bool = false
@allowed(['check', 'reconcile', 'run'])
param command string = 'check'
param codeBlob string = 'autopilot-20261121-six.tar.gz'
param codeSha256 string = ''
@secure()
param serviceSecrets object = {}

var suffix = uniqueString(resourceGroup().id)
var activeCommand = enabled ? 'run' : command
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'ytp${suffix}'
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
  }
}
resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: { deleteRetentionPolicy: { enabled: true, days: 7 } }
}
resource state 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'autopilot'
  properties: { publicAccess: 'None' }
}
resource code 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'deployments'
  properties: { publicAccess: 'None' }
}
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-identity'
  location: location
}
resource storageRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, identity.id, 'blob-contributor')
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'ba92f5b4-2d11-453d-a403-e96b0029c9fe')
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}
resource environment 'Microsoft.App/managedEnvironments@2026-07-01' = {
  name: '${prefix}-jobs-environment'
  location: location
  properties: {
    environmentMode: 'WorkloadProfiles'
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
  }
}
resource job 'Microsoft.App/jobs@2024-03-01' = if (deployJob) {
  name: '${prefix}-daily'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: enabled ? 'Schedule' : 'Manual'
      replicaTimeout: 7200
      replicaRetryLimit: 0
      manualTriggerConfig: enabled ? null : { parallelism: 1, replicaCompletionCount: 1 }
      scheduleTriggerConfig: enabled ? { cronExpression: '0 12 * * *', parallelism: 1, replicaCompletionCount: 1 } : null
      secrets: map(items(serviceSecrets), secret => { name: secret.key, value: secret.value.value })
    }
    template: {
      containers: [{
        name: 'autopilot'
        image: 'docker.io/library/python:3.13-slim-bookworm'
        command: ['python', '-u', '-c', loadTextContent('./bootstrap.py')]
        resources: { cpu: 2, memory: '4Gi' }
        env: concat([
          { name: 'AZURE_STORAGE_ACCOUNT_URL', value: storage.properties.primaryEndpoints.blob }
          { name: 'AZURE_STORAGE_CONTAINER', value: state.name }
          { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
          { name: 'AUTOPILOT_CODE_URL', value: '${storage.properties.primaryEndpoints.blob}${code.name}/${codeBlob}' }
          { name: 'AUTOPILOT_CODE_SHA256', value: codeSha256 }
          { name: 'AUTOPILOT_COMMAND', value: activeCommand }
          { name: 'AUTOPILOT_ENABLED', value: activeCommand == 'run' ? 'true' : 'false' }
          { name: 'AUTOPILOT_WORK_DIR', value: '/work' }
          { name: 'PLAYWRIGHT_BROWSERS_PATH', value: '/opt/playwright' }
          { name: 'PYTHONUNBUFFERED', value: '1' }
        ], map(items(serviceSecrets), secret => { name: secret.value.env, secretRef: secret.key }))
      }]
    }
  }
  dependsOn: [storageRole]
}

output storageUrl string = storage.properties.primaryEndpoints.blob
output storageName string = storage.name
output storageId string = storage.id
output identityName string = identity.name
output jobName string = '${prefix}-daily'
