# Piloto diario en Azure for Students

Implementado por separado en `autopilot_daily.py`, `autopilot/` y `viral_intel/`. El motor manual `auto_director_pro.py` queda intacto. **Activo desde el 20/11/2026: ejecución diaria a las 09:00 de Uruguay (12:00 UTC).**

**Actualización del 27/11/2026 (`viral_intel` + Azure OpenAI):** se integró `viral_intel` (radar de *outliers* por competidores de los 3 nichos + desmontaje con IA + generador de ideas deduplicadas) y el enrutamiento de guiones a **Azure OpenAI** (`AzureRouter` con `gpt-5.4-mini`, tope de seguridad diario en `azure_requests`, con respaldo automático a `FreeRouter` si no están configuradas las credenciales de Azure). El historial de videos ya analizados (`viral_intel/seen_master.json`, `viral_intel/<canal>/seen.json`) y la cola de ideas virales (`viral_intel/<canal>/ideas_queue.json`, `latest_radar.json`, `latest_analyses.json`) se persisten en el contenedor Blob privado `autopilot`. Paquete privado `autopilot-20261127-viral-v3.tar.gz`, SHA256 `5ddbcab12fa5ddb72b8678a1fbf54cc7556619842f23f423c814d047f605c0ca` (26 archivos saneados, incluye `yt-dlp` en `requirements.txt`, enriquecimiento oficial vía YouTube Data API + fallback por metadatos si `yt-dlp` recibe bloqueo de IP en la nube, auto-reparación de conteo de palabras en `AzureRouter` y soporte opcional por variables de entorno `AUTOPILOT_CHANNELS`/`AUTOPILOT_BATCH_PER_CHANNEL`). Secretos `AZURE_OPENAI_*` inyectados por `live.bicepparam` desde variables de entorno.

**Actualización del 21/11/2026:** objetivo de seis subidas por canal y 18 en total por día, con horarios nuevos de publicación 09:00, 11:00, 13:00, 15:00, 17:00 y 20:00 UTC−3. Se anexan al final de cada cola; las fechas existentes se conservan. Paquete privado `autopilot-20261121-six.tar.gz`, SHA256 `dd08b9ca3774c4845bfed26995c38be41878cbc83d6677077fa88796e78e8ad2`. Timeout ampliado a 7200 segundos, mismos 2 vCPU/4 GiB y cero reintentos de plataforma. Se mantienen las 40 solicitudes gratuitas por día UTC: 18 subidas es el objetivo máximo y puede quedar incompleto por errores del proveedor. Las 64 pruebas pertinentes pasan.

La ejecución automática del 21/11 a las 09:00 terminó sin subidas nuevas: guiones vacíos y luego `Free models unavailable after three attempts`. El historial del piloto conserva sólo dos subidas confirmadas del 20/11, ambas CosmoBite. La consulta directa posterior confirmó publicaciones de la cola previa en los tres canales y reservas de 66/80/30 videos, respectivamente. Una prueba mínima de OpenRouter volvió a responder con costo cero y dejó el contador persistente del día en nueve solicitudes. Se inició `ytpilot-daily-985s291` con el paquete nuevo; el arranque confirmó la descarga privada y el checksum. Esto no acredita todavía un lote completo de 18 subidas. Evidencia privada en `azure/.validation/*20261121*`.

**Prueba supervisada de diez CryptoBite del 21/11, completada:** `ytpilot-daily-7c6y7wp` terminó `Succeeded` a las 11:09 UTC−3, tras unos 50 minutos. Antes se reconciliaron las dos subidas de CryptoBite de la corrida anterior, ambas ya procesadas. El lote nuevo usó diez guiones educativos preparados en `azure/crypto10_storyboards.json` y el mismo render/uploader, sin consumir nuevas solicitudes OpenRouter. Los diez IDs se verificaron directamente en YouTube: privados, procesamiento satisfactorio y fechas correctas. Quedaron para el 03/12 a las 11:00, 13:00, 15:00, 17:00 y 20:00, y el 04/12 a las 09:00, 11:00, 13:00, 15:00 y 17:00, hora de Uruguay. Las fechas originales se conservaron; las publicaciones anteriores que llegaron a su hora se reconocen como públicas. La consulta por IDs verificó un mínimo de 47 programados en CryptoBite: las páginas del playlist omiten IDs distintos entre lecturas, por lo que el conteo final combina las páginas con los IDs originales y los diez nuevos.

Se usó un override exclusivo de esa ejecución, con el paquete privado `autopilot-20261121-crypto10.tar.gz` (SHA256 `7083985ffbb73e2ff8abaa01ef7705520c2939a5fbcaec0816ea884bb0ac7800`); la configuración diaria siguió apuntando al paquete de seis por canal y al cron de las 09:00. El runner `azure/crypto10_trial.py` conserva un registro duradero de los diez intentos y espera hasta quince minutos por procesamiento, evitando repetir una subida incierta. Pasaron 68 pruebas. Se revisó visualmente una muestra vertical 1080×1920 de 60,777 segundos con audio, subtítulos y cierre de CryptoBite. Evidencia privada: `azure/.validation/crypto10-final-verification.json`, `crypto10-completed.log`, `crypto10-daily-config-after.json` y `crypto10-preview.mp4`; registro duradero en Blob `trials/crypto10-20261121.json`. Esta prueba valida render, subida y programación; no demuestra fiabilidad del generador gratuito diario.

## Despliegue actual

Está desplegado `ytpilot-daily` en el grupo `youtube-autopilot`, Canada Central. El almacenamiento privado es `ytp3dzadlrijn7uw`, con estado y credenciales en `autopilot` y código saneado en `deployments`. La identidad `ytpilot-identity` tiene acceso por RBAC; no se usan claves de almacenamiento ni URLs SAS para el piloto.

La plantilla actual es `azure/live.bicep`: usa la API 2026-07-01 para crear explícitamente `ytpilot-jobs-environment` en modo `WorkloadProfiles`. Los entornos Express no admiten Jobs. No configura Log Analytics ni un registro ACR. El proceso `azure/bootstrap.py` descarga el paquete privado con identidad administrada, verifica su SHA256 y prepara Python/FFmpeg/Playwright en cada arranque. El límite actual es 120 minutos por ejecución con 2 vCPU/4 GiB para el lote ampliado de 18 videos. Es un máximo de cómputo, no tiempo de ejecución garantizado ni una garantía de cobertura por la franquicia gratuita. Los pasos antiguos de ACR que figuran abajo se conservan como alternativa, no describen el despliegue actual.

La comprobación previa autentica los tres canales: 100 videos únicos en CosmoBite, 100 en MythosBite y 64 en CryptoBite. YouTube repite algunos IDs en el playlist: se verifica la cobertura de todas las entradas antes de deduplicar las consultas de detalles. Telegram sigue deshabilitado porque faltan su token y chat ID.

Verificación local de esta activación:

```powershell
.venv-autopilot/Scripts/python.exe -X utf8 -m unittest test_azure_bootstrap test_autopilot test_autopilot_queue test_auto_director_captions test_auto_director_outro -q
```

La prueba real confirmó dos videos nuevos de CosmoBite, procesados y programados para el 14/12/2026 a las 13:00 y 17:00 UTC−3 (IDs `VpC3mrGV890`, `XseAqq7xm44`). Se verificaron por ID todas las fechas originales de CosmoBite y se comprobaron también las otras dos colas: sin cambios. La paginación de YouTube puede variar qué IDs muestra entre lecturas; las comprobaciones de preservación se hacen por los IDs originales, no por presencia en una página.

Los intentos de prueba consumieron las 40 solicitudes del piloto del 20/11 UTC, con varias respuestas gratuitas vacías/inválidas. El límite detuvo el lote; no hubo subidas nuevas a MythosBite o CryptoBite en esta prueba. El contador se renueva al cambiar la fecha UTC (21:00 de Uruguay). El primer lote diario con presupuesto renovado será el 21/11 a las 09:00. Nueve es un máximo, no una garantía cuando el servicio gratuito devuelve errores o guiones inválidos. Se conserva el límite de 40 solicitudes y no se habilitan modelos pagos.

Configuración leída desde Azure el 20/11: cron `0 12 * * *`, 2 vCPU/4 GiB, timeout entonces de 3600 segundos, una réplica y cero reintentos de plataforma. `azure/live.bicepparam` reproduce la activación con el paquete y timeout actualizados el 21/11; las claves se leen de variables de entorno, nunca se guardan en el archivo. `azure/.validation/final-live-config.json` y `final-queue-verification.json` contienen las comprobaciones originales sin secretos. Para deshabilitar el cron, cambiar `enabled` a `false` en **live.bicepparam**, cargar las claves en el proceso como en el ejemplo anterior y volver a desplegar `pilot-job`; no usar el archivo antiguo de ACR para administrar este trabajo.

El límite actual de 120 minutos incrementa el cómputo máximo posible: dos horas diarias durante 31 días asignarían hasta 446.400 vCPU-segundos y 892.800 GiB-segundos. La duración real puede ser menor; los demás recursos de la suscripción también consumen franquicia/crédito. No se promete costo cero para Azure.

## Qué hace

- Consulta todas las páginas del playlist de subidas del canal autenticado y los detalles de cada video, incluidos privados y programados. Un escaneo incompleto impide continuar. Comprueba el handle inicialmente y fija el ID del canal en el estado.
- Cruza esos títulos con los catálogos locales, la semilla importada y el historial del piloto. Los últimos 100 títulos alimentan los prompts; la comparación local revisa todos. Revisa otra vez inmediatamente antes de subir. Si encuentra un duplicado, elige otro tema, hasta tres intentos.
- Máximo seis intentos de subida por canal y 18 en total por día UTC−3. Un intento con respuesta incierta consume un lugar y pausa ese canal hasta reconciliarlo. Son objetivos máximos: no promete 18 resultados cuando faltan servicios o cuota. Las subidas manuales ajenas al piloto consumen cuota de Google, pero no forman parte de este contador local.
- Agrega a la cola existente a las **09:00, 11:00, 13:00, 15:00, 17:00 y 20:00 UTC−3**, con dos horas mínimas de anticipación. Nunca completa huecos anteriores al último horario existente ni agrega un séptimo video a una fecha. No mueve las publicaciones ya programadas. Son horarios iniciales para probar; [YouTube recomienda observar la audiencia](https://support.google.com/youtube/answer/141805/discovery-optimisation-tips), no hay un horario universal garantizado.
- Usa por defecto `baidu/ernie-5.5-flash-preview:free`, comprobado con guion completo y costo cero, evitando la selección aleatoria de modelos que agotaron la respuesta en razonamiento. Se puede indicar una lista de modelos `:free` o `openrouter/free`, separados por coma en `OPENROUTER_FREE_MODELS`. Tres intentos HTTP, separación mínima de 3,1 segundos y presupuesto persistente de **40 solicitudes por día UTC**, contando errores. Pide tema, hook, guion completo y seis búsquedas visuales en una misma respuesta, con fórmulas incorporadas desde la skill `hook-formulas`. El motor manual usa el mismo prompt con el tema indicado. No hay ampliación ni selección de tema por separado: un guion incompleto se reintenta completo. Un éxito normal consume una solicitud; los reintentos consumen más. Sin alternativa paga. La disponibilidad y cuota restante de la cuenta siguen dependiendo de OpenRouter.
- Renderiza en una carpeta aislada con los mismos subtítulos, voz y cierre del canal. No llama al uploader del motor ni modifica sus catálogos o videos manuales.
- Guarda el MP4 pendiente en Blob antes de subir. Persiste la intención y una marca única en la descripción antes de `videos.insert`. Si se pierde la respuesta, busca esa marca; **no vuelve a insertar a ciegas**. Espera hasta 55 segundos por procesamiento satisfactorio y la programación esperada; si faltan, conserva el archivo para la próxima reconciliación. Sólo entonces limpia los archivos propios y registra la limpieza para no repetirla cada día.
- Un único parte diario de Telegram, opcional. Al finalizar el intento diario vuelve a consultar las colas reales de los tres canales, aunque haya fallado la generación de alguno. El mensaje incluye **ALERTA por cada canal con 42 videos programados o menos**: una reserva equivalente a siete días a seis videos diarios. Cuenta sólo videos privados con `publishAt` futuro, excluye fallidos y no cuenta borradores sin fecha. Indica cantidad, reserva aproximada y última fecha; un escaneo fallido se informa como cola no verificada, nunca como vacía. La alerta se repite dentro del parte de cada día mientras la reserva siga baja, sin mensajes adicionales en el mismo día. Es un control diario, no monitoreo permanente. Guarda la intención de envío antes de contactar Telegram; una respuesta perdida puede ocasionar que ese parte no llegue, pero no se reenvía automáticamente.

## Estado y credenciales

En la PC usa `.autopilot-state/` con bloqueo de proceso; en Azure, un contenedor **privado** `autopilot` en Blob Storage con lease renovable de 60 segundos. Si pierde el lease, deja de guardar e iniciar subidas. Todas las ejecuciones deben compartir la misma cuenta/contenedor para que el bloqueo y los límites sean efectivos.

El estado contiene el historial, contadores y horarios. `credentials/<canal>.json` contiene los tokens de Google. La importación convierte tus `token.pickle` locales de confianza; no pone credenciales en la imagen ni abre un navegador en Azure. El proceso actualiza las credenciales al refrescarlas. La copia manual de los pickles queda sin tocar.

La copia de los catálogos en la nube es una semilla. Los videos manuales nuevos se detectan en YouTube; los temas manuales que nunca se subieron requieren volver a importar la semilla. No se puede garantizar detectar dos relatos semánticamente iguales con títulos totalmente distintos ni coordinar una subida manual concurrente fuera del piloto.

## Comprobaciones locales seguras

Desde la carpeta del proyecto, en PowerShell:

```powershell
python autopilot_daily.py plan
python -m venv --system-site-packages .venv-autopilot
.venv-autopilot/Scripts/python.exe -m pip install 'azure-storage-blob>=12.24,<13' 'azure-identity>=1.19,<2'
.venv-autopilot/Scripts/python.exe autopilot_daily.py import-local
.venv-autopilot/Scripts/python.exe autopilot_daily.py check
.venv-autopilot/Scripts/python.exe -m unittest test_autopilot test_autopilot_queue test_auto_director_captions test_auto_director_outro -q
```

`plan` no contacta servicios. `check` sólo lee YouTube y refresca tokens; guarda su resultado en `checks/latest.json`. `reconcile` sólo comprueba subidas anteriores y limpia las ya confirmadas; nunca inserta videos. `run` está bloqueado salvo que `AUTOPILOT_ENABLED=true` esté configurado explícitamente. La `.env` local carga únicamente claves de servicios y Telegram, sin activar la publicación.

## Despliegue por etapas — comandos preparados, no ejecutados

Requiere Azure CLI, Bicep, permisos de creación de recursos/roles y una región admitida por tu suscripción. Usar siempre el mismo grupo de recursos y prefijo al repetir. Los pasos siguientes **crean servicios facturables**; el último activa la publicación.

1. Crear infraestructura sin job. El registro Basic empieza a facturar aunque todavía no haya videos.

```powershell
$pilotGroup = 'youtube-autopilot'
$pilotRegion = 'eastus'
az account show --query '{name:name,state:state}' -o json
az group create --name $pilotGroup --location $pilotRegion
az deployment group create --name pilot-bootstrap --resource-group $pilotGroup --template-file azure/main.bicep
$pilotOutputs = az deployment group show --name pilot-bootstrap --resource-group $pilotGroup --query properties.outputs -o json | ConvertFrom-Json
$pilotRegistry = $pilotOutputs.registryName.value
$env:AZURE_STORAGE_ACCOUNT_URL = $pilotOutputs.storageUrl.value
```

2. Dar a tu usuario permiso de datos e importar credenciales en el Blob privado. La identidad del job ya recibe su propio permiso desde Bicep. La propagación del rol puede demorar unos minutos.

```powershell
$pilotUser = az ad signed-in-user show --query id -o tsv
$pilotStorageName = ([uri]$env:AZURE_STORAGE_ACCOUNT_URL).Host.Split('.')[0]
$pilotStorageId = az storage account show --name $pilotStorageName --resource-group $pilotGroup --query id -o tsv
az role assignment create --assignee-object-id $pilotUser --assignee-principal-type User --role 'Storage Blob Data Contributor' --scope "$pilotStorageId/blobServices/default/containers/autopilot"
.venv-autopilot/Scripts/python.exe autopilot_daily.py import-local
.venv-autopilot/Scripts/python.exe autopilot_daily.py check
```

3. Armar **sólo el contexto saneado** y construir la imagen. Nunca mandar toda esta carpeta del proyecto a un build: el motor original contiene valores de claves de respaldo, además de existir tokens y `.env` locales. El preparador elimina esos respaldos de la copia y rechaza una carpeta de destino existente para no reutilizar archivos extra.

```powershell
python azure/prepare_context.py --output .azure-build-initial
az acr build --registry $pilotRegistry --image youtube-autopilot:initial .azure-build-initial
```

ACR Tasks puede no estar habilitado en algunas suscripciones de estudiantes. Alternativa con Docker instalado: `az acr login`, construir desde `.azure-build-initial` y subir la imagen con ese mismo tag. No está instalado Docker en esta PC; la construcción Linux queda pendiente de la primera prueba en Azure. Para cambios posteriores usar un contexto y tag nuevos, y cambiar `imageTag` en `azure/job.bicepparam`.

4. Cargar las claves en variables del proceso sin imprimirlas y desplegar el job **manual en modo check**. `job.bicepparam` lee esas variables; no guardar valores de secretos en ese archivo. La `.env` debe contener `OPENROUTER_API_KEY`; para el parte, agregar `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID`. Configurar Pixabay o Coverr como fuentes alternativas. El motor actual consulta Pexels por navegador; pasar `PEXELS_API_KEY` todavía no cambia ese comportamiento. La integración oficial de Pexels queda pendiente.

```powershell
$pilotKeys = 'OPENROUTER_API_KEY','PEXELS_API_KEY','PIXABAY_API_KEY','COVERR_API_KEY','TELEGRAM_BOT_TOKEN','TELEGRAM_CHAT_ID'
Get-Content .env | ForEach-Object {
    $pilotPair = $_.Split('=', 2)
    if ($pilotPair.Count -eq 2 -and $pilotPair[0].Trim() -in $pilotKeys) {
        Set-Item -Path "Env:$($pilotPair[0].Trim())" -Value $pilotPair[1].Trim().Trim('"').Trim("'")
    }
}
az deployment group create --name pilot-job --resource-group $pilotGroup --parameters azure/job.bicepparam
az containerapp job start --name ytpilot-daily --resource-group $pilotGroup
az containerapp job execution list --name ytpilot-daily --resource-group $pilotGroup -o table
az storage blob download --auth-mode login --account-name $pilotStorageName --container-name autopilot --name checks/latest.json --file azure/.validation/cloud-check.json --overwrite
```

Revisar que el JSON tenga una fecha nueva, tres canales verificados y `errors` vacío. Este paso aún no prueba Edge TTS, descargas o FFmpeg en Linux ni envía Telegram.

5. **Activación final:** cambiar `param enabled = false` a `true` en `azure/job.bicepparam` y repetir el despliegue `pilot-job`. Pasará a cron `0 12 * * *` (**09:00 local**) y el comando a `run`. Para detenerlo, volver a `false` y desplegar: queda manual y en modo lectura. Si hay una ejecución en curso, detenerla también desde Azure; la siguiente reconciliará cualquier subida incierta.

Para volver a usar el estado local después de estas pruebas: `Remove-Item Env:AZURE_STORAGE_ACCOUNT_URL`. **No activar a la vez un estado local y otro en la nube**: sus contadores y bloqueos son independientes.

## Fallos y operación

- Logs diarios privados: `logs/AAAA-MM-DD.log`; resumen y catálogo persistente: `state.json`. No publicar ni pegar `credentials/` o `state.json` completos. No enviar claves por Telegram; el bot las oculta en los mensajes y logs conocidos.
- `uncertain`/`uploading`: ejecutar `reconcile` o dejar que lo haga la próxima corrida. Si la marca no aparece, el canal queda pausado. Revisar Studio y la sesión de subida antes de resolver manualmente el estado; no borrar el intento para “probar otra vez”.
- Un canal que agota sus tres intentos queda registrado como fallido por ese día; los otros continúan. Una cuota global de Google o el presupuesto gratuito agotado detienen las nuevas generaciones. Una corrida incompleta termina con código 1 y no recibe reintentos automáticos de Azure.
- Límite de 12 trabajos pendientes. Los inciertos no se purgan automáticamente. El disco del contenedor es temporal; el MP4 pendiente en Blob permite sobrevivir a un reinicio.
- Configuración: una réplica, 2 vCPU, 4 GiB, timeout de 40 minutos y cero reintentos de plataforma. No se midió aún cuánto tarda el render real en esa máquina; si se agota el tiempo, se conserva el estado y no se garantiza el parte de Telegram. Primero medir una corrida supervisada antes de dejarlo diez meses solo.
- Mantener la misma cuenta/contenedor al actualizar la imagen. Cambiar de almacenamiento reinicia la memoria y los contadores. No subir el estado a un repositorio.

## Presupuesto y límites verificados el 18/11/2026

Los $100 disponibles se pueden usar en este diseño, pero no garantizan un año: dependen del vencimiento de tu crédito, servicios ya existentes, región, builds y tráfico.

[Container Apps Consumption](https://learn.microsoft.com/en-us/azure/container-apps/billing) incluye 180.000 vCPU-segundos y 360.000 GiB-segundos mensuales por suscripción. Una ejecución de 40 minutos al día durante 31 días con 2 vCPU/4 GiB usa 148.800/297.600 respectivamente: entraría en esa franquicia **si está disponible y no hay más ejecuciones**. Esto es cálculo de asignación, no una medición de que nueve videos terminen en 40 minutos. El timeout y el presupuesto gratuito de 40 solicitudes OpenRouter/día se mantienen: habrá que medir el lote ampliado antes de activar el cron.

El registro privado Basic tiene costo aun sin ejecutar el bot; la [API pública de precios de Azure](https://prices.azure.com/api/retail/prices?%24filter=serviceName%20eq%20%27Container%20Registry%27%20and%20armRegionName%20eq%20%27eastus%27%20and%20skuName%20eq%20%27Basic%27%20and%20priceType%20eq%20%27Consumption%27) informó USD 0,1666/día en East US al consultar: unos USD 5 por 30 días. Blob, operaciones, builds y red se suman. No hay VM permanente, Log Analytics ni perfil Dedicated en la plantilla. Revisar Cost Management después de la primera corrida y configurar un presupuesto; sus avisos no son un corte automático de gasto.

[YouTube actualizó `videos.insert`](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert): la documentación actual indica 100 llamadas diarias en el bucket Video Uploads, una unidad por llamada. Por eso nueve es nuestra política, no una deducción de la vieja tarifa de 1.600/10.000. Confirmar la cuota concreta del proyecto en Google Cloud.

[OpenRouter gratuito](https://openrouter.ai/collections/free-models/) ofrece un router gratuito y modelos `:free`; los límites generales publicados son 20 solicitudes/minuto y 50/día sin compras suficientes de créditos. Otras herramientas con tu misma cuenta pueden consumir parte de esa cuota. El piloto guarda un tope propio de 40, pero no puede reservar cuota global.

[OAuth en Production](https://developers.google.com/identity/protocols/oauth2#expiration) evita la caducidad de siete días propia de Testing con estos permisos, pero un refresh token todavía puede ser revocado o expirar por otras causas. El piloto se detiene y avisa; la reautorización, si hace falta, se hace localmente y después se reimportan los tokens.
