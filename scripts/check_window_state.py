#!/usr/bin/env python3
"""Game-free checks of --window-state, the start state of the game window.

1. Builds the option of scripts/run.py on a parser of its own: it takes the three states only,
   and its default is shown. Runs the production start command on each state: shown, noactivate
   and minimized give SW_SHOW, SW_SHOWNOACTIVATE and SW_SHOWMINNOACTIVE.
2. Runs the three launcher statements of scripts/run.py on each state with the production option
   and the production start command: STARTUPINFO takes the command of the state, the window
   query allows a minimized window only with minimized, and the launch record takes the state.
3. Runs the production window check of scripts/native_window.py on authored window states.
   Without the allowance it gives the former result. With the allowance a visible window of the
   process counts minimized or not; another process, another class and a hidden window stay
   not ready. A table stands in for user32, so the check needs no Windows desktop.
4. Mutants of the two files must fail.
No game run; no performance claim."""
import argparse
import ast
import contextlib
import ctypes
import io
from pathlib import Path
import types

ROOT = Path(__file__).resolve().parents[1]
# --window-state value: STARTUPINFO.wShowWindow of the first ShowWindow call of the game process.
COMMANDS = {'shown': 5, 'noactivate': 4, 'minimized': 7}  # SW_SHOW, SW_SHOWNOACTIVATE, SW_SHOWMINNOACTIVE
PID = 4242
DESKTOP = (0, 0, 2560, 1440)
# The rect that Windows reports for a minimized window.
MINIMIZED = dict(rect=[-32000, -32000, -31840, -31960], minimized=True)
# Each (name, old, new) of scripts/run.py: the old text must occur exactly once.
LAUNCHER_MUTANTS = [
    ('minimized-show-command', "'minimized':7}", "'minimized':5}"),
    ('noactivate-show-command', "'noactivate':4,", "'noactivate':5,"),
    ('window-query-allowance-not-passed',
     "visible_native_window(p.pid,allow_minimized=args.window_state=='minimized')",
     'visible_native_window(p.pid)'),
    ('default-not-shown', "default='shown',help='Start state of the game window",
     "default='minimized',help='Start state of the game window"),
    ('launch-record-key-missing', "    record['window_state']=args.window_state\n", ''),
]
# Each (name, old, new) of scripts/native_window.py: the old text must occur exactly once.
WINDOW_MUTANTS = [
    ('other-process-ready-with-allowance', "state['pid'] == pid and",
     "(state['pid'] == pid or allow_minimized) and"),
    ('minimized-ready-without-allowance', "owned and not state['minimized']", 'owned'),
    ('readiness-allowance-not-passed', 'is_ready_window(state, pid, desktop, allow_minimized)',
     'is_ready_window(state, pid, desktop)'),
]


def entry(source):
    """The main function of one run.py text."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name == 'main':
            return node
    raise AssertionError('the launcher has no main function')


def option(source):
    """The --window-state action of one run.py text, on a parser of its own."""
    for node in ast.walk(entry(source)):
        if (isinstance(node, ast.Call) and ast.unparse(node.func) == 'ap.add_argument' and node.args
                and isinstance(node.args[0], ast.Constant) and node.args[0].value == '--window-state'):
            parser = argparse.ArgumentParser()
            exec(compile(ast.Expression(node), 'run.py --window-state', 'eval'), {'ap': parser})
            return parser
    raise AssertionError('the launcher has no --window-state option')


def function(source, name):
    """The function of one run.py text that has this name, run on its own."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            namespace = {}
            exec(compile(ast.Module(body=[node], type_ignores=[]), 'run.py ' + name, 'exec'), namespace)
            return namespace[name]
    raise AssertionError('the launcher has no function ' + name)


def runs(source, written, called, **names):
    """The one assignment statement of the launcher entry that writes `written` and calls
    `called`, run on its own. Returns the names after the statement ran. No statement or more
    than one is a failure of the launcher."""
    found = []
    for node in ast.walk(entry(source)):
        if not isinstance(node, ast.Assign):
            continue
        if written is not None and not ast.unparse(node).startswith(written + ' ='):
            continue
        if called is not None and not (isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == called):
            continue
        found.append(node)
    assert len(found) == 1, 'the launcher has %d statements for %s' % (len(found), written or called)
    exec(compile(ast.Module(body=found, type_ignores=[]), 'run.py statement', 'exec'), names)
    return names


def launcher_states(source):
    """The production option, start command and launcher statements on each window state."""
    parser = option(source)
    for state in COMMANDS:
        chosen = parser.parse_args(['--window-state', state]).window_state
        assert chosen == state, 'the option turns %s into %r' % (state, chosen)
    assert parser.parse_args([]).window_state == 'shown', 'the default window state is not shown'
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            parser.parse_args(['--window-state', 'hidden'])
        except SystemExit:
            pass
        else:
            raise AssertionError('the option accepts a state outside %s' % sorted(COMMANDS))
    start_command = function(source, 'window_show_command')
    for state, command in COMMANDS.items():
        assert start_command(state) == command, '%s does not give command %d' % (state, command)
    for state in COMMANDS:
        args = types.SimpleNamespace(window_state=state)
        startup = runs(source, 'startup.wShowWindow', 'window_show_command', startup=types.SimpleNamespace(),
                       args=args, window_show_command=start_command)['startup']
        assert startup.wShowWindow == COMMANDS[state], 'the launcher starts %s with %r' % (state, startup.wShowWindow)
        seen = []
        runs(source, None, 'visible_native_window', p=types.SimpleNamespace(pid=PID), args=args,
             visible_native_window=lambda pid, allow_minimized=False: seen.append(allow_minimized))
        assert seen == [state == 'minimized'], 'the window query of %s got the allowance %r' % (state, seen)
        record = runs(source, "record['window_state']", None, record={}, args=args)['record']
        assert record == {'window_state': state}, 'the launch record of %s is %r' % (state, record)


def state(**changes):
    """A visible window of the game process and of the game class. The changes replace its values."""
    return dict(dict(pid=PID, class_name='ps3recomp_d3d12', rect=[234, 234, 1530, 993],
                     visible=True, minimized=False), **changes)


NOT_OWNED = (dict(pid=9756), dict(class_name='Default IME'), dict(visible=False))


def desktop(source):
    """One native_window.py text with a table of authored windows in place of user32.
    Returns the module and its table: a window handle to its window state."""
    module = types.ModuleType('native_window')
    exec(compile(source, 'native_window.py', 'exec'), module.__dict__)
    table = {}

    def name(hwnd, buffer, size):
        buffer.value = table[hwnd]['class_name']
        return 1

    def rect(hwnd, out):
        out.left, out.top, out.right, out.bottom = table[hwnd]['rect']
        return 1

    user = types.SimpleNamespace(
        EnumWindows=lambda callback, parameter: all(callback(hwnd, 0) for hwnd in table),
        GetSystemMetrics=lambda index: DESKTOP[(76, 77, 78, 79).index(index)],
        GetWindowThreadProcessId=lambda hwnd, out: setattr(out, 'value', table[hwnd]['pid']) or 1,
        GetClassNameW=name, GetWindowRect=rect,
        IsWindowVisible=lambda hwnd: table[hwnd]['visible'], IsIconic=lambda hwnd: table[hwnd]['minimized'])
    class Api(types.SimpleNamespace):
        """ctypes for the table: WinDLL, byref and WINFUNCTYPE come from the table. The other
        names are those of ctypes."""

        def __getattr__(self, name):
            return getattr(ctypes, name)

    # byref() hands the ctypes object itself to the table. The callback type keeps the Python function.
    module.__dict__['ctypes'] = Api(
        WinDLL=lambda *arguments, **keywords: user, byref=lambda obj: obj,
        WINFUNCTYPE=lambda *types_: lambda function: function)
    return module, table


def window_check(source):
    """The production window check of one native_window.py text: the readiness test on authored
    window states, then the window query over the table of the desktop."""
    module, table = desktop(source)
    ready = module.is_ready_window
    # Without the allowance: the former result.
    assert ready(state(), PID, DESKTOP), 'a shown owned window is not ready'
    for changes in (dict(rect=[5000, 0, 6000, 800]), dict(minimized=True), *NOT_OWNED):
        assert not ready(state(**changes), PID, DESKTOP), changes
    # With the allowance: a visible owned window counts minimized or not. The desktop is not tested.
    for changes in ({}, MINIMIZED, dict(rect=[5000, 0, 6000, 800])):
        assert ready(state(**changes), PID, DESKTOP, True), changes
    for changes in NOT_OWNED:
        assert not ready(state(**MINIMIZED, **changes), PID, DESKTOP, True), changes
    # The window query: a window of another process and a hidden window stay not ready.
    table[1] = state(**MINIMIZED, pid=9756)
    table[2] = state(visible=False)
    assert module.visible_native_window(PID) is None, 'another process or a hidden window is ready'
    assert module.visible_native_window(PID, allow_minimized=True) is None, 'a hidden window is ready'
    # The owned window is minimized: it is ready only with the allowance.
    table[3] = state(**MINIMIZED)
    assert module.visible_native_window(PID) is None, 'a minimized window is ready without the allowance'
    assert module.visible_native_window(PID, allow_minimized=True) == dict(state(**MINIMIZED), hwnd=3), \
        'a minimized owned window is not ready with the allowance'
    # The owned window is shown: it is ready both ways.
    table[3] = state()
    for allowance in (False, True):
        assert module.visible_native_window(PID, allow_minimized=allowance) == dict(state(), hwnd=3), \
            'a shown owned window is not ready'


def rejects(name, check, *arguments):
    """One check of one mutant: each failure rejects the mutant."""
    try:
        check(*arguments)
    except (Exception, SystemExit):  # every failure of the behaviour states rejects the mutant
        print('REJECT %s' % name)
        return
    raise AssertionError('accepted mutant ' + name)


def main():
    run = (ROOT / 'scripts/run.py').read_text(encoding='utf-8')
    window = (ROOT / 'scripts/native_window.py').read_text(encoding='utf-8')
    launcher_states(run)
    window_check(window)
    for name, old, new in LAUNCHER_MUTANTS:
        assert run.count(old) == 1, 'launcher mutant %s has no anchor' % name
        rejects(name, launcher_states, run.replace(old, new, 1))
    for name, old, new in WINDOW_MUTANTS:
        assert window.count(old) == 1, 'window mutant %s has no anchor' % name
        rejects(name, window_check, window.replace(old, new, 1))
    print('PASS: window state option, %d states; %d launcher mutants and %d window mutants rejected'
          % (len(COMMANDS), len(LAUNCHER_MUTANTS), len(WINDOW_MUTANTS)))


if __name__ == '__main__':
    main()
