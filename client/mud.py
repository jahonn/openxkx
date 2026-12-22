#!/usr/bin/env python3
"""PKUXKX MUD client: telnet negotiation, ANSI stripping, session log,
and a background daemon with a local control socket.

Usage:
  mud.py probe [host] [port]          # connect, print banner, exit
  mud.py start [host] [port]          # start background daemon
  mud.py send "cmd1" "cmd2" ...       # send commands, print new output
  mud.py read [--all]                 # print new (or all) output
  mud.py status | stop
  mud.py login                        # login using account.json

Can be run directly (python3 client/mud.py ...) or as a module
(python3 -m client.mud ...) from the repository root.
Runtime files (session.log, ctl.sock, daemon.pid, account.json, ...) live in
the repository root by default; set OPENXKX_DIR to use another directory.
"""
import json, os, re, socket, sys, time, threading, select, signal

# The main client lives in client/, so the repository root is one level up.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.environ.get("OPENXKX_DIR") or REPO_ROOT
LOG = os.path.join(DIR, "session.log")
RAW = os.path.join(DIR, "session.raw.log")
SOCK = os.path.join(DIR, "ctl.sock")
PIDF = os.path.join(DIR, "daemon.pid")
MARK = os.path.join(DIR, ".read_offset")
HOST, PORT, ENC = "mud.pkuxkx.net", 8081, "utf-8"

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[=>78MDc]")

class Telnet:
    def __init__(self, host, port):
        self.s = socket.create_connection((host, port), timeout=15)
        self.s.settimeout(None)
        # Detect dead/half-open links (e.g. after the host was suspended) quickly.
        try:
            self.s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 30)
            self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 10)
            self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
            self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 30000)
        except OSError:
            pass
        self.state = 0  # 0 data, 1 iac, 2 opt, 3 sb
        self.cmd = None
        self.sb = bytearray()
        self.sent = set()

    def _reply(self, b):
        try: self.s.sendall(bytes(b))
        except OSError: pass

    def feed(self, data):
        out = bytearray()
        for b in data:
            if self.state == 0:
                if b == IAC: self.state = 1
                else: out.append(b)
            elif self.state == 1:
                if b == IAC: out.append(IAC); self.state = 0
                elif b in (DO, DONT, WILL, WONT): self.cmd = b; self.state = 2
                elif b == SB: self.sb = bytearray(); self.state = 3
                else: self.state = 0
            elif self.state == 2:
                opt = b
                if self.cmd == DO:
                    if opt == 1 and ("WILL", 1) not in self.sent:  # ECHO: let server echo
                        pass
                    if opt not in (1, 3):
                        self._reply([IAC, WONT, opt])
                elif self.cmd == WILL:
                    if opt not in (1, 3):
                        self._reply([IAC, DONT, opt])
                self.state = 0
            elif self.state == 3:
                if b == IAC: self.state = 4
                else: self.sb.append(b)
            elif self.state == 4:
                if b == SE:
                    if len(self.sb) >= 2 and self.sb[1] == 1:  # TTYPE SEND
                        self._reply([IAC, SB, 24, 0] + list(b"ANSI") + [IAC, SE])
                    self.state = 0
                else:
                    self.sb.append(b); self.state = 3
        return bytes(out)

    def send_line(self, text):
        data = text.encode(ENC).replace(bytes([IAC]), bytes([IAC, IAC]))
        self.s.sendall(data + b"\r\n")

def clean(text):
    text = ANSI_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1a\x1c-\x1f]", "", text)
    return text

def ts():
    return time.strftime("%Y-%m-%d %H:%M:%S")

def append(path, s):
    with open(path, "a", encoding="utf-8") as f:
        f.write(s)

def probe(host, port, wait=6):
    t = Telnet(host, port)
    buf = b""
    end = time.time() + wait
    while time.time() < end:
        r, _, _ = select.select([t.s], [], [], 1)
        if r:
            d = t.s.recv(65536)
            if not d: break
            buf += t.feed(d)
    text = clean(buf.decode(ENC, "replace"))
    append(LOG, f"\n===== [{ts()}] probe {host}:{port} =====\n" + text)
    print(text)
    t.s.close()

class Daemon:
    def __init__(self, host, port):
        self.host, self.port = host, port
        self.t = None
        self.lock = threading.Lock()
        self.decoder_tail = b""
        self.connected = False
        self.gen = 0
        self.last_rx = time.time()
        self.connect()

    def connect(self):
        self.t = Telnet(self.host, self.port)
        self.connected = True
        self.gen += 1
        append(LOG, f"\n===== [{ts()}] connected {self.host}:{self.port} =====\n")

    def recv_loop(self, gen=None):
        import codecs
        dec = codecs.getincrementaldecoder(ENC)("replace")
        sock = self.t.s
        while True:
            if gen is not None and gen != self.gen:
                return
            try:
                d = sock.recv(65536)
            except OSError as e:
                d = b""
            if gen is not None and gen != self.gen:
                return
            if not d:
                self.connected = False
                append(LOG, f"\n===== [{ts()}] connection closed by server =====\n")
                return
            self.last_rx = time.time()
            data = self.t.feed(d)
            append(RAW, data.decode("latin-1"))
            txt = clean(dec.decode(data))
            if txt:
                append(LOG, txt)

    def serve(self):
        if os.path.exists(SOCK): os.unlink(SOCK)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(SOCK); os.chmod(SOCK, 0o600); srv.listen(5)
        open(PIDF, "w").write(str(os.getpid()))
        threading.Thread(target=self.recv_loop, args=(self.gen,), daemon=True).start()
        while True:
            c, _ = srv.accept()
            try:
                msg = b""
                while not msg.endswith(b"\n"):
                    chunk = c.recv(65536)
                    if not chunk: break
                    msg += chunk
                req = json.loads(msg.decode("utf-8"))
                resp = self.handle(req)
            except Exception as e:
                resp = {"ok": False, "error": repr(e)}
            try: c.sendall(json.dumps(resp).encode("utf-8"))
            except OSError: pass
            c.close()
            if resp.get("stop"):
                break
        try: self.t.s.close()
        except OSError: pass
        for p in (SOCK, PIDF):
            if os.path.exists(p): os.unlink(p)

    def handle(self, req):
        op = req.get("op")
        if op == "send":
            for line in req.get("lines", []):
                if not self.connected:
                    return {"ok": False, "error": "not connected", "connected": False}
                try:
                    self.t.send_line(line)
                except OSError as e:
                    self.connected = False
                    append(LOG, "\n===== [%s] connection closed by server (send failed: %s) =====\n" % (ts(), e.__class__.__name__))
                    return {"ok": False, "error": "send failed", "connected": False}
                shown = line if not req.get("secret") else "********"
                append(LOG, f"\n>>> [{ts()}] {shown}\n")
                time.sleep(req.get("gap", 0.8))
            return {"ok": True}
        if op == "status":
            return {"ok": True, "pid": os.getpid(), "host": self.host, "port": self.port, "connected": self.connected,
                    "last_rx_age": round(time.time() - self.last_rx, 1), "wall": time.time()}
        if op == "reconnect":
            try: self.t.s.close()
            except OSError: pass
            self.connected = False
            append(LOG, "\n===== [%s] reconnect requested =====\n" % ts())
            self.connect()
            threading.Thread(target=self.recv_loop, args=(self.gen,), daemon=True).start()
            return {"ok": True, "connected": True}
        if op == "stop":
            append(LOG, f"\n===== [{ts()}] daemon stopped =====\n")
            return {"ok": True, "stop": True}
        return {"ok": False, "error": "unknown op"}

def ctl(req, timeout=30):
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(timeout)
    c.connect(SOCK)
    c.sendall(json.dumps(req).encode("utf-8") + b"\n")
    data = b""
    while True:
        chunk = c.recv(65536)
        if not chunk: break
        data += chunk
    c.close()
    return json.loads(data.decode("utf-8"))

def running():
    if not os.path.exists(SOCK): return False
    try: return ctl({"op": "status"}, 5).get("ok", False)
    except OSError: return False

def read_new(all_=False):
    if not os.path.exists(LOG): return ""
    off = 0
    if not all_ and os.path.exists(MARK):
        try: off = int(open(MARK).read().strip() or 0)
        except ValueError: off = 0
    with open(LOG, "rb") as f:
        f.seek(off)
        data = f.read()
    open(MARK, "w").write(str(off + len(data)))
    return data.decode("utf-8", "replace")

def wait_quiet(quiet=1.5, maxwait=8):
    end = time.time() + maxwait
    last_size = -1; last_change = time.time()
    while time.time() < end:
        size = os.path.getsize(LOG) if os.path.exists(LOG) else 0
        if size != last_size:
            last_size = size; last_change = time.time()
        elif time.time() - last_change >= quiet and last_size > 0:
            return
        time.sleep(0.2)

def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__); return
    cmd = a[0]
    host = a[1] if len(a) > 2 else HOST
    port = int(a[2]) if len(a) > 2 and a[2].isdigit() else PORT
    if cmd == "probe":
        probe(host, port)
    elif cmd == "start":
        if running():
            print("already running"); return
        for p in (SOCK, PIDF):
            if os.path.exists(p): os.unlink(p)
        if os.fork() == 0:
            os.setsid()
            dn = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2): os.dup2(dn, fd)
            Daemon(host, port).serve()
            os._exit(0)
        for _ in range(50):
            if running(): break
            time.sleep(0.2)
        wait_quiet(2, 8)
        print(read_new())
    elif cmd == "send":
        wait = 6
        lines = []
        secret = False
        i = 1
        while i < len(a):
            if a[i] == "--wait": wait = float(a[i+1]); i += 2; continue
            if a[i] == "--secret": secret = True; i += 1; continue
            lines.append(a[i]); i += 1
        ctl({"op": "send", "lines": lines, "secret": secret})
        wait_quiet(1.5, wait)
        print(read_new())
    elif cmd == "read":
        print(read_new("--all" in a))
    elif cmd == "status":
        print(json.dumps(ctl({"op": "status"}) if running() else {"ok": False, "running": False}))
    elif cmd == "stop":
        if running(): print(json.dumps(ctl({"op": "stop"})))
        else: print("not running")
    elif cmd == "login":
        acc = json.load(open(os.path.join(DIR, "account.json")))
        ctl({"op": "send", "lines": [acc["id"]], "secret": False})
        time.sleep(1.5)
        ctl({"op": "send", "lines": [acc["password"]], "secret": True})
        wait_quiet(1.5, 8)
        print(read_new())
    else:
        print(__doc__)

if __name__ == "__main__":
    main()
