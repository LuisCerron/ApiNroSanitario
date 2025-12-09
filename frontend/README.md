Frontend de prueba para consumir la API de `apiNroRegistroSanitario`.

Archivos:
- `index.html`: SPA simple que permite crear/reusar sesiones, listar sesiones, validar o invalidar una sesión y ejecutar `/scrape`.

Uso rápido (PowerShell):
1. Servir los archivos localmente (desde la carpeta `frontend`):

```pwsh
cd frontend
python -m http.server 8000
```

2. Abrir en el navegador: `http://127.0.0.1:8000/`.

Notas:
- Asegúrate de que la API esté corriendo en `http://127.0.0.1:5000` o cambia la URL en el campo "API Base URL".
- Si la API requiere `API_KEY`, pégala en el campo "API Key" del frontend (se enviará como `X-API-Key`).
- El frontend es intencionalmente mínimo; puedes integrarlo dentro del Flask app (copiando `index.html` a la carpeta `static/`) si prefieres servirlo desde el mismo host.
