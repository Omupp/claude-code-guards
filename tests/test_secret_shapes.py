#!/usr/bin/env python3
"""Tests for tools/secret-shapes. Run: python3 tests/test_secret_shapes.py

The fake values below are assembled at run time so that this file itself contains nothing secret-shaped."""
import atexit, os, shutil, subprocess, sys, tempfile, time

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools', 'secret-shapes')
TMP = tempfile.mkdtemp(prefix='shapes-test-')
atexit.register(shutil.rmtree, TMP, True)
FAKE = 'x9Kq' * 8 + '0aB3'                      # 36 characters, letters and digits
fails = 0


def run(*paths):
    r = subprocess.run([sys.executable, TOOL, *paths], capture_output=True, text=True)
    return r.returncode, r.stdout


def scan(text, name='f.txt'):
    p = os.path.join(TMP, name)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)
    return run(p)


def expect(label, ok):
    global fails
    if not ok:
        fails += 1
        print('NG ', label)


HITS = {
    'JSON': '{"api_key": "%s"}' % FAKE,
    'one-line JSON with other keys': '{"name": "x", "nested": {"client_secret": "%s"}, "n": [1, 2]}' % FAKE,
    'quoted assignment': "PASSWORD = '%s'" % FAKE,
    'unquoted assignment': 'export GITHUB_TOKEN=%s' % FAKE,
    'unquoted YAML': 'access_key: %s' % FAKE,
    'quoted YAML': 'db_password: "%s"' % FAKE,
    'bcrypt hash': 'passwordBcrypt: "$2a$10$' + 'N9qo8uLOickgx2ZMRZoMye' + 'IjZAgcfl7p92ldGxad68LJZdL17lhWy' + '"',
    'PEM private key': '-----BEGIN OPENSSH ' + 'PRIVATE KEY-----',
    'PGP private key block': '-----BEGIN PGP ' + 'PRIVATE KEY BLOCK-----',
    'systemd SetCredential': 'SetCredential=' + 'api_token:%s' % FAKE,
    'upper-case hex': 'SECRET_KEY=%s' % ('A1B2C3D4' * 5),
}
for label, text in HITS.items():
    code, out = scan('first line\n' + text + '\n')
    expect(f'hit: {label}', code == 1 and ':2:' in out)
    expect(f'value is not printed: {label}', FAKE not in out and 'N9qo8uLO' not in out and 'A1B2C3D4' not in out)

CLEAN = {
    'environment reference': 'api_key = os.environ["API_KEY"]',
    'shell variable': 'TOKEN="${GITHUB_TOKEN_FROM_ENV_FILE}"',
    'constant reference': 'client_secret=SPOTIPY_CLIENT_SECRET,',
    'placeholder': 'api_key: <your-api-key-goes-here-1234>',
    'code as the value': 'TOKEN = open(token_file_path_1234567890).read()',
    'file path': 'password_file: /run/secrets/db_password_file_0001',
    'short value': 'password: hunter2',
    'URL': 'token_url: https://example.com/oauth2/token/v1234567890',
    'systemd LoadCredential': 'LoadCredential=' + 'api_token:/etc/credstore/api_token_0123456789',
    'prose': 'The token is rotated every 30 days and never written to disk here.',
    'sentence without spaces': 'ENABLE_API_KEYS: ' + '第三者に渡さない' * 4,
    'no key name': 'checksum: %s' % FAKE,
}
for label, text in CLEAN.items():
    code, out = scan(text + '\n')
    expect(f'clean: {label} -> {out.strip()}', code == 0 and out == '')

# exit status and output contract
code, out = run(os.path.join(TMP, 'does-not-exist'))
expect('an unreadable file is a hit with a message', code == 1 and 'unreadable' in out)
code, out = run()
expect('no arguments: clean', code == 0 and out == '')
a = os.path.join(TMP, 'a.json')
b = os.path.join(TMP, 'b.yml')
open(a, 'w').write('{"token": "%s"}\n' % FAKE)
open(b, 'w').write('name: demo\n')
code, out = run(b, a)
expect('several files: only the bad one is reported', code == 1 and a in out and b not in out)

# long single lines (minified JS, base64): lines without a key-like word never reach the regexes,
# and a line with one still finishes because the key name is bounded to 64 characters on each side
p = os.path.join(TMP, 'blob.txt')
open(p, 'w').write('x' * 2000000 + '\n')
t = time.time()
code, out = run(p)
expect(f'a 2,000,000-character line without a key word is skipped quickly ({time.time() - t:.1f}s)',
       code == 0 and time.time() - t < 5)
p = os.path.join(TMP, 'min.js')
open(p, 'w').write('var token=' + 'abcDEF0123' * 5000 + '\n')
t = time.time()
code, out = run(p)
expect(f'a 50,000-character line with a key word finishes ({time.time() - t:.1f}s)', time.time() - t < 30)
expect('and its value is reported by length only', code == 1 and 'token has a value of length 50000' in out)

print('all passed' if not fails else f'{fails} failed')
sys.exit(1 if fails else 0)
