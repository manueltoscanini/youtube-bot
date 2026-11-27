using './main.bicep'

param deployJob = true
// First deploy a manual, read-only check; set true only after validation.
param enabled = false
param imageTag = 'initial'
param openRouterKey = readEnvironmentVariable('OPENROUTER_API_KEY', '')
param pexelsKey = readEnvironmentVariable('PEXELS_API_KEY', '')
param pixabayKey = readEnvironmentVariable('PIXABAY_API_KEY', '')
param coverrKey = readEnvironmentVariable('COVERR_API_KEY', '')
param telegramToken = readEnvironmentVariable('TELEGRAM_BOT_TOKEN', '')
param telegramChatId = readEnvironmentVariable('TELEGRAM_CHAT_ID', '')
