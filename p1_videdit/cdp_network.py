#!/usr/bin/env python3
"""CDP 网络拦截：抓取 SharePoint 文件夹页面加载时的 API 响应，提取文件元数据。"""
import os, sys, json, socket, base64, struct, urllib.request, time, subprocess

PORT = 9224
URL = "https://tenant.sharepoint.com/:f:/g/personal/example_user/<SHARE_TOKEN>?e=<PASSCODE>"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def http_json(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=5) as r:
        return json.load(r)


class WS:
    def __init__(self, url):
        rest = url[len("ws://"):]
        hostport, self.path = rest.split("/", 1)
        self.path = "/" + self.path
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {self.path} HTTP/1.1\r\nHost: {hostport}\r\n"
               f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        assert b"101" in buf.split(b"\r\n")[0]
        self.buf = buf.split(b"\r\n\r\n", 1)[1]
        self.counter = 0
        self.events = []

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(1 << 20)
            if not chunk: raise EOFError
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, obj):
        data = json.dumps(obj).encode()
        mask = os.urandom(4); n = len(data)
        header = b"\x81"
        if n < 126: header += bytes([0x80 | n])
        elif n < 65536: header += bytes([0x80 | 126]) + struct.pack("!H", n)
        else: header += bytes([0x80 | 127]) + struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(header + mask + masked)

    def recv(self):
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F; n = b2 & 0x7F
            if n == 126: n = struct.unpack("!H", self._recv_exact(2))[0]
            elif n == 127: n = struct.unpack("!Q", self._recv_exact(8))[0]
            payload = self._recv_exact(n)
            if opcode == 1: return json.loads(payload)
            if opcode == 8: raise EOFError

    def pump(self, seconds):
        import time as _t
        end = _t.time() + seconds
        self.sock.settimeout(1)
        while _t.time() < end:
            try:
                self.events.append(self.recv())
            except socket.timeout:
                pass
            except EOFError:
                break
        self.sock.settimeout(60)

    def call(self, method, params=None, timeout=30):
        self.counter += 1; mid = self.counter
        self.send({"id": mid, "method": method, "params": params or {}})
        end = time.time() + timeout
        while time.time() < end:
            msg = self.recv()
            if msg.get("id") == mid: return msg
            self.events.append(msg)
        raise TimeoutError(method)


def main():
    proc = subprocess.Popen([
        CHROME, "--headless", "--disable-gpu", "--no-sandbox",
        f"--remote-debugging-port={PORT}",
        "--user-data-dir=/tmp/chrome-cdp-net",
        "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(20):
            try:
                http_json("/json/version"); break
            except Exception: time.sleep(1)
        pages = http_json("/json")
        wsurl = next(p["webSocketDebuggerUrl"] for p in pages if p["type"] == "page")
        ws = WS(wsurl)
        ws.call("Network.enable")
        ws.call("Page.enable")
        ws.call("Page.navigate", {"url": URL})
        ws.pump(20)  # 收集 20 秒网络事件
        # 从响应体里找含文件名/MOV 的 API 响应
        hits = []
        for ev in ws.events:
            if ev.get("method") != "Network.responseReceived": continue
            p = ev["params"]; resp = p["response"]
            u = resp["url"]
            if "_api" in u.lower() or "list" in u.lower() or "drive" in u.lower():
                hits.append((u, p["requestId"], resp.get("status")))
        print(f"API responses: {len(hits)}")
        for u, rid, st in hits[:40]:
            print(f"  [{st}] {u[:160]}")
        # 取响应体
        for u, rid, st in hits:
            try:
                r = ws.call("Network.getResponseBody", {"requestId": rid})
                body = r.get("result", {}).get("body", "")
                if any(fn in body for fn in ["IMG_8723", "IMG_8724", "IMG_8725"]):
                    print(f"\n=== HIT BODY from {u[:120]} ===")
                    print(body[:8000])
                    open("/tmp/sp_api_hit.json", "w").write(body)
                    break
            except Exception:
                pass
    finally:
        proc.terminate()
        try: proc.wait(timeout=5)
        except Exception: proc.kill()


if __name__ == "__main__":
    main()
