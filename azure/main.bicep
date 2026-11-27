targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string = 'ytpilot'
param deployJob bool = false
param enabled bool = false
param imageTag string = 'initial'
@secure()
param openRouterKey string = ''
@secure()
param pexelsKey string = ''
@secure()
param pixabayKey string = ''
@secure()
param coverrKey string = ''
@secure()
param telegramToken string = ''
@secure()
param telegramChatId string = ''

var suffix = uniqueString(resourceGroup().id)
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
  properties: {
    // Keep accidentally deleted credentials/state recoverable for seven days.
    deleteRetentionPolicy: { enabled: true, days: 7 }
  }
}
resource container 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'autopilot'
  properties: { publicAccess: 'None' }
}
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-identity'
  location: location
}
resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'ytp${suffix}'
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}
resource storageRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(container.id, identity.id, 'blob-contributor')
  scope: container
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'ba92f5b4-2d11-453d-a403-e96b0029c9fe')
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}
resource pullRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, identity.id, 'acr-pull')
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}
resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${prefix}-environment'
  location: location
  properties: {
    appLogsConfiguration: { destination: 'none' }
    workloadProfiles: [ { name: 'Consumption', workloadProfileType: 'Consumption' } ]
  }
}
var credentials = [
  { name: 'openrouter', env: 'OPENROUTER_API_KEY', value: openRouterKey }
  { name: 'pexels', env: 'PEXELS_API_KEY', value: pexelsKey }
  { name: 'pixabay', env: 'PIXABAY_API_KEY', value: pixabayKey }
  { name: 'coverr', env: 'COVERR_API_KEY', value: coverrKey }
  { name: 'telegram', env: 'TELEGRAM_BOT_TOKEN', value: telegramToken }
  { name: 'chat', env: 'TELEGRAM_CHAT_ID', value: telegramChatId }
]
var activeCredentials = filter(credentials, secret => !empty(secret.value))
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
      replicaTimeout: 2400
      replicaRetryLimit: 0
      manualTriggerConfig: enabled ? null : { parallelism: 1, replicaCompletionCount: 1 }
      scheduleTriggerConfig: enabled ? {
        cronExpression: '0 12 * * *'
        parallelism: 1
        replicaCompletionCount: 1
      } : null
      registries: [ { server: registry.properties.loginServer, identity: identity.id } ]
      secrets: map(activeCredentials, secret => { name: secret.name, value: secret.value })
    }
    template: {
      containers: [
        {
          name: 'autopilot'
          image: '${registry.properties.loginServer}/youtube-autopilot:${imageTag}'
          command: ['python', '-u', 'autopilot_daily.py', enabled ? 'run' : 'check']
          resources: { cpu: 2, memory: '4Gi' }
          env: concat([
            { name: 'AZURE_STORAGE_ACCOUNT_URL', value: storage.properties.primaryEndpoints.blob }
            { name: 'AZURE_STORAGE_CONTAINER', value: container.name }
            { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
            { name: 'AUTOPILOT_ENABLED', value: enabled ? 'true' : 'false' }
            { name: 'AUTOPILOT_WORK_DIR', value: '/work' }
          ], map(activeCredentials, secret => { name: secret.env, secretRef: secret.name }))
        }
      ]
    }
  }
  dependsOn: [storageRole, pullRole]
}

output storageUrl string = storage.properties.primaryEndpoints.blob
output registryName string = registry.name
output registryServer string = registry.properties.loginServer
output containerName string = container.name
output jobName string = '${prefix}-daily'
