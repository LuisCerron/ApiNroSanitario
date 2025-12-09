import os
import json
import uuid
import time
from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

import redis
import threading

REDIS_URL = os.environ.get('REDIS_URL', 'redis://localhost:6379/0')
SELENIUM_URL = os.environ.get('SELENIUM_URL', 'http://localhost:4444/wd/hub')
VALIDATED_TTL = int(os.environ.get('VALIDATED_TTL', '1800'))

# In-memory dictionary to hold webdriver instances
_ACTIVE_DRIVERS = {}

# Fallback storage (in-memory) used when Redis is not available.
_IN_MEMORY_STORE = {}
_USE_REDIS = True
_REDIS_CLIENT = None
_LOCKS = {}

# We'll use a thread-based timeout instead of OS signals (signals don't work
# reliably inside threaded WSGI servers or non-main threads).

def _init_redis_client():
    global _USE_REDIS, _REDIS_CLIENT
    try:
        client = redis.Redis.from_url(REDIS_URL)
        client.ping()
        _REDIS_CLIENT = client
        _USE_REDIS = True
    except Exception:
        _REDIS_CLIENT = None
        _USE_REDIS = False


def get_redis_client():
    global _REDIS_CLIENT, _USE_REDIS
    if _REDIS_CLIENT is None and _USE_REDIS:
        try:
            _init_redis_client()
        except Exception:
            _USE_REDIS = False
    return _REDIS_CLIENT


def get_validated_session():
    """Return a tuple (meta, driver) for an existing validated, non-throttled session if available."""
    r = get_redis_client()
    try:
        # Check Redis first for sessions
        if r is not None:
            for k in r.scan_iter(match='session:*'):
                try:
                    v = r.get(k)
                    if not v:
                        continue
                    if isinstance(v, bytes):
                        v = v.decode('utf-8')
                    meta = json.loads(v)
                    if not meta.get('validated'):
                        continue
                    # check throttled flag
                    throttled_until = meta.get('throttled_until')
                    if throttled_until and int(time.time()) < int(throttled_until):
                        continue
                    sid = meta.get('session_id')
                    driver = _ACTIVE_DRIVERS.get(sid)
                    if driver:
                        return meta, driver
                except Exception:
                    continue
        else:
            # In-memory store fallback
            for key, v in _IN_MEMORY_STORE.items():
                if not key.startswith('session:'):
                    continue
                try:
                    meta = json.loads(v)
                    if not meta.get('validated'):
                        continue
                    throttled_until = meta.get('throttled_until')
                    if throttled_until and int(time.time()) < int(throttled_until):
                        continue
                    sid = meta.get('session_id')
                    driver = _ACTIVE_DRIVERS.get(sid)
                    if driver:
                        return meta, driver
                except Exception:
                    continue
    except Exception:
        pass
    return None, None


def acquire_session_lock(session_id, lock_ttl=60):
    """Try to acquire a per-session lock. Returns True if acquired."""
    r = get_redis_client()
    key = f'lock:session:{session_id}'
    now = int(time.time())
    try:
        if r is not None:
            # SET key value NX EX ttl
            ok = r.set(name=key, value=str(now), nx=True, ex=int(lock_ttl))
            return bool(ok)
        else:
            # simple in-memory lock with expiry
            exp = now + int(lock_ttl)
            existing = _LOCKS.get(session_id)
            if existing and existing > now:
                return False
            _LOCKS[session_id] = exp
            return True
    except Exception:
        return False


def release_session_lock(session_id):
    r = get_redis_client()
    key = f'lock:session:{session_id}'
    try:
        if r is not None:
            r.delete(key)
        else:
            _LOCKS.pop(session_id, None)
    except Exception:
        try:
            _LOCKS.pop(session_id, None)
        except Exception:
            pass


def set_throttled(session_id, backoff_seconds=300):
    """Mark session as throttled until now + backoff_seconds."""
    meta, driver = get_session(session_id)
    if not meta:
        return False
    meta['throttled_until'] = int(time.time()) + int(backoff_seconds)
    ttl = meta.get('expires_at', int(time.time()) + 3600) - int(time.time())
    if ttl <= 0:
        ttl = 3600
    set_session(session_id, meta, expiry_seconds=ttl)
    return True


def is_throttled(session_id):
    meta, _ = get_session(session_id)
    if not meta:
        return False
    throttled_until = meta.get('throttled_until')
    if throttled_until and int(time.time()) < int(throttled_until):
        return True
    return False


def create_session(ttl_seconds=3600, headless=False):
    """
    Creates a new Selenium WebDriver session and stores its metadata.
    """
    sid = 's_' + uuid.uuid4().hex[:8]
    print(f"Creating session {sid}...")
    
    options = ChromeOptions()
    if headless:
        options.add_argument("--headless")
    # Add common flags to reduce detectable automation fingerprints
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--disable-infobars")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option('useAutomationExtension', False)
    # Optional: allow overriding user-agent via env var
    user_agent = os.environ.get('USER_AGENT')
    if user_agent:
        options.add_argument(f"user-agent={user_agent}")

    # Create the webdriver in a separate thread and enforce a timeout
    def _create_remote_driver(opts):
        return webdriver.Remote(command_executor=SELENIUM_URL, options=opts)

    # Make timeouts/retries configurable via env vars
    CONNECT_TIMEOUT = int(os.environ.get('SELENIUM_CONNECT_TIMEOUT', '60'))
    CONNECT_RETRIES = int(os.environ.get('SELENIUM_CONNECT_RETRIES', '2'))

    driver = None
    last_err = None
    for attempt in range(1, CONNECT_RETRIES + 2):
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_create_remote_driver, options)
        try:
            print(f"[{sid}] Attempt {attempt}: Connecting to Selenium at {SELENIUM_URL} (timeout={CONNECT_TIMEOUT}s)...")
            driver = future.result(timeout=CONNECT_TIMEOUT)
            print(f"[{sid}] WebDriver session created: {getattr(driver, 'session_id', None)}")
            _ACTIVE_DRIVERS[sid] = driver
            # Run small script on every new document to hide webdriver flag
            try:
                driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
                    "source": (
                        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
                        "window.navigator.chrome = window.navigator.chrome || { runtime: {} };"
                        "Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});"
                        "Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});"
                    )
                })
            except Exception:
                pass
            # successful creation -> break out
            last_err = None
            break
        except FuturesTimeoutError:
            last_err = 'Timeout'
            try:
                future.cancel()
            except Exception:
                pass
            print(f"[{sid}] Attempt {attempt} failed: create WebDriver session timed out.")
        except Exception as e:
            last_err = str(e)
            try:
                future.cancel()
            except Exception:
                pass
            print(f"[{sid}] Attempt {attempt} failed: {e}")
        finally:
            try:
                executor.shutdown(wait=False)
            except Exception:
                pass

    if not driver:
        # If creation failed after retries, attempt to provide more diagnostic info
        print(f"[{sid}] Failed to create WebDriver session after {CONNECT_RETRIES + 1} attempts. Last error: {last_err}")
        return {"error": f"Failed to create WebDriver session: {last_err or 'unknown'}"}

    meta = {
        'session_id': sid,
        'webdriver_session_id': driver.session_id,
        'created_at': int(time.time()),
        'expires_at': int(time.time()) + ttl_seconds,
        'headless': headless,
        'validated': False,
    }

    print(f"[{sid}] Storing session metadata.")
    set_session(sid, meta, expiry_seconds=ttl_seconds)
    print(f"[{sid}] Session created successfully.")
    return meta


def get_session(session_id):
    """
    Retrieves session metadata and the active WebDriver instance.
    """
    r = get_redis_client()
    meta = None
    try:
        if r:
            v = r.get(f'session:{session_id}')
            if v:
                meta = json.loads(v.decode('utf-8'))
        else:
            v = _IN_MEMORY_STORE.get(f'session:{session_id}')
            if v:
                meta = json.loads(v)
    except Exception:
        return None, None

    if not meta:
        return None, None

    driver = _ACTIVE_DRIVERS.get(session_id)
    if not driver:
        try:
            if r:
                r.delete(f'session:{session_id}')
            else:
                _IN_MEMORY_STORE.pop(f'session:{session_id}', None)
        except:
            pass
        return None, None
        
    return meta, driver

def set_session(session_id, meta, expiry_seconds=None):
    """Store/update session metadata."""
    r = get_redis_client()
    key = f'session:{session_id}'
    try:
        if r:
            if expiry_seconds:
                r.set(key, json.dumps(meta), ex=int(expiry_seconds))
            else:
                r.set(key, json.dumps(meta))
        else:
            _IN_MEMORY_STORE[key] = json.dumps(meta)
    except Exception as e:
        print(f"Failed to set session {session_id}: {e}")
        # In case of failure, keep it in memory
        _IN_MEMORY_STORE[key] = json.dumps(meta)
    return True

def validate_session(session_id):
    """Marks a session as validated and optionally persists cookies.

    Adds `validated_at` and `validated_until` metadata (based on VALIDATED_TTL)
    and saves cookies from the active WebDriver if available.
    """
    meta, driver = get_session(session_id)
    if not meta:
        return False

    now = int(time.time())
    meta['validated'] = True
    meta['validated_at'] = now
    meta['validated_until'] = now + int(VALIDATED_TTL)

    # Save cookies from driver if present
    try:
        if driver:
            try:
                cookies = driver.get_cookies()
                save_cookies(session_id, cookies)
            except Exception:
                pass
    except Exception:
        pass

    # Re-save the session with the updated flag and metadata
    ttl = meta.get('expires_at', now) - now
    if ttl <= 0:
        ttl = 3600
    set_session(session_id, meta, expiry_seconds=ttl)
    return True


def invalidate_session(session_id):
    """
    Quits the WebDriver session and removes all related data.
    """
    meta, driver = get_session(session_id)

    if driver:
        try:
            driver.quit()
        except Exception:
            pass # Ignore errors on quit
        if session_id in _ACTIVE_DRIVERS:
            del _ACTIVE_DRIVERS[session_id]

    r = get_redis_client()
    try:
        if r:
            r.delete(f'session:{session_id}')
            r.delete(f'cookies:{session_id}')
        else:
            _IN_MEMORY_STORE.pop(f'session:{session_id}', None)
            _IN_MEMORY_STORE.pop(f'cookies:{session_id}', None)
    except Exception:
        pass # Ignore storage errors

    return True

def list_sessions():
    """Return a list of all stored session metadata (from Redis or in-memory)."""
    r = get_redis_client()
    sessions = []
    try:
        if r is not None:
            for k in r.scan_iter(match='session:*'):
                try:
                    v = r.get(k)
                    if isinstance(v, bytes):
                        v = v.decode('utf-8')
                    sessions.append(json.loads(v))
                except Exception:
                    continue
        else:
            for k, v in _IN_MEMORY_STORE.items():
                if k.startswith('session:'):
                    try:
                        sessions.append(json.loads(v))
                    except Exception:
                        continue
    except Exception:
        for k, v in _IN_MEMORY_STORE.items():
            if k.startswith('session:'):
                try:
                    sessions.append(json.loads(v))
                except Exception:
                    continue
    return sessions

def save_cookies(session_id, cookies, expiry_seconds=24 * 3600):
    r = get_redis_client()
    try:
        if r is not None:
            r.set(f'cookies:{session_id}', json.dumps(cookies), ex=int(expiry_seconds))
        else:
            _IN_MEMORY_STORE[f'cookies:{session_id}'] = json.dumps(cookies)
    except Exception:
        _IN_MEMORY_STORE[f'cookies:{session_id}'] = json.dumps(cookies)


def load_cookies(session_id):
    r = get_redis_client()
    try:
        if r is not None:
            v = r.get(f'cookies:{session_id}')
            if not v:
                return []
            if isinstance(v, bytes):
                v = v.decode('utf-8')
            return json.loads(v)
        else:
            v = _IN_MEMORY_STORE.get(f'cookies:{session_id}')
            if not v:
                return []
            return json.loads(v)
    except Exception:
        v = _IN_MEMORY_STORE.get(f'cookies:{session_id}')
        if not v:
            return []
        return json.loads(v)


# Background reaper: periodically invalidate sessions that have passed their
# `expires_at` timestamp OR whose WebDriver is no longer responsive.
# This ensures orphaned sessions (e.g., browser crashed, noVNC closed) are cleaned up.
REAPER_INTERVAL = int(os.environ.get('SESSION_REAPER_INTERVAL', '60'))


def _check_driver_alive(driver):
    """Check if WebDriver session is still alive by querying current_url."""
    if not driver:
        return False
    try:
        # A simple command to verify the session is responsive
        _ = driver.current_url
        return True
    except Exception:
        return False


def _reap_session(sid, reason):
    """Helper to invalidate and clean up a session."""
    print(f"[reaper] {reason} - session {sid}, invalidating.")
    try:
        invalidate_session(sid)
    except Exception as e:
        print(f"[reaper] Error invalidating {sid}: {e}")
    # Ensure any in-memory driver is also quit
    drv = _ACTIVE_DRIVERS.pop(sid, None)
    if drv:
        try:
            drv.quit()
        except Exception:
            pass


def _session_reaper_loop():
    while True:
        try:
            r = get_redis_client()
            now = int(time.time())
            
            # Collect all session metadata
            sessions_to_check = []
            if r is not None:
                try:
                    for k in r.scan_iter(match='session:*'):
                        try:
                            v = r.get(k)
                            if not v:
                                continue
                            if isinstance(v, bytes):
                                v = v.decode('utf-8')
                            sessions_to_check.append(json.loads(v))
                        except Exception as ke:
                            print(f"[reaper] error reading key {k}: {ke}")
                except Exception as e:
                    print(f"[reaper] scan error: {e}")
            else:
                # Fallback: check in-memory store
                try:
                    for key, v in list(_IN_MEMORY_STORE.items()):
                        if not key.startswith('session:'):
                            continue
                        try:
                            sessions_to_check.append(json.loads(v))
                        except Exception as ie:
                            print(f"[reaper] error parsing in-memory {key}: {ie}")
                except Exception as e:
                    print(f"[reaper] in-memory scan error: {e}")
            
            # Process each session
            for meta in sessions_to_check:
                try:
                    sid = meta.get('session_id')
                    if not sid:
                        continue
                    
                    expires = meta.get('expires_at', 0)
                    driver = _ACTIVE_DRIVERS.get(sid)
                    
                    # Check 1: Session expired by time
                    if expires and now >= int(expires):
                        _reap_session(sid, "Expired (TTL)")
                        continue
                    
                    # Check 2: No driver in memory (metadata orphan)
                    if not driver:
                        _reap_session(sid, "No driver in memory (orphan metadata)")
                        continue
                    
                    # Check 3: Driver exists but is not responsive (browser crashed/closed)
                    if not _check_driver_alive(driver):
                        _reap_session(sid, "WebDriver not responsive (browser closed/crashed)")
                        continue
                    
                except Exception as se:
                    print(f"[reaper] error processing session: {se}")
            
            # Also clean up any drivers in _ACTIVE_DRIVERS that don't have metadata
            try:
                known_sids = {m.get('session_id') for m in sessions_to_check if m.get('session_id')}
                orphan_driver_sids = [sid for sid in list(_ACTIVE_DRIVERS.keys()) if sid not in known_sids]
                for sid in orphan_driver_sids:
                    print(f"[reaper] Orphan driver (no metadata) - session {sid}, quitting.")
                    drv = _ACTIVE_DRIVERS.pop(sid, None)
                    if drv:
                        try:
                            drv.quit()
                        except Exception:
                            pass
            except Exception as oe:
                print(f"[reaper] error cleaning orphan drivers: {oe}")
                
        except Exception as e:
            print(f"[reaper] unexpected error: {e}")
        try:
            time.sleep(REAPER_INTERVAL)
        except Exception:
            # Ignore sleep interruptions and loop again
            pass


# Start the reaper thread as a daemon so it doesn't block shutdown
try:
    t = threading.Thread(target=_session_reaper_loop, daemon=True)
    t.start()
except Exception:
    pass
