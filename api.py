from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.keys import Keys
import time
import os
import traceback
from bs4 import BeautifulSoup
import re

import session_manager
from flask import Flask, request, jsonify

def extraer_datos_modal(driver, registro=None):
    """Extracción simplificada del modal usando BeautifulSoup cuando se dispone de un `driver`."""
    try:
        wait = WebDriverWait(driver, 10)
        # Wait for modal content to be present
        modal_el = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".modal.show .modal-content")))
        modal_html = modal_el.get_attribute('outerHTML')
        # Save modal HTML for debugging
        try:
            fname = f"modal_{(registro or 'unknown')}_{int(time.time())}.html"
            with open(os.path.join(os.path.dirname(__file__), fname), 'w', encoding='utf-8') as fm:
                fm.write(modal_html)
        except Exception:
            pass

        soup = BeautifulSoup(modal_html, 'html.parser')
        mapping = {
            'R.S:': 'rs', 'R.S Anterior:': 'rs_anterior', 'Fecha Venc:': 'fecha_vencimiento',
            'Situación:': 'situacion', 'Titular:': 'titular', 'Cat. Titular:': 'categoria_titular',
            'Producto:': 'nombre_producto', 'Forma Farmacéutica:': 'forma_farmaceutica',
            'Fabricante:': 'fabricante', 'Procedencia:': 'procedencia',
            'Exp. de la Fórmula C.C.:': 'exp_formula', 'Clasificación:': 'clasificacion',
            'Rubro:': 'rubro', 'Liberación:': 'liberacion', 'Condición de Venta:': 'condicion_venta',
            'Composición:': 'composicion', 'Vías de Administración:': 'vias_administracion',
            'Presentación:': 'presentacion'
        }
        datos = {}
        # 1) Try existing mapping strategy (label text search)
        for label, key in mapping.items():
            node = soup.find(string=lambda t: t and label.strip() in t)
            val = ''
            if node:
                parent = node.parent
                txt = parent.get_text(separator=' ', strip=True)
                val = txt.replace(label, '', 1).strip()
            datos[key] = val

        # 2) Try extracting table rows <tr><th>Label</th><td>Value</td>
        try:
            for tr in soup.select('tr'):
                cells = tr.find_all(['th', 'td'])
                if len(cells) >= 2:
                    label = cells[0].get_text(separator=' ', strip=True)
                    value = cells[1].get_text(separator=' ', strip=True)
                    for k_label, key in mapping.items():
                        if k_label.replace(':','').strip().lower() in label.lower():
                            if not datos.get(key):
                                datos[key] = value
        except Exception:
            pass

        # 3) Try <dt>/<dd>
        try:
            dts = soup.find_all('dt')
            for dt in dts:
                dd = dt.find_next_sibling('dd')
                if dd:
                    label = dt.get_text(separator=' ', strip=True)
                    value = dd.get_text(separator=' ', strip=True)
                    for k_label, key in mapping.items():
                        if k_label.replace(':','').strip().lower() in label.lower():
                            if not datos.get(key):
                                datos[key] = value
        except Exception:
            pass

        # 4) Generic pairs like <b>Label:</b> Value or <strong>Label:</strong> Value
        try:
            for b in soup.find_all(['b', 'strong']):
                txt = b.get_text(separator=' ', strip=True)
                if ':' in txt:
                    label = txt
                    value = ''
                    # First try: check if there's a sibling <p> element with the value
                    # This handles cases like: <strong>R.S:</strong><p>EN05216</p>
                    next_p = b.find_next_sibling('p')
                    if next_p:
                        value = next_p.get_text(separator=' ', strip=True)
                    else:
                        # Fallback: value may be in the sibling text node
                        sib = b.next_sibling
                        if sib:
                            value = isinstance(sib, str) and sib.strip() or getattr(sib, 'get_text', lambda **k: '')(separator=' ', strip=True)
                    
                    for k_label, key in mapping.items():
                        if k_label.replace(':','').strip().lower() in label.lower():
                            if not datos.get(key):
                                datos[key] = value.strip()
        except Exception:
            pass
        
        # 4.5) Handle div-based structure: <div><strong>Label:</strong><p>Value</p></div>
        # This specifically handles the col-md-3/col-md-6 layout used for R.S, Situación, etc.
        try:
            for div in soup.find_all('div', class_=lambda c: c and ('col-md' in c or 'ms-auto' in c)):
                strong = div.find('strong')
                if strong:
                    label = strong.get_text(separator=' ', strip=True)
                    # Look for a <p> sibling inside the same div
                    p_tag = div.find('p')
                    if p_tag:
                        value = p_tag.get_text(separator=' ', strip=True)
                        for k_label, key in mapping.items():
                            if k_label.replace(':','').strip().lower() in label.lower():
                                if not datos.get(key):
                                    datos[key] = value
        except Exception:
            pass

        # 5) Fallback: look for lines like 'Label: Value' anywhere in text
        try:
            text = soup.get_text(separator='\n', strip=True)
            for line in text.split('\n'):
                if ':' in line:
                    parts = line.split(':', 1)
                    label = parts[0].strip()
                    value = parts[1].strip()
                    for k_label, key in mapping.items():
                        if k_label.replace(':','').strip().lower() == label.lower():
                            if not datos.get(key):
                                datos[key] = value
        except Exception:
            pass

        # Normalize all extracted values: collapse whitespace and trim
        try:
            for k, v in list(datos.items()):
                if v is None:
                    datos[k] = ''
                    continue
                if not isinstance(v, str):
                    try:
                        v = str(v)
                    except Exception:
                        v = ''
                # Collapse whitespace (spaces, newlines, tabs) to single space and strip
                v = re.sub(r"\s+", " ", v).strip()
                datos[k] = v
        except Exception:
            pass

        # Try to close the modal gracefully: click close buttons, press ESC, then fallback to JS removal
        closed = False
        try:
            # common selectors for modal close buttons
            close_selectors = [
                ".modal.show button[data-dismiss='modal']",
                ".modal.show .btn-close",
                ".modal.show button.close",
                ".modal.show .modal-footer button",
                ".modal.show .modal-header button"
            ]
            for sel in close_selectors:
                try:
                    els = driver.find_elements(By.CSS_SELECTOR, sel)
                    if els:
                        driver.execute_script("arguments[0].click();", els[0])
                        closed = True
                        break
                except Exception:
                    continue
        except Exception:
            pass

        if not closed:
            try:
                # Send ESC to body as a fallback
                body = driver.find_element(By.TAG_NAME, 'body')
                body.send_keys(Keys.ESCAPE)
                closed = True
            except Exception:
                pass

        if not closed:
            try:
                driver.execute_script("document.querySelectorAll('.modal, .modal-backdrop').forEach(e=>e.remove());")
                closed = True
            except Exception:
                pass

        # Wait until modal is gone (or timeout)
        try:
            wait.until(EC.invisibility_of_element_located((By.CSS_SELECTOR, ".modal.show")))
        except Exception:
            # ignore — if modal still present, proceed with extracted data
            pass

        return datos
    except Exception:
        return None

import signal


def buscar_y_extraer_detalles(registro_sanitario, driver):
    """Toma un driver de Selenium y realiza la búsqueda y extracción."""
    
    # Note: signal-based timeouts removed because they don't work reliably
    # when running inside threaded WSGI servers or worker threads. WebDriver
    # timeouts and explicit waits are used instead.

    todos_los_detalles = []
    error_occurred = False
    try:
        print(f"[{driver.session_id}] Starting scrape for {registro_sanitario}")
        
        print(f"[{driver.session_id}] Waiting for search box...")
        wait = WebDriverWait(driver, 60)
        input_xpath = "//label[contains(., 'Registro Sanitario')]/following::input[1]"
        search_box = wait.until(EC.element_to_be_clickable((By.XPATH, input_xpath)))
        print(f"[{driver.session_id}] Search box found.")
        
        search_box.clear()
        search_box.send_keys(registro_sanitario)
        print(f"[{driver.session_id}] Sent keys: {registro_sanitario}")
        time.sleep(0.5)
        # Try clicking a specific "Realizar Consulta" button first (case-insensitive),
        # then fall back to Enter / generic buttons / form dispatch.
        submitted = False
        try:
            rc_btn = wait.until(EC.element_to_be_clickable((By.XPATH, "//button[contains(translate(normalize-space(.),'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'realizar consulta')]") ))
            driver.execute_script("arguments[0].click();", rc_btn)
            submitted = True
            print(f"[{driver.session_id}] Clicked 'Realizar Consulta' button.")
        except Exception:
            pass

        if not submitted:
            try:
                search_box.send_keys(Keys.ENTER)
                submitted = True
                print(f"[{driver.session_id}] Sent Enter to search box.")
            except Exception:
                pass

        if not submitted:
            try:
                # Try to find a generic submit/search button (contains 'buscar')
                possible = driver.find_elements(By.XPATH, "//button[contains(translate(normalize-space(.),'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'buscar') or @type='submit']")
                if possible:
                    driver.execute_script("arguments[0].click();", possible[0])
                    submitted = True
                    print(f"[{driver.session_id}] Clicked generic search button.")
            except Exception:
                pass

        if not submitted:
            try:
                print(f"[{driver.session_id}] Submitting form via dispatch...")
                driver.execute_script("document.forms['formDatos'].dispatchEvent(new Event('submit', {bubbles:true, cancelable:true}));")
                submitted = True
                print(f"[{driver.session_id}] Form submitted via dispatch.")
            except Exception:
                print(f"[{driver.session_id}] Couldn't submit the form via any method.")
        
        print(f"[{driver.session_id}] Waiting for table...")
        wait.until(EC.presence_of_element_located((By.XPATH, "//table")))
        print(f"[{driver.session_id}] Table found.")
        time.sleep(1)

        # Iterate over table rows robustly to avoid StaleElementReference
        try:
            # Count rows
            rows = driver.find_elements(By.XPATH, "//table//tbody//tr")
            total = len(rows)
            print(f"[{driver.session_id}] Found {total} table rows.")
            for idx in range(1, total + 1):
                print(f"[{driver.session_id}] Processing row {idx}/{total}...")
                try:
                    # Re-query the detail button for the current row to avoid stale refs
                    boton_xpath = (
                        f"(//table//tbody//tr)[{idx}]//button["
                        "contains(translate(normalize-space(.),'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'detalle')"
                        " or contains(., 'Detalle')]")
                    boton = WebDriverWait(driver, 6).until(EC.element_to_be_clickable((By.XPATH, boton_xpath)))
                    # Ensure visible and in view
                    try:
                        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", boton)
                    except Exception:
                        pass
                    driver.execute_script("arguments[0].click();", boton)

                    # Wait for modal to appear
                    try:
                        WebDriverWait(driver, 10).until(EC.visibility_of_element_located((By.CSS_SELECTOR, ".modal.show .modal-content")))
                    except Exception:
                        print(f"[{driver.session_id}] Modal did not appear for row {idx}.")

                    # Extract modal data (pass registro for easier debugging)
                    detalles = extraer_datos_modal(driver, registro=registro_sanitario)
                    if detalles:
                        todos_los_detalles.append(detalles)
                        print(f"[{driver.session_id}] Modal data appended for row {idx}.")
                    else:
                        print(f"[{driver.session_id}] No modal data for row {idx}.")

                    # Attempt to close the modal robustly
                    closed = False
                    try:
                        close_selectors = [
                            ".modal.show [data-bs-dismiss='modal']",
                            ".modal.show .btn-close",
                            ".modal.show button.close",
                            ".modal.show .modal-footer button",
                            ".modal.show button[aria-label='Close']",
                            ".modal.show button.btn-danger"
                        ]
                        for sel in close_selectors:
                            try:
                                els = driver.find_elements(By.CSS_SELECTOR, sel)
                                if els:
                                    driver.execute_script("arguments[0].click();", els[0])
                                    closed = True
                                    break
                            except Exception:
                                continue
                    except Exception:
                        pass

                    if not closed:
                        try:
                            body = driver.find_element(By.TAG_NAME, 'body')
                            body.send_keys(Keys.ESCAPE)
                            closed = True
                        except Exception:
                            pass

                    if not closed:
                        try:
                            driver.execute_script("document.querySelectorAll('.modal, .modal-backdrop').forEach(e=>e.remove()); document.body.classList.remove('modal-open');")
                            closed = True
                        except Exception:
                            pass

                    try:
                        WebDriverWait(driver, 5).until(EC.invisibility_of_element_located((By.CSS_SELECTOR, ".modal.show")))
                    except Exception:
                        # If still present, continue anyway after a short sleep
                        time.sleep(0.5)

                except Exception as inner_e:
                    print(f"[{driver.session_id}] Could not process row {idx}: {inner_e}")
                    # Continue to next row even on error
                    try:
                        driver.execute_script("document.querySelectorAll('.modal, .modal-backdrop').forEach(e=>e.remove()); document.body.classList.remove('modal-open');")
                    except Exception:
                        pass
                finally:
                    time.sleep(0.2)
        except Exception:
            print(f"[{driver.session_id}] No table rows found or error iterating rows.")

    except Exception as e:
        # If any error occurs during scraping, mark error and print traceback
        error_occurred = True
        traceback.print_exc()
    finally:
        try:
            html_path = os.path.join(os.path.dirname(__file__), 'last_page.html')
            with open(html_path, 'w', encoding='utf-8') as f:
                f.write(driver.page_source)
            screenshot_path = os.path.join(os.path.dirname(__file__), 'last_screenshot.png')
            driver.save_screenshot(screenshot_path)
        except Exception:
            pass
    return todos_los_detalles

app = Flask(__name__)
API_KEY = os.environ.get('API_KEY')

@app.before_request
def require_api_key():
    # Allow preflight requests through without API key check
    if request.method == 'OPTIONS':
        return
    if not API_KEY:
        return
    if request.path == '/health':
        return
    auth = request.headers.get('Authorization', '')
    provided = None
    if auth.startswith('ApiKey '):
        provided = auth.split(' ', 1)[1].strip()
    if not provided:
        provided = request.headers.get('X-API-Key')
    if provided != API_KEY:
        return jsonify({"error": "Unauthorized"}), 401


@app.after_request
def add_cors_headers(response):
    # Allow cross-origin requests from any origin for local testing.
    # Adjust the origin in production as needed.
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET,POST,OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type,Authorization,X-API-Key'
    return response

@app.route('/health', methods=['GET'])
def health():
    redis_ok = False
    try:
        r = session_manager.get_redis_client()
        if r:
            redis_ok = r.ping()
    except Exception:
        redis_ok = False
    return jsonify({"status": "ok", "redis": redis_ok})

@app.route('/session/create', methods=['POST'])
def create_session_endpoint():
    print("Received request to /session/create")
    data = request.get_json(force=True) if request.data else {}
    ttl = data.get('ttl_seconds', 3600)
    headless = bool(data.get('headless', False))
    prefer_reuse = data.get('prefer_reuse', True)
    
    # Prefer reusing an existing validated session if requested
    meta = None
    driver = None
    if prefer_reuse:
        try:
            meta, driver = session_manager.get_validated_session()
            if meta and driver:
                print(f"Reusing validated session {meta.get('session_id')}")
        except Exception:
            meta = None

    if not meta:
        print("Calling session_manager.create_session...")
        meta = session_manager.create_session(ttl_seconds=ttl, headless=headless)
        print(f"session_manager.create_session returned: {meta}")
        if "error" in meta:
            return jsonify(meta), 500
        _, driver = session_manager.get_session(meta['session_id'])

    print("Opening target URL...")
    try:
        if driver:
            driver.get("https://www.digemid.minsa.gob.pe/rsProductosFarmaceuticos/")
    except Exception:
        pass
    print("Target URL opened.")

    # Add the VNC URL for the user (noVNC listens on host port 7900)
    host_ip = request.host.split(':')[0]
    vnc_url = f"http://{host_ip}:7900/"
    meta['vnc_url'] = vnc_url
    print(f"VNC URL: {vnc_url}")

    print("Returning response.")
    return jsonify(meta)

@app.route('/session/<session_id>/status', methods=['GET'])
def session_status(session_id):
    meta, driver = session_manager.get_session(session_id)
    if not meta:
        return jsonify({"error": "session not found"}), 404
    
    try:
        _ = driver.current_url
        meta['webdriver_alive'] = True
    except Exception:
        meta['webdriver_alive'] = False

    return jsonify(meta)

@app.route('/session/<session_id>/validate', methods=['POST'])
def validate_session_endpoint(session_id):
    """
    Marks a session as validated after the user has solved the CAPTCHA.
    """
    ok = session_manager.validate_session(session_id)
    if not ok:
        return jsonify({"error": "session not found"}), 404
    return jsonify({"ok": True})


@app.route('/session/<session_id>/invalidate', methods=['POST'])
def invalidate_session_endpoint(session_id):
    ok = session_manager.invalidate_session(session_id)
    return jsonify({"ok": ok})

@app.route('/scrape', methods=['POST'])
def scrape_endpoint():
    data = request.get_json(force=True)
    nro = data.get('nro') or data.get('nroDeRegistroSanitario')
    if not nro:
        return jsonify({"error": "Campo 'nro' es requerido"}), 400
    session_id = data.get('session_id')
    meta = None
    driver = None

    # If no session_id provided, try to obtain a validated session from pool
    if not session_id:
        meta, driver = session_manager.get_validated_session()
        if not meta or not driver:
            return jsonify({"error": "No validated session available. Create or validate a session first."}), 404
        session_id = meta.get('session_id')

    # If a session_id was provided, load it
    if not meta:
        meta, driver = session_manager.get_session(session_id)
        if not meta or not driver:
            return jsonify({"error": "session not found or has expired"}), 404

    if not meta.get('validated'):
        return jsonify({"error": "session not validated, please solve the CAPTCHA first"}), 409

    # Check throttled status
    if session_manager.is_throttled(session_id):
        return jsonify({"error": "session is temporarily throttled due to rate-limiting"}), 429

    # Load saved cookies into the browser to restore validated state (if any)
    try:
        cookies = session_manager.load_cookies(session_id)
        if cookies and driver:
            try:
                base_url = "https://www.digemid.minsa.gob.pe/rsProductosFarmaceuticos/"
                # Navigate to base domain before setting cookies
                try:
                    driver.get(base_url)
                except Exception:
                    pass
                try:
                    driver.delete_all_cookies()
                except Exception:
                    pass
                for c in cookies:
                    try:
                        # Selenium expects cookie dicts with at least name and value
                        driver.add_cookie(c)
                    except Exception:
                        # Some cookies may contain fields not allowed by Selenium; ignore failures
                        try:
                            minimal = {'name': c.get('name'), 'value': c.get('value')}
                            driver.add_cookie(minimal)
                        except Exception:
                            continue
                try:
                    driver.get(base_url)
                except Exception:
                    pass
            except Exception:
                pass
    except Exception:
        pass

    # Try to acquire per-session lock
    acquired = session_manager.acquire_session_lock(session_id, lock_ttl=120)
    if not acquired:
        return jsonify({"error": "session busy, try again later"}), 429

    try:
        resultados = buscar_y_extraer_detalles(nro, driver=driver)

        # Heuristic: detect Cloudflare / rate-limit pages in the returned page source
        try:
            page_src = driver.page_source or ''
            lowered = page_src.lower()
            if '1015' in lowered or 'cloudflare' in lowered or 'rate limit' in lowered or 'too many requests' in lowered:
                # mark session as throttled for a backoff window
                session_manager.set_throttled(session_id, backoff_seconds=300)
                return jsonify({"error": "rate_limited_detected", "message": "Cloudflare/rate-limit detected; session throttled temporarily"}), 429
        except Exception:
            pass

        return jsonify({"nro": nro, "count": len(resultados), "resultados": resultados})
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        try:
            session_manager.release_session_lock(session_id)
        except Exception:
            pass

@app.route('/admin/sessions', methods=['GET'])
def admin_sessions():
    sessions = session_manager.list_sessions()
    rows = []
    for s in sessions:
        sid = s.get('session_id')
        created = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(s.get('created_at')))
        expires = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(s.get('expires_at')))
        validated = "Yes" if s.get('validated') else "No"
        validated_until = s.get('validated_until')
        throttled_until = s.get('throttled_until')
        validated_until_str = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(validated_until)) if validated_until else ''
        throttled_until_str = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(throttled_until)) if throttled_until else ''
        rows.append(
            f"<tr><td>{sid}</td><td>{s.get('webdriver_session_id')}</td><td>{created}</td><td>{expires}</td>"
            f"<td>{validated}</td><td>{validated_until_str}</td><td>{throttled_until_str}</td></tr>"
        )

    html = f"""
<html><head><title>Admin Sesiones</title></head>
<body>
<h2>Sesiones Activas</h2>
<table border='1' cellpadding='5'>
<tr><th>Session ID</th><th>WebDriver Session ID</th><th>Created At</th><th>Expires At</th><th>Validated</th><th>Validated Until</th><th>Throttled Until</th></tr>
{''.join(rows)}
</table>
</body></html>
"""
    return html, 200, {'Content-Type': 'text/html; charset=utf-8'}

@app.route('/admin/sessions/reset', methods=['POST'])
def reset_all_sessions():
    """Invalidate and remove all sessions and related keys from storage (Redis or in-memory).

    This endpoint will attempt to gracefully quit any active WebDriver instances
    and remove `session:*`, `cookies:*` and `lock:session:*` keys from Redis.
    It is protected by the existing `require_api_key` middleware (when `API_KEY` is set).
    """
    deleted = []
    errors = []
    try:
        # First, attempt to invalidate sessions via session_manager API
        sessions = session_manager.list_sessions()
        for meta in sessions:
            try:
                sid = meta.get('session_id')
                if sid:
                    session_manager.invalidate_session(sid)
                    deleted.append(sid)
            except Exception as e:
                errors.append({'session_id': meta.get('session_id'), 'error': str(e)})

        # Then, try to remove any lingering keys directly from Redis (non-destructive patterns)
        try:
            r = session_manager.get_redis_client()
            if r:
                for pattern in ('session:*', 'cookies:*', 'lock:session:*'):
                    try:
                        for k in r.scan_iter(match=pattern):
                            try:
                                r.delete(k)
                            except Exception:
                                pass
                    except Exception:
                        # continue with other patterns
                        pass
            else:
                # Fallback: clear in-memory store entries
                try:
                    # access the in-memory store in session_manager
                    keys = [k for k in list(getattr(session_manager, '_IN_MEMORY_STORE', {}).keys()) if k.startswith(('session:', 'cookies:', 'lock:'))]
                    for k in keys:
                        try:
                            session_manager._IN_MEMORY_STORE.pop(k, None)
                        except Exception:
                            pass
                except Exception:
                    pass
        except Exception as e:
            errors.append({'redis_cleanup': str(e)})

        return jsonify({'deleted_sessions': len(deleted), 'sessions': deleted, 'errors': errors}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)