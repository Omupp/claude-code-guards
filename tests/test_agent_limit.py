#!/usr/bin/env python3
"""Tests for hooks/claude-agent-limit. Run: python3 tests/test_agent_limit.py"""
import json, os, subprocess, sys, tempfile

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'hooks', 'claude-agent-limit')
fails = 0


def expect(label, ok):
    global fails
    if not ok:
        fails += 1
        print('NG ', label)


class Session:
    """One fake home directory and one session id"""

    def __init__(self, limits=None):
        self.home = tempfile.mkdtemp(prefix='limit-test-')
        self.cwd = os.path.join(self.home, 'project')
        os.makedirs(os.path.join(self.cwd, '.claude', 'agents'))
        self.env = dict(os.environ, HOME=self.home)
        self.env.pop('CLAUDE_AGENT_LIMITS', None)
        if limits is not None:
            self.env['CLAUDE_AGENT_LIMITS'] = limits
        self.n = 0

    def agent_file(self, name, model):
        with open(os.path.join(self.cwd, '.claude', 'agents', name + '.md'), 'w') as f:
            f.write(f'---\nname: {name}\nmodel: {model}\n---\nbody\n')

    def run(self, data):
        data = dict(data, session_id='s1', cwd=self.cwd)
        r = subprocess.run([sys.executable, HOOK], input=json.dumps(data), capture_output=True, text=True, env=self.env)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def start(self, agent_type=None, model=None):
        """True when the subagent is allowed to start"""
        self.n += 1
        ti = {}
        if agent_type:
            ti['subagent_type'] = agent_type
        if model:
            ti['model'] = model
        out = self.run({'hook_event_name': 'PreToolUse', 'tool_name': 'Agent', 'tool_input': ti,
                        'tool_use_id': f'toolu_{self.n}'})
        if not out:
            return True
        d = json.loads(out)['hookSpecificOutput']
        assert d['permissionDecision'] == 'deny' and 'may run at once' in d['permissionDecisionReason']
        return False

    def stop(self, agent_type='', transcript_model=None):
        data = {'hook_event_name': 'SubagentStop', 'agent_type': agent_type}
        if transcript_model:
            p = os.path.join(self.home, f'transcript-{self.n}.jsonl')
            with open(p, 'w') as f:
                f.write(json.dumps({'message': {'model': transcript_model}}) + '\n')
            data['agent_transcript_path'] = p
        self.run(data)


# default limits: opus 4, sonnet 6, haiku unlimited
s = Session()
s.agent_file('builder', 'opus')
s.agent_file('researcher', 'sonnet')
s.agent_file('reader', 'haiku')
s.agent_file('same-as-main', 'inherit')
expect('4 opus-class agents start', all(s.start('builder') for _ in range(4)))
expect('5th opus-class agent is denied', not s.start('builder'))
expect('an agent type without a file counts as opus', not s.start('general-purpose'))
expect('model: inherit counts as opus', not s.start('same-as-main'))
expect('sonnet has its own limit', all(s.start('researcher') for _ in range(6)))
expect('7th sonnet agent is denied', not s.start('researcher'))
expect('haiku is unlimited', all(s.start('reader') for _ in range(12)))
expect('the model parameter wins over the agent file', s.start('builder', model='haiku'))
expect('the model parameter can also select a full class', not s.start('reader', model='opus'))
s.stop('builder', 'claude-opus-4-1')
expect('a finished opus agent frees one slot', s.start('builder'))
expect('and only one', not s.start('builder'))
s.stop('reader', 'claude-haiku-4-5')
expect('a finished haiku agent frees no opus slot', not s.start('builder'))
s.stop('researcher')
expect('a slot is released by agent type when there is no transcript', s.start('researcher') and not s.start('researcher'))

# the same agent type under two model classes: a finished sonnet run must not free the opus slot
t = Session('opus=1,sonnet=1')
expect('mixed: opus slot taken', t.start('general-purpose') and not t.start('general-purpose'))
expect('mixed: sonnet slot taken', t.start('general-purpose', model='sonnet') and not t.start('general-purpose', model='sonnet'))
t.stop('general-purpose', 'claude-sonnet-4-5')
expect('mixed: the sonnet slot is the one released', t.start('general-purpose', model='sonnet'))
expect('mixed: the opus slot is still held', not t.start('general-purpose'))
out = t.run({'hook_event_name': 'PreToolUse', 'tool_input': {}, 'tool_use_id': 'toolu_msg'})
expect('singular in the message', 'At most 1 opus-class subagent may run' in out)

# the OFF file disables the hook
off = os.path.join(s.home, '.cache', 'claude-agent-limit', 'OFF')
open(off, 'w').close()
expect('OFF file: everything passes', s.start('builder'))
os.remove(off)
expect('OFF file removed: the limit is back', not s.start('builder'))

# sessions do not share slots
r = subprocess.run([sys.executable, HOOK], env=s.env, capture_output=True, text=True, input=json.dumps(
    {'hook_event_name': 'PreToolUse', 'tool_input': {'subagent_type': 'builder'}, 'session_id': 's2', 'cwd': s.cwd,
     'tool_use_id': 'toolu_x'}))
expect('another session has its own slots', r.stdout == '')

# limits from the environment
s = Session('opus=1,haiku=2')
s.agent_file('reader', 'haiku')
s.agent_file('researcher', 'sonnet')
expect('custom: 1 opus', s.start() and not s.start())
expect('custom: 2 haiku', s.start('reader') and s.start('reader') and not s.start('reader'))
expect('custom: sonnet is now unlimited', all(s.start('researcher') for _ in range(10)))
s.stop('researcher', 'claude-sonnet-4-5')
expect('custom: a finished unlimited agent frees no slot', not s.start())
s = Session('nonsense')
expect('unreadable limits fall back to the defaults', all(s.start() for _ in range(4)) and not s.start())

# broken input is ignored
r = subprocess.run([sys.executable, HOOK], input='not json', capture_output=True, text=True, env=s.env)
expect('broken input: silent, exit 0', r.returncode == 0 and r.stdout == '')

print('all passed' if not fails else f'{fails} failed')
sys.exit(1 if fails else 0)
