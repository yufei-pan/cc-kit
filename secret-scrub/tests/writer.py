"""The test suite's writer process (the interleavings in test_claude_scrub.py), driven by commands on stdin, one per
line; it answers 'ok N' on stdout after each one (N = the command's number), so the caller can tell a command that
is blocked (an open held back by a lease) from a done one.
Lines are numbered JSONL records: {"n": K, "text": "line K"}.
  append K   open O_APPEND, write line K, close (as Claude Code and pi add a line to a session)
  open       open O_APPEND and keep the fd
  write K    write line K on the kept fd
  half K     write the first 15 bytes of line K on the kept fd (Node's async appendFile writes a line over 512 KiB
             in several write() calls, the fd held between them)
  rest K     write the rest of line K
  close      close the kept fd
  rewrite    read the file whole, then open it O_TRUNC and write it back with one line put first (a writer that
             rewrites the file from its own copy: pi's _rewriteFile on a migration)
  swap K     write the file's content plus line K to a temporary and rename it over the file (an atomic writer)
  hold       open O_RDONLY and keep it (a reader: tail -f, less)
  drop       close the reader
  openat     open O_WRONLY without O_APPEND, at the end, and keep it (a writer at its own offset: a shell's >)
  writeat K  write line K at that fd's own offset
  tombcut K  the first half of how Claude Code takes a line out: open "r+", read the file, truncate it at the start
             of record K's line, keep the bytes after that line
  tombput    its second half: write those bytes back at the cut, close
  sleep MS   wait MS milliseconds (the writer's own clock: what it does next happens while the caller works)"""
import json, os, sys, time

path = sys.argv[1]
fd = rfd = None


def line(k):
    return (json.dumps({'n': int(k), 'text': f'line {k}'}) + '\n').encode()


for i, cmd in enumerate(sys.stdin):
    op, *arg = cmd.split()
    if op == 'append':
        f = os.open(path, os.O_WRONLY | os.O_APPEND)
        os.write(f, line(arg[0]))
        os.close(f)
    elif op == 'open':
        fd = os.open(path, os.O_WRONLY | os.O_APPEND)
    elif op == 'write':
        os.write(fd, line(arg[0]))
    elif op == 'half':
        os.write(fd, line(arg[0])[:15])
    elif op == 'rest':
        os.write(fd, line(arg[0])[15:])
    elif op == 'close':
        os.close(fd)
    elif op == 'rewrite':
        with open(path, 'rb') as f:
            data = f.read()
        f = os.open(path, os.O_WRONLY | os.O_TRUNC)
        os.write(f, line(-3) + data)
        os.close(f)
    elif op == 'swap':
        with open(path, 'rb') as f:
            data = f.read()
        with open(path + '.w', 'wb') as f:
            f.write(data + line(arg[0]))
        os.rename(path + '.w', path)
    elif op == 'hold':
        rfd = os.open(path, os.O_RDONLY)
    elif op == 'drop':
        os.close(rfd)
    elif op == 'openat':
        fd = os.open(path, os.O_WRONLY)
        os.lseek(fd, 0, os.SEEK_END)
    elif op == 'writeat':
        os.write(fd, line(arg[0]))
    elif op == 'tombcut':
        tfd = os.open(path, os.O_RDWR)
        data = os.pread(tfd, os.fstat(tfd).st_size, 0)
        start = 0
        for raw in data.splitlines(keepends=True):
            if json.loads(raw).get('n') == int(arg[0]):
                break
            start += len(raw)
        cut, rest = start, data[start + len(raw):]
        os.ftruncate(tfd, cut)
    elif op == 'tombput':
        os.pwrite(tfd, rest, cut)
        os.close(tfd)
    elif op == 'sleep':
        time.sleep(int(arg[0]) / 1000)
    print('ok', i, flush=True)
