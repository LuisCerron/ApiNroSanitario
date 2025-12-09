"""
Script to batch POST /scrape for numbers in `nrosPrueba.txt`.
Usage:
  - Set environment variable `SESSION_ID` or pass `--session`.
  - If API requires an API key, set `API_KEY` env var (or it'll omit the header).

PowerShell example:
  $env:API_KEY='querico123'; python .\scrape_batch.py --session s_XXXX

"""
import os
import sys
import argparse
import requests
import time

API_URL = os.environ.get('API_URL', 'http://127.0.0.1:5000')
API_KEY = os.environ.get('API_KEY')


def load_nros(path='nrosPrueba.txt'):
    if not os.path.exists(path):
        print(f"nros file not found: {path}")
        return []
    with open(path, 'r', encoding='utf-8') as f:
        lines = [l.strip() for l in f.readlines()]
    return [l for l in lines if l]


def call_scrape(session_id, nro):
    url = f"{API_URL}/scrape"
    headers = {}
    if API_KEY:
        # header expected by the app is X-API-Key
        headers['X-API-Key'] = API_KEY
    payload = {'nro': nro}
    if session_id:
        payload['session_id'] = session_id
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=60)
        try:
            data = r.json()
        except Exception:
            data = {'status_code': r.status_code, 'text': r.text}
        return data
    except Exception as e:
        return {'error': str(e)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--session', '-s', help='Session ID (or set SESSION_ID env var)')
    p.add_argument('--file', '-f', default='nrosPrueba.txt', help='File with numbers (one per line)')
    p.add_argument('--limit', '-n', type=int, default=None, help='Limit number of items to test (default: all)')
    p.add_argument('--delay', '-d', type=float, default=1.0, help='Delay in seconds between requests (default: 1.0)')
    args = p.parse_args()

    session_id = args.session or os.environ.get('SESSION_ID')

    nros = load_nros(args.file)
    if not nros:
        print('No numbers to test.')
        sys.exit(1)
    if args.limit:
        nros = nros[:args.limit]

    print(f'Testing {len(nros)} numbers using session {session_id or "(pool reuse)"}')
    results = []
    for nro in nros:
        print(f'-> Testing {nro} ...', end=' ')
        res = call_scrape(session_id, nro)
        print('done')
        print(res)
        results.append({'nro': nro, 'result': res})
        # Respect delay between requests to avoid sensitivity
        try:
            time.sleep(args.delay)
        except Exception:
            pass

    # Optionally write a results file
    out_path = 'scrape_batch_results.json'
    try:
        import json
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print(f'Wrote results to {out_path}')
    except Exception as e:
        print('Could not write results file:', e)


if __name__ == '__main__':
    main()
