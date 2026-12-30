"""pytest runs test_quick.py alone here. Every other test file is a script that runs its tests when it is started, for minutes:
long.py runs those, side by side, in `make test` only."""
from pathlib import Path

collect_ignore = [p.name for p in Path(__file__).parent.glob('test_*.py') if p.name != 'test_quick.py']
