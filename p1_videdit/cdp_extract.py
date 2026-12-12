#!/usr/bin/env python3
"""通过 Chrome DevTools Protocol 提取 SharePoint 文件夹里每个文件的分享链接。
只用 Python 标准库手写 WebSocket 握手 + 帧编解码。"""
import os, sys, json, socket, base64, hashlib, struct, urllib.request, time, subprocess, signal

PORT = 9223
URL = "https://tenant.sharepoint.com/:f:/g/personal/example_user/<SHARE_TOKEN>?e=<PASSCODE>"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def http_json(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=5) as r:
        return json.load(r)


class WS:
    def __init__(self, url):
        # ws://127.0.0.1:PORT/devtools/page/XXX
        rest = url[len("ws://"):]
        hostport, self.path = rest.split("/", 1)
        self.path = "/" + self.path
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {self.path} HTTP/1.1\r\nHost: {hostport}\r\n"
               f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        assert b"101" in buf.split(b"\r\n")[0], buf[:200]
        self.buf = buf.split(b"\r\n\r\n", 1)[1]
        self.counter = 0

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, obj):
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(data)
        header = b"\x81"
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(header + mask + masked)

    def recv(self):
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._recv_exact(8))[0]
            payload = self._recv_exact(n)
            if opcode == 1:
                return json.loads(payload)
            if opcode == 8:
                raise EOFError("closed")

    def call(self, method, params=None, timeout=60):
        self.counter += 1
        mid = self.counter
        self.send({"id": mid, "method": method, "params": params or {}})
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self.recv()
            if msg.get("id") == mid:
                return msg
        raise TimeoutError(method)


def main():
    proc = subprocess.Popen([
        CHROME, "--headless", "--disable-gpu", "--no-sandbox",
        f"--remote-debugging-port={PORT}",
        "--user-data-dir=/tmp/chrome-cdp-extract",
        "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ver = None
        for _ in range(20):
            try:
                ver = http_json("/json/version")
                break
            except Exception:
                time.sleep(1)
        if not ver:
            raise RuntimeError("CDP not ready")
        # 新建 target
        target = http_json("/json/new?" + URL) if False else None
        pages = http_json("/json")
        wsurl = next(p["webSocketDebuggerUrl"] for p in pages if p["type"] == "page")
        ws = WS(wsurl)
        ws.call("Page.enable")
        ws.call("Runtime.enable")
        ws.call("Page.navigate", {"url": URL})
        # 等页面渲染出文件行
        expr = r"""
        (() => {
          const cbs = document.querySelectorAll('input[type=checkbox][aria-label$=".MOV"], input[type=checkbox][aria-label$=".mp4"]');
          return Array.from(cbs).map(cb => {
            const row = cb.closest('[data-automationid^="row-"]');
            return {name: cb.getAttribute('aria-label'), rowId: row ? row.getAttribute('data-automationid') : null};
          });
        })()
        """
        result = None
        for _ in range(30):
            r = ws.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
            val = r.get("result", {}).get("result", {}).get("value")
            if val and len(val) >= 3:
                result = val
                break
            time.sleep(2)
        print("FILES:", json.dumps(result, ensure_ascii=False))
        # 尝试从 React fiber 里挖 item id / share url
        expr2 = r"""
        (() => {
          const out = [];
          const cbs = document.querySelectorAll('input[type=checkbox][aria-label$=".MOV"]');
          cbs.forEach(cb => {
            const row = cb.closest('[data-automationid^="row-"]');
            if (!row) return;
            const key = Object.keys(row).find(k => k.startsWith('__reactFiber'));
            let fiber = key ? row[key] : null, found = [];
            let depth = 0;
            while (fiber && depth < 25) {
              const p = fiber.memoizedProps;
              if (p) {
                for (const k of Object.keys(p)) {
                  const v = p[k];
                  if (typeof v === 'string' && (v.length > 30) && /IQ[A-Za-z0-9_-]{30,}|share|download|url/i.test(v)) {
                    found.push(k + '=' + v.slice(0, 120));
                  }
                  if (v && typeof v === 'object' && v.itemId) found.push('itemId=' + v.itemId);
                }
              }
              fiber = fiber.return; depth++;
            }
            out.push({name: cb.getAttribute('aria-label'), clues: found.slice(0, 25)});
          });
          return out;
        })()
        """
        r2 = ws.call("Runtime.evaluate", {"expression": expr2, "returnByValue": True})
        print("CLUES:", json.dumps(r2.get("result", {}).get("result", {}).get("value"), ensure_ascii=False, indent=1)[:6000])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    main()
