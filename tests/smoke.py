"""End-to-end tests for the standalone CLI. Local fixtures only. Host Nix may fetch missing tools."""

import contextlib
import fcntl
import os
from pathlib import Path
import select
import shutil
import socket
import subprocess as sp
import sys
import tempfile

cli = Path(sys.argv[1]).resolve(strict=True)
python = ["--packages", "python3"]
pnpm = ["--packages", "nodejs,pnpm"]
install = [
    "pnpm", "--pm-on-fail=ignore", "install", "--ignore-scripts",
    "--ignore-pnpmfile", "--fetch-retries=0", "--registry=http://127.0.0.1:46251/",
]


def run(*args, cwd=None, code=0, timeout=60):
    p = sp.run([cli, "run", *args], cwd=cwd or work, env=env, timeout=timeout,
               capture_output=True, text=True)
    assert p.returncode == code, (p.returncode, p.stdout, p.stderr)
    return p.stdout


@contextlib.contextmanager
def server(group, mode="--group"):
    p = sp.Popen([cli, "run", *python, mode, group, "--", "python3", "-IB", "-c", """
import socket, sys
s = socket.socket()
s.bind(('127.0.0.1', 41837))
s.listen()
print('ready', flush=True)
while True:
    with s.accept()[0] as c:
        c.sendall(sys.argv[1].encode())
""", group], cwd=work, env=env, stdout=sp.PIPE)
    try:
        assert select.select([p.stdout], [], [], 10)[0] and p.stdout.readline() == b"ready\n"
        yield p
    finally:
        p.terminate()
        p.wait(timeout=5)
        assert select.select([p.stdout], [], [], 5)[0] and not p.stdout.read()


def client(group, cwd=None, mode="--group"):
    return run(*python, mode, group, "--", "python3", "-IB", "-c", """
import socket
try:
    with socket.create_connection(('127.0.0.1',41837), timeout=2) as s:
        print(s.recv(16).decode())
except ConnectionRefusedError:
    print('isolated')
""", cwd=cwd).strip()


def boundaries():
    # A launcher must never turn an inherited host descriptor into an
    # alternate path to a private file.
    fixture = other / "private"
    fixture.write_text("outside")
    with fixture.open("rb") as f:
        p = sp.run([cli, "run", *python, "--", "python3", "-IB", "-c", """
import os, sys
for name in os.listdir('/proc/self/fd'):
    try:
        info = os.fstat(int(name))
    except OSError:
        continue
    assert (info.st_dev, info.st_ino) != (int(sys.argv[1]), int(sys.argv[2]))
""", str(fixture.stat().st_dev), str(fixture.stat().st_ino)],
                   cwd=work, env=env, pass_fds=(f.fileno(),),
                   capture_output=True, timeout=10)
        assert p.returncode == 0, (p.returncode, p.stderr)
    assert run("--", "bash", "-c", "kill -TERM $$", code=143) == ""
    run("--", "true", cwd=Path(env["SANDBOX_STATE"]), code=125)
    run("--", "true", cwd=Path(env["SANDBOX_STATE"]).parent, code=125)
    # Invalid UTF-8 must not silently fall back to the default cache.
    invalid_state = os.fsencode(work / "state") + b"\xff"
    p = sp.run([cli, "run", "--", "true"], cwd=work, capture_output=True,
               env=dict(env, HOME=str(other), SANDBOX_STATE=invalid_state), timeout=10)
    assert p.returncode == 125 and not (other / ".local").exists()
    home = Path(env["SANDBOX_STATE"]).parent / "home"
    home.mkdir()
    defaults = dict(env, HOME=str(home))
    del defaults["SANDBOX_STATE"]
    sp.run([cli, "--", "true"], cwd=work, env=defaults, check=True, timeout=10)
    assert (home / ".local/state/cove/cache").is_dir()
    alias = work / "alias"
    alias.symlink_to(other, target_is_directory=True)
    p = sp.run([cli, "run", "--", "true"], cwd=work, capture_output=True,
               env=dict(env, SANDBOX_STATE=str(alias / "state")), timeout=10)
    assert p.returncode == 125 and not (other / "state").exists()
    script = work / "plain"
    script.write_text('printf "%s" "$1"; exit 42\n')
    script.chmod(0o700)
    assert run("--", "./plain", "two words", code=42) == "two words"
    # Test the short form too. Reject non-UTF-8 without changing bytes.
    p = sp.run([cli, "--", "echo", b"\xff"], cwd=work, env=env,
               capture_output=True, timeout=10)
    assert p.returncode == 125 and b"UTF-8" in p.stderr
    marker = work / ".git"
    marker.symlink_to(fixture)
    try:
        run("--", "true", code=125)
    finally:
        marker.unlink()
    run(*python, "--", "python3", "-IB", "-c", """
import errno, socket
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    try:
        sock.sendto(b'data', ('127.0.0.1', 41837))
    except OSError as e:
        assert e.errno == errno.EACCES, e
    else:
        raise AssertionError('offline UDP unexpectedly allowed')
""")
    print("ok: descriptor isolation, signals, state boundaries, Git symlink and UDP")


def isolation():
    marker = work / ".git"
    marker.write_text("host pointer")
    assert run("--", "bash", "-c", 'printf "%s" "$1"; exit 23', "_", "$x ' ;", code=23) == "$x ' ;"
    run("--", "bash", "-ec", """
        test ! -s .git
        test ! -e /nix/var/nix/daemon-socket/socket
        test -z "${TEST_MARKER-}"
        test "$(whoami)" = dev
        echo work > persistent
        echo tmp > /tmp/temporary
        echo home > "$HOME/temporary"
    """)
    assert marker.read_text() == "host pointer"
    marker.unlink()
    marker.mkdir()
    (marker / "config").write_text("private")
    run("--", "bash", "-ec", "test ! -e .git/config; test ! -w .git")
    assert (marker / "config").read_text() == "private"
    assert (work / "persistent").read_text().strip() == "work"
    run("--", "bash", "-ec", "test ! -e /tmp/temporary; test ! -e ~/temporary")
    run("--group", "../bad", "--", "true", code=125)
    run("--packages", "nodejs,../bad", "--", "true", code=125)
    run("--network", "--group", "test", "--", "true", code=125)
    run("--browser-group", "../bad", "--", "true", code=125)
    run("--browser-group", "test", "--network", "--", "true", code=125)
    run("--group", "test", "--browser-group", "test", "--", "true", code=125)
    with socket.socket(socket.AF_UNIX) as unix:
        unix.bind(str(work / "listener"))
        unix.listen()
        run(*python, "--", "python3", "-IB", "-c", """
import errno, os, socket, sys
assert not os.path.exists(sys.argv[1])
assert socket.if_nameindex() == [(1, 'lo')]
assert socket.socket().connect_ex(('127.0.0.1', 41837)) == errno.EACCES
assert socket.socket(socket.AF_UNIX).connect_ex('listener') == errno.EACCES
""", str(other))
    run(*python, "--network", "--", "python3", "-IB", "-c", """
import socket
with socket.create_connection(('127.0.0.1',3128),timeout=3) as s:
    s.sendall(b'CONNECT 127.0.0.1:443 HTTP/1.1\\r\\n\\r\\n')
    assert s.recv(64).startswith(b'HTTP/1.1 403')
""")
    print("ok: arguments, exit status, persistent files, Git, environment, sockets and proxy")


def groups():
    with server("one"):
        with server("two"):
            assert client("one") == "one"
            assert client("two") == "two"
            assert client("one", other) == "isolated"
            run("--cache-write", "--", "true", code=125)
        assert client("one") == "one"
        assert client("two") == "isolated"
    assert client("one") == "isolated"
    with server("ui", mode="--browser-group") as creator:
        # Check the creator separately: Bubblewrap also drops workload capabilities.
        status = Path(f"/proc/{creator.pid}/status").read_text().splitlines()
        caps = dict(line.split() for line in status if line.startswith("Cap"))
        for key in ["CapInh:", "CapPrm:", "CapEff:", "CapAmb:"]:
            assert int(caps[key], 16) == 0, (key, caps[key])
        assert client("other", mode="--browser-group") == "isolated"
        assert client("ui", mode="--browser-group") == "ui"
        assert client("ui", other, mode="--browser-group") == "isolated"
        assert client("ui") == "isolated"
        run(*python, "--browser-group", "ui", "--", "python3", "-IB", "-c", """
from pathlib import Path
import socket
assert {name for _, name in socket.if_nameindex()} == {"lo", "cove0"}
assert len(Path("/proc/net/route").read_text().splitlines()) == 1
for line in Path("/proc/net/ipv6_route").read_text().splitlines():
    route = line.split()
    assert route[1] != "00" or route[-1] == "lo"
for line in Path("/proc/self/status").read_text().splitlines():
    if line.startswith("Cap"):
        assert int(line.split()[1], 16) == 0
""")
    assert client("ui", mode="--browser-group") == "isolated"
    print("ok: independent groups, disconnected browser interface and cancellation")


def cancellation():
    # Keep a member alive after the first launcher exits.
    with contextlib.ExitStack() as stack:
        with server("live"):
            member = sp.Popen([cli, "run", "--group", "live", "--", "bash", "-c",
                               "readlink /proc/self/ns/net; exec sleep 30"],
                              cwd=work, env=env, stdout=sp.PIPE)
            stack.callback(member.communicate, timeout=5)
            stack.callback(member.kill)
            assert select.select([member.stdout], [], [], 5)[0]
            net = member.stdout.readline().decode().strip()
        assert net == run("--group", "live", "--", "readlink", "/proc/self/ns/net").strip()
    for flag in ["--network", "--cache-write"]:
        p = sp.Popen([cli, "run", flag, "--", "bash", "-ec",
                      "echo saved >/cache/before; echo ready; exec sleep 30"],
                     cwd=work, env=env, stdout=sp.PIPE, stderr=sp.PIPE)
        try:
            assert select.select([p.stdout], [], [], 5)[0] and p.stdout.readline() == b"ready\n"
            run("--", "true", code=125)
        finally:
            p.kill()
            # EOF includes the proxy and command descendants.
            assert p.communicate(timeout=5) == (b"", b"")
        assert not list(Path(env["SANDBOX_STATE"]).glob("proxy-*"))
        assert run("--cache-write", "--", "cat", "/cache/before") == "saved\n"
    print("ok: group continuity, cache writer and proxy cancellation")


def provisioning():
    from concurrent.futures import ThreadPoolExecutor
    def resolve(_):
        return run(*python, "--", "python3", "-V")
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert len(set(pool.map(resolve, range(3)))) == 1
    # Loss of a GC root must cause provisioning to repair it on the next run.
    root, = Path(env["SANDBOX_STATE"]).glob("tools/*/*/python3/root")
    with (Path(env["SANDBOX_STATE"]) / "provision.lock").open("r+") as slot:
        fcntl.flock(slot, fcntl.LOCK_EX)
        # Warm launches must still work when another tool is being built.
        run(*python, "--", "python3", "-V", timeout=10)
        root.unlink()
        # A cold launch waits for the slot. Cancel it while queued, then
        # verify that the next launch recovers the missing root.
        with sp.Popen([cli, "run", *python, "--", "python3", "-V"], cwd=work, env=env) as cold:
            try:
                cold.wait(timeout=1)
                raise AssertionError("cold launch skipped the provisioning lock")
            except sp.TimeoutExpired:
                # A slow launch alone doesn't prove the child reached flock.
                inode = os.fstat(slot.fileno()).st_ino
                assert any(
                    fields[1:6] == ["->", "FLOCK", "ADVISORY", "WRITE", str(cold.pid)]
                    and fields[6].endswith(f":{inode}")
                    for fields in map(str.split, Path("/proc/locks").read_text().splitlines())
                ), "cold launch did not queue on the provisioning lock"
            finally:
                cold.kill()
        assert not root.is_symlink()
    resolve(None)
    assert root.exists()
    print("ok: cold provisioning queue, warm launch and GC root recovery")


def caches():
    run("--cache-write", "--", "bash", "-ec", "echo base >/cache/marker")
    run("--", "bash", "-ec", "echo private >/cache/marker")
    assert run("--", "cat", "/cache/marker", cwd=other).strip() == "base"
    (work / "package.json").write_text('{"private":true,"dependencies":{"fixture":"1.0.0"}}')
    run(*python, *pnpm, "--group", "registry", "--cache-write", "--", "python3", "-IB", "-c", """
import base64, hashlib, http.server, io, json, subprocess, sys, tarfile, threading
meta = dict(name='fixture', version='1.0.0')
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode='w:gz') as tar:
    for name, body in [('package.json', json.dumps(meta).encode()), ('value', b'offline')]:
        info = tarfile.TarInfo('package/' + name)
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
archive = buf.getvalue()
meta['dist'] = dict(tarball='http://127.0.0.1:46251/file.tgz',
    integrity='sha512-' + base64.b64encode(hashlib.sha512(archive).digest()).decode())
doc = json.dumps({'name':'fixture','versions':{'1.0.0':meta},
    'dist-tags':{'latest':'1.0.0'},'time':{'1.0.0':'2020-01-01T00:00:00Z'}}).encode()
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        data = {'/fixture':doc, '/file.tgz':archive}[self.path]
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)
with http.server.HTTPServer(('127.0.0.1',46251), Handler) as s:
    threading.Thread(target=s.serve_forever, daemon=True).start()
    subprocess.run(sys.argv[1:], check=True, timeout=20)
""", *install)
    for name in ["package.json", "pnpm-lock.yaml"]:
        shutil.copyfile(work / name, other / name)
    run(*pnpm, "--", *install, "--offline", "--frozen-lockfile", cwd=other)
    assert (other / "node_modules/fixture/value").read_bytes() == b"offline"
    print("ok: cache overlay and offline pnpm reuse in a second project")


def toolchains():
    # Jekyll exercises local wrapper builds on first use. Later runs can
    # reuse them from the host store even with a fresh SANDBOX_STATE.
    site = work / "site"
    site.mkdir()
    (site / "index.html").write_text("---\n---\n{{ 'cove' | upcase }}\n")
    run("--packages", "ruby,jekyll", "--", "jekyll", "build", "--source", "site",
        "--destination", "_site", "--disable-disk-cache", timeout=600)
    assert (work / "_site/index.html").read_text().strip() == "COVE"
    print("ok: pinned Jekyll renders Liquid offline")

    # Keep large Nix downloads out of the default suite.
    cargo = ["--packages", "cargo,rustc"]
    run("--", "bash", "-ec", """
        test ! -e ~/.cargo
        test -z "${PLAYWRIGHT_BROWSERS_PATH-}${FONTCONFIG_FILE-}"
    """)
    run("--packages", "patchelf", "--", "bash", "-ec", """
        cp "$(type -P true)" ./true
        chmod u+w true
        patchelf --set-interpreter /lib64/ld-linux-x86-64.so.2 ./true
    """, timeout=600)
    run("--", "./true")
    # Use a real Cargo client against a private sparse registry. Fetch only.
    project = work / "cargo"
    project.mkdir()
    (project / "lib.rs").touch()
    (project / "Cargo.toml").write_text("""
[package]
name = "client"
version = "1.0.0"
edition = "2024"
[lib]
path = "lib.rs"
[dependencies]
fixture = "=1.0.0"
""")
    (project / ".cargo").mkdir()
    (project / ".cargo/config.toml").write_text("""
[source.crates-io]
replace-with = "local"
[source.local]
registry = "sparse+http://127.0.0.1:46252/"
""")
    run(*cargo, "--", "bash", "-ec", "touch ~/.cargo/registry/temporary",
        cwd=project, timeout=600)
    registry = Path(env["SANDBOX_STATE"]) / "cache/cargo-registry"
    assert not registry.exists()
    registry.symlink_to("..")
    run(*cargo, "--", "true", cwd=project, code=125)
    registry.unlink()
    run(*python, *cargo, "--group", "crates", "--cache-write", "--", "python3", "-IB", "-c", """
import hashlib, http.server, io, json, pathlib, subprocess, tarfile, threading
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w:gz") as tar:
    for name, body in [("Cargo.toml", b'[package]\\nname="fixture"\\nversion="1.0.0"\\n'),
                       ("src/lib.rs", b"")]:
        info = tarfile.TarInfo("fixture-1.0.0/" + name)
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))
archive = buf.getvalue()
record = dict(name="fixture", vers="1.0.0", deps=[], features={}, yanked=False,
              cksum=hashlib.sha256(archive).hexdigest())
files = {"/config.json": b'{"dl":"http://127.0.0.1:46252"}',
         "/fi/xt/fixture": json.dumps(record).encode() + b"\\n",
         "/fixture/1.0.0/download": archive}
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in files:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Length", str(len(files[self.path])))
        self.send_header("ETag", '"1"')
        self.end_headers()
        self.wfile.write(files[self.path])
with http.server.HTTPServer(("127.0.0.1", 46252), Handler) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    subprocess.run(["cargo", "fetch"], check=True, timeout=20)
for name in ["config.toml", "credentials.toml"]:
    (pathlib.Path.home() / ".cargo" / name).touch()
""", cwd=project)
    assert list(registry.glob("cache/*/fixture-1.0.0.crate"))
    second = shutil.copytree(project, other / "cargo")
    run(*cargo, "--", "bash", "-ec", """
        test ! -e ~/.cargo/config.toml
        test ! -e ~/.cargo/credentials.toml
        cargo fetch --offline --locked
        rm ~/.cargo/registry/cache/*/fixture-1.0.0.crate
    """, cwd=second)
    run(*cargo, "--", "cargo", "fetch", "--offline", "--locked", cwd=second)
    print("ok: conventional ELF loader, Cargo registry reuse and disposable configuration")

    browsers = ["--packages", "playwright-browsers"]
    root = run(*browsers, "--", "bash", "-ec", """
        test -r "$FONTCONFIG_FILE"
        test -d "$PLAYWRIGHT_BROWSERS_PATH"
        echo "$PLAYWRIGHT_BROWSERS_PATH"
    """, timeout=600).strip()
    assert root.startswith("/nix/store/")
    run("--", "test", "!", "-e", root)
    # Headless Chromium can start without usable fonts yet return empty innerText.
    for flags, online in [([], "false"), (["--group", "ui"], "false"), (["--browser-group", "ui"], "true")]:
        (work / "text.spec.js").write_text("""
const { test, expect } = require('@playwright/test');
test('visible text', async ({ page }) => {
    expect(await page.evaluate(() => navigator.onLine)).toBe(ONLINE);
    await page.setContent('<h1>Ready</h1>');
    expect(await page.locator('h1').innerText()).toBe('Ready');
});
""".replace("ONLINE", online))
        run(*browsers, "--packages", "playwright-test", *flags, "--",
            "playwright", "test", "--workers=1", "text.spec.js", timeout=600)
    print("ok: visible text and navigator.onLine in default, loopback and browser modes")


with tempfile.TemporaryDirectory(prefix="cove-") as tmp:
    work = Path(tmp) / "work"
    other = Path(tmp) / "other"
    work.mkdir()
    other.mkdir()
    env = dict(os.environ, SANDBOX_STATE=str(Path(tmp) / ("state-" + "x" * 84)), TEST_MARKER="hidden")
    provisioning()
    boundaries()
    isolation()
    groups()
    cancellation()
    caches()
    if "--toolchains" in sys.argv[2:]:
        toolchains()
