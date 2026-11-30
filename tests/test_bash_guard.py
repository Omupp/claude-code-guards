#!/usr/bin/env python3
"""Tests for hooks/claude-bash-guard. Run: python3 tests/test_bash_guard.py"""
import atexit, importlib.machinery, importlib.util, json, os, shutil, subprocess, sys, tempfile

sys.dont_write_bytecode = True                   # do not leave hooks/__pycache__ behind

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'claude-bash-guard')
TMP = tempfile.mkdtemp(prefix='guard-test-')
atexit.register(shutil.rmtree, TMP, True)


def load(config=None, disable=''):
    """Load a fresh copy of the hook with the given protected-paths text and CLAUDE_GUARD_DISABLE value"""
    path = os.path.join(TMP, 'protected-paths')
    if config is None:
        path = os.path.join(TMP, 'missing')
    else:
        open(path, 'w').write(config)
    os.environ['CLAUDE_GUARD_CONFIG'] = path
    os.environ['CLAUDE_GUARD_DISABLE'] = disable
    loader = importlib.machinery.SourceFileLoader('guard', HOOK)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader('guard', loader))
    loader.exec_module(mod)
    return mod


g = load('# test\n/srv/app/SECRETS.md\n/etc/deploy-allow\n!deploy-allow.README\n')

C = '/srv/app/SECRETS.md'
A = '/etc/deploy-allow'
fails = 0


def bash(cmd, cwd='/tmp'):
    return g.decide({'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': cwd})


def expect(label, got, deny):
    global fails
    if bool(got) != deny:
        fails += 1
        print(f'NG  {"should be denied" if deny else "should pass"}: {label}\n      -> {got}')


# -- A. secrets --
for cmd in [
    f'cat {C}', f'sudo cat {A}', f'grep -n navidrome {C}', f"sudo sed -n '19,24p' {C} | sed -E 's/x/y/'",
    f'head -3 {C}', f'sudo tail {A}', f"awk -F'|' '/Navidrome/{{print $5}}' {C}", f'less {C}',
    f'F={C}; cat $F', f'F={C}\nsed -n 1,3p "$F"', f'sudo bash -c "cat {A}"', f'echo "$(cat {C})"',
    f'cat {C}.bak-20261024-033825', f'python3 -c "print(open(\'{C}\').read())"', f'cat < {C}',
    f'cd /srv/app && grep -i pass SECRETS.md', f'diff {C} {C}.bak-20261024-033825',
    f'while read l; do echo $l; done < {C}', f"python3 - <<'EOF'\nprint(open('{C}').read())\nEOF", f"sudo bash <<'EOF'\ncat {A}\nEOF", f'echo x > {C}', f'tee -a {C}',
    'grep -rn navidrome /srv/app', 'sudo grep -r token /etc', 'rg password /srv/app',
    f'X=$(cat {C}); echo $X' if False else f'printf "%s" "$(sudo awk 1 {A})"',
]:
    expect(cmd, bash(cmd), True)
for cmd in [
    f'wc -l {C}', f'grep -c navidrome {C}', f'sudo grep -c . {A}', f'grep -qi navidrome {C} && echo found',
    f'stat -c %y {C}', f'ls -la {C}*', f'cp {C} {C}.bak-test', f'cat {A}.README', f'sudo cat /etc/deploy-allow.README',
    f"printf '| a | b |\\n' >> {C}", f"printf 'x\\n' | sudo tee -a {A} >/dev/null", f"sed -i 's/old/new/' {C}",
    f'xdotool type "$(awk -F\'|\' \'/^\\| Navidrome /{{gsub(/[ `]/,"",$5);print $5}}\' {C})"',
    f'PW=$(awk -F"|" \'/Navidrome/{{print $5}}\' {C}); curl -s -u "admin:$PW" http://localhost:4533/ >/dev/null',
    'grep -rn navidrome /srv/docs', 'grep -rln navidrome /srv/app', 'grep -rc x /srv/app',
    'rg -l password /srv/app', "grep -rn --include='*.yml' image /srv/app", 'grep -n foo /srv/app/x/compose.yml',
    'echo "SECRETS.md is off limits" >> notes.txt', 'git commit -m "SECRETS.md must not be printed"', 'notify-send x "deploy-allow updated"',
    "cat >> notes.md <<'EOF'\n- /srv/app/SECRETS.md is never printed\nEOF", 'credentials-to-bitwarden --dry-run', f'test -f {C} && echo ok',
    f'[ -s {A} ] || echo empty', f'F={C}; wc -l "$F"',
]:
    expect(cmd, bash(cmd), False)

expect('Read CRED', g.decide({'tool_name': 'Read', 'tool_input': {'file_path': C}}), True)
expect('Read bak', g.decide({'tool_name': 'Read', 'tool_input': {'file_path': C + '.bak-1'}}), True)
expect('Read README', g.decide({'tool_name': 'Read', 'tool_input': {'file_path': A + '.README'}}), False)
expect('Read other', g.decide({'tool_name': 'Read', 'tool_input': {'file_path': '/srv/docs/README.md'}}), False)
G = lambda **k: g.decide({'tool_name': 'Grep', 'tool_input': k, 'cwd': '/tmp'})
expect('Grep content file', G(pattern='x', path=C, output_mode='content'), True)
expect('Grep content dir', G(pattern='x', path='/srv/app', output_mode='content'), True)
expect('Grep content dir glob yml', G(pattern='x', path='/srv/app', output_mode='content', glob='*.yml'), False)
expect('Grep content dir glob md', G(pattern='x', path='/srv/app', output_mode='content', glob='*.md'), True)
expect('Grep files dir', G(pattern='x', path='/srv/app'), False)
expect('Grep count file', G(pattern='x', path=C, output_mode='count'), False)
expect('Grep content elsewhere', G(pattern='x', path='/srv/docs', output_mode='content'), False)

# -- B. git add --
with tempfile.TemporaryDirectory() as t:
    r = os.path.join(t, 'repo')
    os.mkdir(r)
    run = lambda *a: subprocess.run(['git', '-C', r, '-c', 'user.name=t', '-c', 'user.email=t@t'] + list(a),
                                    capture_output=True, check=True)
    run('init', '-q')
    open(os.path.join(r, 'a.txt'), 'w').write('1')
    run('add', 'a.txt')
    run('commit', '-qm', 'x')
    open(os.path.join(r, 'a.txt'), 'w').write('2')
    for cmd in ['git add -A', 'git add --all && git commit -m x', 'git add .', f'git -C {r} add -A',
                f'cd {r} && git add -A', 'git -c user.name=claude add -A; git commit -m wip']:
        expect('(nothing untracked) ' + cmd, bash(cmd, r), False)
    os.mkdir(os.path.join(r, 'sub'))
    os.mkdir(os.path.join(r, 'src'))
    for nm in ['src/New.swift', 'README.md', '.gitignore', 'src/TokenStore.swift', 'package.json']:
        open(os.path.join(r, nm), 'w').write('x')
    for cmd in ['git add -A', 'git add .', f'git -C {r} add --all']:
        expect('(ordinary new files only) ' + cmd, bash(cmd, r), False)
    open(os.path.join(r, '.timetable.json'), 'w').write('{}')
    for cmd in ['git add -A', 'git add --all && git commit -m x', 'git add .', f'git -C {r} add -A',
                'git -c user.name=claude -c user.email=c@t add -A && git commit -m wip', 'sudo git add -A',
                "bash -c 'git add -A'", 'git add -A -- .', 'git add $X -A' if False else 'git add :/']:
        expect('(suspicious untracked file) ' + cmd, bash(cmd, r), True)
    expect('after cd', bash(f'cd {r} && git add -A', '/'), True)
    expect('git add . in a clean subdirectory', bash('cd sub && git add .', r), False)
    expect('directory in a variable: pass', bash('git -C "$R" add -A', r), False)
    expect('not a repository: pass', bash('git init -q && git add -A', t), False)
    os.remove(os.path.join(r, '.timetable.json'))
    for nm in ['.env', 'data.sqlite', 'debug.log', 'cookies.txt', 'src/.cache.json', 'x.env.local', 'big.bin']:
        open(os.path.join(r, nm), 'w').write('x' * (3 * 1024 * 1024 if nm == 'big.bin' else 1))
        expect('suspicious: ' + nm, bash('git add -A', r), True)
        os.remove(os.path.join(r, nm))
    expect('after removing the suspicious files', bash('git add -A', r), False)
    for cmd in ['git add a.txt', 'git add -u', 'git add sub/ a.txt', 'git commit -am x', 'git status --short',
                'git add -p' if False else 'git add .timetable.json', 'echo "never git add -A"', 'git log --all']:
        expect(cmd, bash(cmd, r), False)

# -- C. wait loops / pkill -f --
for cmd in [
    'until sudo test -f /x; do sleep 2; done', 'while ! curl -sf http://localhost:1/; do sleep 1; done',
    'while kill -0 123; do sleep 5; done; echo done', 'while true; do date; sleep 60; done',
    "bash -c 'until [ -f /x ]; do sleep 1; done'", 'nohup sh -c "while :; do sleep 9; done" &',
    'foo && until ping -c1 x; do\n  sleep 3\ndone',
]:
    expect(cmd, bash(cmd), True)
for cmd in [
    "timeout 300 bash -c 'until sudo test -f /x; do sleep 2; done'", 'for i in $(seq 30); do curl -sf x && break; sleep 1; done',
    'i=0; until [ -f /x ] || [ $i -ge 30 ]; do sleep 1; i=$((i+1)); done', 'while read -r l; do echo "$l"; sleep 1; done < f',
    'while IFS= read -r l; do sleep 1; done < f', 'cat f | while read l; do echo $l; done', 'sleep 5; echo until',
    'n=0; while [ $n -lt 10 ]; do sleep 1; n=$((n+1)); done', 'grep -n "while True" app.py; sleep 1',
    'while (( SECONDS < 60 )); do sleep 1; done',
]:
    expect(cmd, bash(cmd), False)

for cmd in [
    'pkill -f app.py', 'pkill -f "python3 app.py"; echo ok', 'sudo pkill -9 -f learn_base.py',
    'for p in $(pgrep -f app.py); do kill $p; done', 'timeout 60 bash -c "until ! pgrep -f learn_base.py; do sleep 2; done"',
    'pgrep -f app.py && echo running', 'pgrep -f usb-watch.sh >/dev/null && echo watching || echo stopped', 'if pgrep -f app.py; then echo y; fi', 'pkill --full server.js', 'kill $(pgrep -f app.py)', 'pkill -u alice -f app.py',
]:
    expect(cmd, bash(cmd), True)
for cmd in [
    "pkill -f '[a]pp.py'", 'pgrep -af app.py', 'pgrep -af app.py | head', "pgrep -af 'ffmpeg|win rec' | grep -v pgrep | head -3; echo ok", 'pkill -x python3', 'pkill chromium',
    'pgrep -x sshd && echo ok', 'pkill -f "$PAT"', "sudo pkill -f '[l]earn_base\\.py'", 'pkill -TERM -u alice chromium',
    "kill $(pgrep -f '[a]pp.py')", 'echo never pkill -f' if False else 'pgrep -c python3',
]:
    expect(cmd, bash(cmd), False)

# -- D. one sudo per item inside a loop --
for cmd in [
    'for d in $(ls /data/restore-tmp/home); do sudo test -d "/data/archive/$d" || sudo mv "/data/restore-tmp/home/$d" /data/archive/; done',
    'for f in /etc/systemd/system/*.timer; do sudo cmp "$f" "/x/$f"; done',
    'for f in `cat list`; do\n  sudo test -e "$f" && echo $f\ndone',
    'for i in {1..500}; do sudo test -e /x/$i; done',
    'for f in $FILES; do sudo rm "$f"; done',
    'find /data/x -type f | while read f; do sudo cmp "$f" "/y/$f"; done',
    'ls | while IFS= read -r f; do sudo mv "$f" /z/; done',
    'find /data/x -type f -exec sudo cmp {} /y/{} \\;',
    'ls | xargs -I{} sudo test -e /z/{}',
    'cat list | xargs -n1 sudo rm',
]:
    expect(cmd, bash(cmd), True)
for cmd in [
    "sudo bash -c 'for d in $(ls /data/restore-tmp/home); do test -d \"/a/$d\" || mv \"/r/$d\" /a/; done'",
    'for t in a b c; do sudo systemctl restart $t; done',
    'for f in $(ls); do cmp "$f" "/y/$f"; done; sudo systemctl daemon-reload',
    'sudo find /data/x -type f -exec cmp {} /y/{} \\;',
    'sudo find /data/x -name "*.bak" -exec rm {} +',
    'find /x -print0 | xargs -0 sudo rm',
    'while read l; do echo $l; done < f; sudo systemctl status x',
    "sudo bash <<'EOF'\nfor f in /x/*; do test -e $f; done\nEOF",
    'for f in *.png; do sudo upload-tool put "$f" inbox | tail -1; done',
    "timeout 60 ssh buildhost 'for d in $(diskutil list | awk 1); do sudo diskutil info $d; sudo test -e $d; done'",
]:
    expect(cmd, bash(cmd), False)

# -- ordinary commands pass --
for cmd in ['ls -la', 'cd /tmp && make -j4 2>&1 | tail -5', "sudo bash -c 'systemctl status x; journalctl -u x -n 5'",
            'docker compose -f /srv/app/x/compose.yml config -q', 'git -c user.name=claude commit -m "x (y); z"',
            "python3 - <<'EOF'\nwhile True:\n    break\nEOF", 'echo "$(date) $(hostname)" | tee /tmp/x',
            'cat <<EOF > f\nuntil then\nEOF', "sudo bash -s <<'EOF'\nsystemctl restart x\nwc -l /etc/deploy-allow\nEOF",
            "cat > t.py <<'EOF'\nimport os\nwhile True:\n    os.system('sleep 1; pkill -f app.py')\nEOF", 'x=$(( 1 + 2 )); echo $x', "awk -F'|' '{print $2; next}' f | sort | uniq -c"]:
    expect(cmd, bash(cmd), False)
expect('broken input', g.decide({'tool_name': 'Bash', 'tool_input': None}), False)

# -- configuration --
expect('.README exception (Bash)', bash('cat /etc/deploy-allow.README'), False)
expect('name inside a longer word', bash('cat /srv/app/mySECRETS.md'), False)
expect('backup of a protected file', bash('cd /srv/app && head SECRETS.md.old'), True)
expect('same name in another directory', bash('cat /other/SECRETS.md'), True)
expect('name as the pattern of a recursive grep over its directory', bash('grep -rn SECRETS.md /srv/app'), True)
expect('name as the pattern elsewhere', bash('grep -n SECRETS.md /srv/docs/index.md'), False)

g = load(None)                                   # no protected-paths file: rule A is off, the rest still works
expect('no config: cat', bash('cat /srv/app/SECRETS.md'), False)
expect('no config: Read', g.decide({'tool_name': 'Read', 'tool_input': {'file_path': '/srv/app/SECRETS.md'}}), False)
expect('no config: recursive grep', bash('grep -rn token /srv/app'), False)
expect('no config: loop still denied', bash('until [ -f /x ]; do sleep 1; done'), True)

g = load('.env\n!.env.example\n!.env.sample\n')   # a bare name protects that file name in any directory
for cmd in ['cat .env', 'cat /srv/app/.env', 'head -3 ../.env.local', 'grep KEY .env', 'sed -n 1p .env']:
    expect('.env: ' + cmd, bash(cmd), True)
for cmd in ['cat .env.example', 'grep -c KEY .env', 'test -f .env && echo ok', 'cp .env.example .env', 'wc -l .env',
            'python3 -c "import os; print(len(os.environ))"', 'ls -la', 'echo "KEY=x" >> .env']:
    expect('.env: ' + cmd, bash(cmd), False)
# everyday commands that name the file without printing it
for cmd in ['echo .env >> .gitignore', 'echo ".env" > .gitignore', 'printf ".env\\n" >> .gitignore',
            'grep ".env" .gitignore', 'ls -a | grep .env', 'grep -q .env .gitignore || echo .env >> .gitignore',
            'git check-ignore .env', 'git ls-files .env', 'git rm --cached .env', 'git checkout .env',
            'rm .env', 'mv .env .env.bak', 'mv .env.example .env', 'source .env', 'set -a; . .env; set +a',
            'docker compose --env-file .env up -d', 'docker run --env-file .env image', 'node --env-file=.env app.js',
            'scp .env host:/srv/app/', 'chmod 600 .env']:
    expect('.env: ' + cmd, bash(cmd), False)
for cmd in ['echo KEY=x > .env', 'grep KEY < .env', 'grep -e KEY .env', 'git diff .env', 'git add .env',
            'git -C /srv/app diff .env', 'docker compose --env-file .env up -d && cat .env', 'echo "$(cat .env)"',
            'printf "%s" "$(<.env)"', 'less .env', 'tar cf - .env']:
    expect('.env: ' + cmd, bash(cmd), True)
expect('.env: Read', g.decide({'tool_name': 'Read', 'tool_input': {'file_path': '/srv/app/.env'}}), True)
expect('.env: Read example', g.decide({'tool_name': 'Read', 'tool_input': {'file_path': '/srv/app/.env.example'}}), False)

g = load('/srv/app/SECRETS.md\n/srv/app/keys.yaml\n')
G = lambda **k: g.decide({'tool_name': 'Grep', 'tool_input': k, 'cwd': '/tmp'})
expect('Grep type md', G(pattern='x', path='/srv/app', output_mode='content', type='md'), True)
expect('Grep type yaml', G(pattern='x', path='/srv/app', output_mode='content', type='yaml'), True)
expect('Grep type py', G(pattern='x', path='/srv/app', output_mode='content', type='py'), False)

g = load('/srv/app/SECRETS.md\n', disable='loop, secrets')
expect('disabled: loop', bash('until [ -f /x ]; do sleep 1; done'), False)
expect('disabled: secrets', bash('cat /srv/app/SECRETS.md'), False)
expect('disabled: pkill still denied', bash('pkill -f app.py'), True)
expect('disabled: sudo-loop still denied', bash('for f in $FILES; do sudo rm "$f"; done'), True)
g = load('', disable='sudo-loop,pkill,git-add')
expect('disabled: sudo-loop', bash('for f in $FILES; do sudo rm "$f"; done'), False)
expect('disabled: pkill', bash('pkill -f app.py'), False)

# -- as a hook: JSON on stdin, the decision on stdout, silence when allowed or when the input is broken --
env = dict(os.environ, CLAUDE_GUARD_CONFIG=os.path.join(TMP, 'missing'), CLAUDE_GUARD_DISABLE='')
run_hook = lambda data: subprocess.run([sys.executable, HOOK], input=data, capture_output=True, text=True, env=env)
r = run_hook(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'while true; do sleep 1; done'}}))
out = json.loads(r.stdout)['hookSpecificOutput']
expect('hook: deny', out['permissionDecision'] == 'deny' and 'upper bound' in out['permissionDecisionReason'], True)
r = run_hook(json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}))
expect('hook: allowed is silent', r.stdout == '' and r.returncode == 0, True)
r = run_hook('not json')
expect('hook: broken input is silent', r.stdout == '' and r.returncode == 0, True)

print('all passed' if not fails else f'{fails} failed')
sys.exit(1 if fails else 0)
