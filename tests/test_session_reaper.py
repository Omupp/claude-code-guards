#!/usr/bin/env python3
"""Tests for tools/claude-session-reaper (Linux only). Run: python3 tests/test_session_reaper.py

A fake `claude remote-control` parent and child are started so that every condition can be exercised
without a real Claude Code session."""
import json, os, shutil, signal, subprocess, sys, tempfile, time

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools', 'claude-session-reaper')
fails = 0

if not sys.platform.startswith('linux'):
    print('skipped: needs /proc')
    sys.exit(0)


def expect(label, ok, detail=''):
    global fails
    if not ok:
        fails += 1
        print('NG ', label, detail)


def starttime(pid):
    s = open(f'/proc/{pid}/stat').read()
    return s[s.rindex(')') + 2:].split()[19]


def alive(pid):
    try:
        return open(f'/proc/{pid}/stat').read().rsplit(')', 1)[1].split()[0] != 'Z'
    except OSError:
        return False


home = tempfile.mkdtemp(prefix='reaper-test-')
sess = os.path.join(home, '.claude', 'sessions')
os.makedirs(sess)
env = dict(os.environ, HOME=home)

# A parent whose command line reads "claude remote-control", with sleeping children.
bindir = os.path.join(home, 'bin')
os.makedirs(bindir)
parent_script = os.path.join(bindir, 'claude')
with open(parent_script, 'w') as f:
    f.write('#!/bin/sh\nfor i in 1 2 3 4; do sleep 300 & echo $!; done\nwait\n')
os.chmod(parent_script, 0o755)
parent = subprocess.Popen([parent_script, 'remote-control'], stdout=subprocess.PIPE, text=True)
kids = [int(parent.stdout.readline()) for _ in range(4)]
other = subprocess.Popen(['sleep', '300'])          # not a child of remote-control
now = time.time() * 1000


def session(pid, **over):
    d = {'entrypoint': 'sdk-cli', 'tmux': 'remote-control:1', 'status': 'idle', 'procStart': starttime(pid),
         'statusUpdatedAt': now - 13 * 3.6e6, 'bridgeSessionId': f'test-{pid}'}
    d.update(over)
    with open(os.path.join(sess, f'{pid}.json'), 'w') as f:
        json.dump(d, f)


def run(*args):
    r = subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, env=env, timeout=120)
    return r.returncode, r.stdout + r.stderr


try:
    old_idle, busy, recent, reused = kids
    session(old_idle)                                       # the only one that should be stopped
    session(busy, status='busy')
    session(recent, statusUpdatedAt=now - 1 * 3.6e6)
    session(reused, procStart='1')                          # PID now belongs to another process
    session(other.pid)                                      # parent is not remote-control
    session(os.getpid(), entrypoint='cli', tmux='')         # an interactive session
    with open(os.path.join(sess, '999999999.json'), 'w') as f:
        f.write('{}')                                       # process is gone
    with open(os.path.join(sess, 'broken.json'), 'w') as f:
        f.write('not json')

    code, out = run('--dry-run')
    expect('dry run exits 0', code == 0, out)
    expect('dry run names only the old idle session', f'stop PID {old_idle} ' in out and out.count('stop PID') == 1, out)
    expect('dry run sends no signal', all(alive(k) for k in kids))
    expect('summary counts', 'remote-control children: 3, stop candidates: 1, stale session files: 2' in out, out)

    code, out = run('--hours', '24')
    expect('--hours 24 finds nothing', code == 0 and 'stop PID' not in out, out)

    code, out = run()
    expect('real run exits 0', code == 0, out)
    deadline = time.time() + 5
    while alive(old_idle) and time.time() < deadline:
        time.sleep(0.1)
    expect('the old idle session is stopped', not alive(old_idle), out)
    expect('busy, recent and reused-PID sessions survive', alive(busy) and alive(recent) and alive(reused))
    expect('a process outside remote-control survives', other.poll() is None)
finally:
    for pid in kids + [other.pid, parent.pid]:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    parent.wait()
    other.wait()
    shutil.rmtree(home, ignore_errors=True)

print('all passed' if not fails else f'{fails} failed')
sys.exit(1 if fails else 0)
