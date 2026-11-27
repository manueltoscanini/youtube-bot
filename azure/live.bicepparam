using './live.bicep'

param deployJob = true
param enabled = true
param command = 'run'
param codeBlob = 'autopilot-20261127-viral-v2.tar.gz'
param codeSha256 = 'c497d2776642b5656c55dc15fa4ed5d28c01b961a624f1be2a74807ad72f16f7'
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
