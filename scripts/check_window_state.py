#!/usr/bin/env python3
"""Game-free checks of --window-state, the minimized game window of the launcher.

1. Builds the option of scripts/run.py on a parser of its own: it takes the two states shown
   and minimized only, and its default is shown.
2. Runs the window statements of scripts/run.py on each state, with the production functions of
   scripts/native_window.py. shown: the ready query finds the shown owned window, and the launcher
   sends no window command. minimized: the ready query finds the shown owned window, the launcher
   minimizes it without activation, reads its state again and records minimized_after in
   window.json. A window that does not minimize stops the run with one reason line.
3. Runs the production functions of scripts/native_window.py on authored window states. The ready
   check gives the former result. minimize_owned_window sends SW_SHOWMINNOACTIVE to the owned game
   window only: another process and another class get no command. native_window_state reads the
   visibility and the minimized state. A table stands in for user32, so the check needs no Windows
   desktop.
4. Mutants of the two files must fail.
No game run; no performance claim."""
import argparse
import ast
import contextlib
import ctypes
import io
import json
from pathlib import Path
import types

ROOT = Path(__file__).resolve().parents[1]
STATES = ('shown', 'minimized')
PID = 4242
DESKTOP = (0, 0, 2560, 1440)
ELAPSED = 1.5
CREATE_TIME = 123.5
# The rect that Windows reports for a minimized window.
MINIMIZED_RECT = [-32000, -32000, -31840, -31960]
# Each (name, old, new) of scripts/run.py: the old text must occur exactly once.
LAUNCHER_MUTANTS = [
    ('minimize-not-called', 'minimize_owned_window(window)', 'pass'),
    ('result-not-verified', "if window.get('minimized_after') is False:", 'if False:'),
    ('result-not-read', "window['minimized_after']=native_window_state(window['hwnd'])['minimized']",
     "window['minimized_after']=True"),
    ('startup-command-not-shown', 'startup.wShowWindow=0 if args.headless else 5',
     'startup.wShowWindow=0 if args.headless else 7'),
    ('startup-command-headless-not-hidden', 'startup.wShowWindow=0 if args.headless else 5',
     'startup.wShowWindow=5 if args.headless else 5'),
    ('ready-query-takes-a-flag', 'window=visible_native_window(p.pid)',
     'window=visible_native_window(p.pid,allow_minimized=True)'),
    ('default-not-shown', "default='shown',help='Window state of the run",
     "default='minimized',help='Window state of the run"),
    ('launch-record-key-missing', "    record['window_state']=args.window_state\n", ''),
]
# Each (name, old, new) of scripts/native_window.py: the old text must occur exactly once.
WINDOW_MUTANTS = [
    ('minimize-command-6', 'user.ShowWindow(hwnd, 7)', 'user.ShowWindow(hwnd, 6)'),
    ('pid-not-checked', "if owner.value != state['pid'] or name.value != 'ps3recomp_d3d12':",
     "if name.value != 'ps3recomp_d3d12':"),
    ('class-not-checked', "if owner.value != state['pid'] or name.value != 'ps3recomp_d3d12':",
     "if owner.value != state['pid']:"),
    ('after-state-reads-visibility',
     'return dict(visible=bool(user.IsWindowVisible(hwnd)), minimized=bool(user.IsIconic(hwnd)))',
     'return dict(visible=bool(user.IsWindowVisible(hwnd)), minimized=bool(user.IsWindowVisible(hwnd)))'),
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


def runs(source, written, **names):
    """The one assignment statement of the launcher entry that writes `written`, run on its own.
    Returns the names after the statement ran. No statement or more than one is a failure of the
    launcher."""
    found: list[ast.stmt] = [node for node in ast.walk(entry(source))
             if isinstance(node, ast.Assign) and ast.unparse(node).startswith(written + ' =')]
    assert len(found) == 1, 'the launcher has %d statements for %s' % (len(found), written)
    exec(compile(ast.Module(body=found, type_ignores=[]), 'run.py statement', 'exec'), names)
    return names


def statement(source, test):
    """The one `if` statement of the launcher entry that has this test, in a loop of its own,
    so that `break` ends the statement. The loop runs the statement one time. Returns the
    compiled statement."""
    found: list[ast.stmt] = [node for node in ast.walk(entry(source))
             if isinstance(node, ast.If) and ast.unparse(node.test) == test]
    assert len(found) == 1, 'the launcher has %d statements for if %s' % (len(found), test)
    loop = ast.While(test=ast.Constant(True), body=[*found, ast.Break()], orelse=[])
    module = ast.fix_missing_locations(ast.Module(body=[loop], type_ignores=[]))
    return compile(module, 'run.py ' + test, 'exec')


def game_window(**changes):
    """A visible window of the game process and of the game class. The changes replace its values.
    A window with obey=False does not take a minimize command."""
    return dict(dict(pid=PID, class_name='ps3recomp_d3d12', rect=[234, 234, 1530, 993],
                     visible=True, minimized=False), **changes)


NOT_OWNED = (dict(pid=9756), dict(class_name='Default IME'), dict(visible=False),
             dict(rect=[5000, 0, 6000, 800]))


class Desktop:
    """The desktop of the check in place of user32. `windows` maps a window handle to its
    authored window state. `calls` lists the ShowWindow calls. `after_query` is a function of no
    arguments. It runs once after each window query, so a test can change the table between the
    query and the next call."""

    def __init__(self):
        self.windows = {}
        self.calls = []
        self.after_query = lambda: None

    def user(self):
        """The function table of this desktop. Plain functions take the argtypes of the
        production code."""

        def query(callback, parameter):
            for hwnd in self.windows:
                callback(hwnd, parameter)
            self.after_query()
            self.after_query = lambda: None
            return 1

        def owner(hwnd, out):
            out.value = self.windows.get(hwnd, {}).get('pid', 0)
            return 1

        def name(hwnd, buffer, size):
            buffer.value = self.windows.get(hwnd, {}).get('class_name', '')
            return 1

        def rect(hwnd, out):
            out.left, out.top, out.right, out.bottom = self.windows.get(hwnd, {}).get('rect', [0, 0, 0, 0])
            return 1

        def show(hwnd, command):
            self.calls.append((hwnd, command))
            window = self.windows.get(hwnd)
            if window and command in (2, 6, 7) and window.get('obey', True):
                window.update(minimized=True, rect=list(MINIMIZED_RECT))
            return 1

        return types.SimpleNamespace(
            EnumWindows=query,
            GetSystemMetrics=lambda index: DESKTOP[(76, 77, 78, 79).index(index)],
            GetWindowThreadProcessId=owner, GetClassNameW=name, GetWindowRect=rect,
            IsWindowVisible=lambda hwnd: int(self.windows.get(hwnd, {}).get('visible', False)),
            IsIconic=lambda hwnd: int(self.windows.get(hwnd, {}).get('minimized', False)),
            ShowWindow=show)


class Output:
    """The run directory of the check: write_text keeps the text of the file."""

    def __truediv__(self, name):
        return self

    def write_text(self, text):
        self.text = text


def window_module(source, desktop):
    """One native_window.py text with the desktop in place of user32."""
    module = types.ModuleType('native_window')
    exec(compile(source, 'native_window.py', 'exec'), module.__dict__)

    class Api(types.SimpleNamespace):
        """ctypes for the desktop: WinDLL, byref and WINFUNCTYPE come from the desktop. The other
        names are those of ctypes."""

        def __getattr__(self, name):
            return getattr(ctypes, name)

    # byref() hands the ctypes object itself to the desktop. The callback type keeps the Python function.
    module.__dict__['ctypes'] = Api(
        WinDLL=lambda *arguments, **keywords: desktop.user(),
        byref=lambda obj: obj, WINFUNCTYPE=lambda *types_: lambda function: function)
    return module, desktop


def window_check(source):
    """The production functions of one native_window.py text on authored window states."""
    module, desktop = window_module(source, Desktop())
    ready = module.is_ready_window
    # The ready check gives the former result: a minimized owned window is not ready.
    assert ready(game_window(), PID, DESKTOP), 'a shown owned window is not ready'
    for changes in (dict(minimized=True), *NOT_OWNED):
        assert not ready(game_window(**changes), PID, DESKTOP), changes
    # The window query finds the shown owned window and no minimized window. It sends no command.
    desktop.windows[3] = game_window()
    assert module.visible_native_window(PID) == dict(game_window(), hwnd=3), \
        'the window query does not find the shown owned window'
    desktop.windows[3] = game_window(minimized=True, rect=MINIMIZED_RECT)
    assert module.visible_native_window(PID) is None, 'the window query finds a minimized owned window'
    assert desktop.calls == [], 'the window query sends a window command'
    # minimize_owned_window sends SW_SHOWMINNOACTIVE (7) to the owned game window.
    desktop.windows[3] = game_window()
    module.minimize_owned_window(dict(game_window(), hwnd=3))
    assert desktop.calls == [(3, 7)], 'minimize_owned_window sent %r to the owned game window' % desktop.calls
    assert module.native_window_state(3) == dict(visible=True, minimized=True), \
        'native_window_state does not read the minimized owned window'
    # The system gives another process or another class at the call: no command.
    for changes in (dict(pid=9756), dict(class_name='Default IME')):
        desktop.windows[3] = game_window(**changes)
        try:
            module.minimize_owned_window(dict(game_window(), hwnd=3))
        except RuntimeError:
            pass
        else:
            raise AssertionError('minimize_owned_window does not refuse a window of %r' % changes)
        assert desktop.calls == [(3, 7)], 'minimize_owned_window sent a command to a window of %r' % changes
    # native_window_state reads a shown window and a hidden window.
    desktop.windows[3] = game_window()
    assert module.native_window_state(3) == dict(visible=True, minimized=False), \
        'native_window_state reads a shown window as minimized'
    desktop.windows[3] = game_window(visible=False)
    assert module.native_window_state(3) == dict(visible=False, minimized=False), \
        'native_window_state reads a hidden window as visible'


def launcher(source, window, state, desktop):
    """The window statements of one run.py text on one state. The production functions of one
    native_window.py text run over the desktop. Returns the names after the statements ran."""
    module, _ = window_module(window, desktop)
    out = Output()
    names = dict(window_ready=False, job_capture_armed=True, p=types.SimpleNamespace(pid=PID),
                 args=types.SimpleNamespace(window_state=state, capture_menu=None, menu_replay=None),
                 out=out, elapsed=ELAPSED, record={'create_time': CREATE_TIME}, reason=None,
                 visible_native_window=module.visible_native_window,
                 minimize_owned_window=module.minimize_owned_window,
                 native_window_state=module.native_window_state, json=json,
                 print=lambda *arguments, **keywords: None)
    exec(statement(source, 'not window_ready'), names)
    return names


def launcher_states(source, window):
    """The production option, STARTUPINFO command, launch record and window statements of one
    run.py text on each state."""
    parser = option(source)
    for state in STATES:
        chosen = parser.parse_args(['--window-state', state]).window_state
        assert chosen == state, 'the option turns %s into %r' % (state, chosen)
    assert parser.parse_args([]).window_state == 'shown', 'the default window state is not shown'
    with contextlib.redirect_stderr(io.StringIO()):
        for value in ('noactivate', 'hidden'):
            try:
                parser.parse_args(['--window-state', value])
            except SystemExit:
                continue
            raise AssertionError('the option accepts %s' % value)
    for state in STATES:
        # STARTUPINFO stays at SW_SHOW for each windowed state and SW_HIDE for --headless.
        startup = runs(source, 'startup.wShowWindow', startup=types.SimpleNamespace(),
                       args=types.SimpleNamespace(headless=False))['startup']
        assert startup.wShowWindow == 5, \
            'the launcher starts %s with the STARTUPINFO command %r' % (state, startup.wShowWindow)
        headless_startup = runs(source, 'startup.wShowWindow', startup=types.SimpleNamespace(),
                                args=types.SimpleNamespace(headless=True))['startup']
        assert headless_startup.wShowWindow == 0, \
            'the launcher starts headless with the STARTUPINFO command %r' % headless_startup.wShowWindow
        record = runs(source, "record['window_state']", record={},
                      args=types.SimpleNamespace(window_state=state))['record']
        assert record == {'window_state': state}, 'the launch record of %s is %r' % (state, record)
        # The owned game window is shown and takes the command.
        desktop = Desktop()
        desktop.windows[3] = game_window()
        names = launcher(source, window, state, desktop)
        assert names['window_ready'] is True and names['reason'] is None, \
            'the launcher of %s stops before the window is ready: %r' % (state, names['reason'])
        written = json.loads(names['out'].text)
        before = dict(game_window(), hwnd=3, elapsed=ELAPSED, create_time=CREATE_TIME)
        if state == 'shown':
            assert desktop.calls == [], 'the launcher of shown sends a window command'
            assert written == before, 'window.json of shown is %r' % written
            continue
        assert desktop.calls == [(3, 7)], \
            'the launcher of minimized does not minimize the ready window: %r' % desktop.calls
        # window.json holds the state before the minimize call and the result of the call.
        assert written == dict(before, minimized_after=True), 'window.json of minimized is %r' % written
        # The window does not take the command: the run stops with one reason line.
        desktop = Desktop()
        desktop.windows[3] = game_window(obey=False)
        names = launcher(source, window, state, desktop)
        assert isinstance(names['reason'], str) and names['reason'].strip(), \
            'the launcher of minimized does not stop when the window stays shown'
        written = json.loads(names['out'].text)
        assert written.get('minimized_after') is False, \
            'window.json does not record the failed minimize: %r' % written
        # Another process owns the window handle at the call: no command, and the run stops.
        desktop = Desktop()
        desktop.windows[3] = game_window()
        desktop.after_query = lambda: desktop.windows[3].update(pid=9756)
        names = launcher(source, window, state, desktop)
        assert desktop.calls == [], 'the launcher sends a window command to a window of another process'
        assert isinstance(names['reason'], str) and names['reason'].strip(), \
            'the launcher does not stop when another process owns the window at the call'
        written = json.loads(names['out'].text)
        assert written.get('minimized_after') is False and written.get('minimize_error'), \
            'window.json does not record the refused minimize: %r' % written


def rejects(name, check, *arguments):
    """One check of one mutant: each failure rejects the mutant."""
    try:
        check(*arguments)
    except (Exception, SystemExit) as error:  # every failure of the behaviour states rejects the mutant
        print('REJECT %s: %s' % (name, ' '.join(str(error).split()) or type(error).__name__))
        return
    raise AssertionError('accepted mutant ' + name)


def main():
    run = (ROOT / 'scripts/run.py').read_text(encoding='utf-8')
    window = (ROOT / 'scripts/native_window.py').read_text(encoding='utf-8')
    launcher_states(run, window)
    window_check(window)
    for name, old, new in LAUNCHER_MUTANTS:
        assert run.count(old) == 1, 'launcher mutant %s has no anchor' % name
        rejects(name, launcher_states, run.replace(old, new, 1), window)
    for name, old, new in WINDOW_MUTANTS:
        assert window.count(old) == 1, 'window mutant %s has no anchor' % name
        rejects(name, window_check, window.replace(old, new, 1))
    print('PASS: window state option, %d states; %d launcher mutants and %d window mutants rejected'
          % (len(STATES), len(LAUNCHER_MUTANTS), len(WINDOW_MUTANTS)))


if __name__ == '__main__':
    main()
