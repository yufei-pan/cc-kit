"""The program with a home of the test's own, so that no test reads or writes the account's real one.

load(TOOL, HOME) gives it as a module. Run as a program, `python3 -I isolated.py TOOL ARGS...` does what `python3 -I
claude_scrub.py ARGS...` would, with $HOME as the account's home, no secret source and no folder to clean but what --paths
names ($HOME may be the real one). `isolated.py --lists TOOL ARGS...`, for a $HOME of the
test's own, keeps the program's lists, less each path outside $HOME: a test run as root would read the machine's real ones.
($HOME set for the program itself does neither: it takes its home from the password file.)"""
import importlib.util, os, pwd, sys, types

sys.dont_write_bytecode = True


def load(tool, home, name='claude_scrub', uid=None):
    """The program as a module, for an account whose home is home and whose number is uid (the test's own when None).
    Loading it reads no source."""
    real = pwd.getpwuid, os.getuid
    pwd.getpwuid = lambda uid: types.SimpleNamespace(pw_dir=home)
    if uid is not None:
        os.getuid = lambda: uid
    try:
        spec = importlib.util.spec_from_file_location(name, tool)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        pwd.getpwuid, os.getuid = real
    return mod


if __name__ == '__main__':
    lists = sys.argv[1] == '--lists'
    tool, *args = sys.argv[1 + lists:]
    home = os.environ.get('HOME', '/nonexistent').rstrip('/')
    mod = sys.modules['claude_scrub'] = load(tool, home)  # by its name, which the worker processes find it under

    def inside(paths):
        return [p for p in paths if lists and p.startswith(home + '/')]
    mod.TARGETS = inside(mod.TARGETS)
    mod.SOURCES = {kind: inside(paths) for kind, paths in mod.SOURCES.items()} if lists else {}
    sys.argv = [tool] + args
    sys.exit(mod.run())
