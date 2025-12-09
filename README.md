# apiNroRegistroSanitario

Este repositorio contiene una pequeña API que envuelve un scraper Selenium para consultar productos farmacéuticos en el sitio de DIGEMID. El servicio está pensado para usarse en combinación con una sesión de navegador validada manualmente (human-in-the-loop) para resolver captchas y mantener cookies.

Este README explica cómo instalar, ejecutar en local, y cómo hacer un despliegue tipo VPS con Docker Compose (incluyendo un servicio de navegador para pruebas).

Contenido
- Requisitos
- Instalación local (Python)
- Ejecución local (modo desarrollo)
- Ejecutar con Docker Compose (modo prod-simulado)
- Flujo de sesiones y uso (crear/validar/scrapear)
- Notas sobre CDP / captchas
- Troubleshooting


Requisitos
- Python 3.11+ (solo para ejecución local sin Docker)
- Docker & Docker Compose (recomendado para pruebas tipo VPS)
- Google Chrome (para el flujo human-in-the-loop) si vas a ejecutar Chrome en el host


Instalación local (solo Python)
1. Crear/activar tu entorno y luego instalar dependencias:

```powershell
# Desde la carpeta del proyecto
python -m pip install --upgrade pip
python -m pip install -r .\requirements.txt
```


Ejecución local (modo desarrollo)
1. Ejecuta la API directamente (útil para depuración rápida):

```powershell
# Ejecuta el servidor Flask (solo para desarrollo)
python .\api.py
```

2. Endpoints principales (JSON):
- `GET /health` → revisa estado básico y disponibilidad de Redis
- `POST /session/create` → crea metadata de sesión (retorna `session_id`, `debug_port`, `start_command_windows`)
- `POST /session/<id>/validate` → intenta conectar a Chrome vía CDP y guardar cookies
- `POST /session/<id>/invalidate` → elimina sesión y cookies
- `POST /scrape` → ejecuta la búsqueda y devuelve resultados

Nota sobre autenticación: si defines la variable de entorno `API_KEY` antes de arrancar el servicio, se exigirá la cabecera `Authorization: ApiKey <key>` (o `X-API-Key`) en todas las rutas salvo `/health`.


Despliegue con Docker Compose (modo prod-simulado)
Se incluye `docker-compose.prod.yml` que crea los servicios: `redis`, `browser` (selenium/standalone-chrome), `app` (tu servicio) y `nginx` como reverse-proxy.

1. (Opcional) Define una API key en tu entorno para proteger el servicio:

```powershell
$env:API_KEY = 'mi-secret-key'
```

2. Levantar la pila (desde la raíz del repo):

```powershell
docker compose -f .\docker-compose.prod.yml up --build
```

3. Comprobaciones útiles:

```powershell
# Ver contenedores
docker compose -f .\docker-compose.prod.yml ps

# Ver logs combinados
docker compose -f .\docker-compose.prod.yml logs -f
```

4. Probar `/health` (si usas API key, añade cabecera):

```powershell
# Sin API key
Invoke-RestMethod -Uri http://127.0.0.1/health -Method Get

# Con API key
$hdr = @{ Authorization = 'ApiKey mi-secret-key' }
Invoke-RestMethod -Uri http://127.0.0.1/health -Method Get -Headers $hdr
```


Flujo de sesiones y uso (human-in-the-loop)
1. Crear sesión (dev/prod):

```powershell
$hdr = @{ Authorization = 'ApiKey mi-secret-key' } # si aplica
$body = @{ ttl_seconds = 3600; headless = $false } | ConvertTo-Json
Invoke-RestMethod -Uri http://127.0.0.1/session/create -Method Post -Body $body -ContentType 'application/json' -Headers $hdr
```

La respuesta incluye `session_id`, `debug_port` y comandos sugeridos para arrancar Chrome en Windows/Unix.

2. Iniciar Chrome para validar la sesión (opción A: host)

Si quieres usar el Chrome del host (recomendado para el proceso de validación manual): copia el comando `start_command_windows` que te devolvió `/session/create` y ejecútalo en PowerShell, por ejemplo:

```powershell
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=51744 --user-data-dir="C:\ruta\a\sessions\cdp-s_..."
```

En esa ventana de Chrome navega a `https://www.digemid.minsa.gob.pe/rsProductosFarmaceuticos/` y resuelve la verificación (Turnstile) si aparece.

3. Validar la sesión (guardar cookies en Redis):

```powershell
Invoke-RestMethod -Uri http://127.0.0.1/session/<session_id>/validate -Method Post -Body (@{ auto_save = $true } | ConvertTo-Json) -ContentType 'application/json' -Headers $hdr
```

4. Llamar al scraper reusando la sesión:

```powershell
$body = @{ session_id = 's_xxxxxxxx'; nro = 'NG0645' } | ConvertTo-Json
Invoke-RestMethod -Uri http://127.0.0.1/scrape -Method Post -Body $body -ContentType 'application/json' -Headers $hdr
```


Notas sobre CDP / captchas y modos de ejecución
- Flujo recomendado (más robusto): usar Chrome en el host con `--remote-debugging-port` y guardar cookies a través de `/session/<id>/validate`. Este flujo permite resolver manualmente captchas (Turnstile) una vez y luego reusar la sesión.
- En la configuración con `docker-compose.prod.yml` incluimos un servicio `browser` (`selenium/standalone-chrome`) para facilitar pruebas 100% en contenedores. Atención:
	- No todos los contenedores `selenium/standalone-chrome` exponen el puerto CDP (9222) por defecto. Si `curl http://127.0.0.1:9222/json/version` devuelve vacio, el contenedor no expone CDP de forma directa.
	- Para que el `app` se conecte al navegador dentro del contenedor, `session_manager` usa la variable `SESSION_DEBUG_HOST`. En `docker-compose.prod.yml` está configurada como `browser` (el nombre del servicio), de forma que el app puede intentar conectarse a `browser:<port>`.
- Alternativas si el contenedor `browser` no expone CDP:
	1. Cambiar `browser` por otra imagen que sí exponga CDP (por ejemplo `browserless/chrome` o una imagen custom que arranque Chrome con `--remote-debugging-port=9222`). Puedo adaptar el compose si quieres.
	2. Mantener el flujo host-based: arrancar Chrome en tu máquina host y configurar `SESSION_DEBUG_HOST=host.docker.internal` en el servicio `app` para que el contenedor se conecte al Chrome del host.
	3. Implementar un modelo de un contenedor browser por sesión (más trabajo). Puedo esbozar o implementar esto si lo prefieres.


Troubleshooting (problemas comunes)
- Error al construir la imagen relacionado con `groupadd`/`useradd`: si la imagen base no tiene esas utilidades, edita el `Dockerfile` y elimina las líneas de creación de usuario. No son obligatorias.
- `curl http://127.0.0.1:9222/json/version` devuelve vacío: el `browser` no expone CDP; prueba la opción de usar Chrome en host o cambio de imagen.
- Redis no disponible: el endpoint `/health` devuelve `"redis": false`. Asegúrate de que el servicio `redis` está levantado en Docker Compose o añade `REDIS_URL` apuntando a una instancia accesible.


Seguridad y producción
- Antes de exponer el servicio al público, asegúrate de:
	- Definir `API_KEY` y usar HTTPS (nginx puede gestionarlo con certificados).
	- Añadir límites y autenticación a los endpoints sensibles.
	- Poner un mecanismo de rate-limiting y logging estructurado.


¿Quieres que ajuste la configuración para que la imagen `browser` use `browserless/chrome` o que implemente creación de contenedores por sesión? Dime qué prefieres y lo preparo.
