using './live.bicep'

param deployJob = true
param enabled = true
param command = 'run'
param codeBlob = 'autopilot-20261128-flow-hooks.tar.gz'
param codeSha256 = 'fb05cc7da9e88caa7fe3d448afc0854b33b685051415e1b23505bf2567424e5d'
param serviceSecrets = {
  openrouter: {
    env: 'OPENROUTER_API_KEY'
    value: readEnvironmentVariable('OPENROUTER_API_KEY', '')
  }
  coverr: {
    env: 'COVERR_API_KEY'
    value: readEnvironmentVariable('COVERR_API_KEY', '')
  }
  'azure-openai-endpoint': {
    env: 'AZURE_OPENAI_ENDPOINT'
    value: readEnvironmentVariable('AZURE_OPENAI_ENDPOINT', '')
  }
  'azure-openai-api-key': {
    env: 'AZURE_OPENAI_API_KEY'
    value: readEnvironmentVariable('AZURE_OPENAI_API_KEY', '')
  }
  'azure-openai-deployment': {
    env: 'AZURE_OPENAI_DEPLOYMENT'
    value: readEnvironmentVariable('AZURE_OPENAI_DEPLOYMENT', 'gpt-5.4-mini')
  }
  'azure-openai-api-version': {
    env: 'AZURE_OPENAI_API_VERSION'
    value: readEnvironmentVariable('AZURE_OPENAI_API_VERSION', '2024-12-01-preview')
  }
}
