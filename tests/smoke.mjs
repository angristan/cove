/** End-to-end tests for the standalone CLI. Host Nix may fetch missing tools. */
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import {
    closeSync, copyFileSync, cpSync, existsSync, fstatSync, globSync, lstatSync,
    mkdirSync, mkdtempSync, openSync, readFileSync, realpathSync, rmSync, statSync,
    symlinkSync, unlinkSync, writeFileSync,
} from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const [, , binary, option, ...extra] = process.argv;
assert(binary && (!option || option === "--toolchains") && !extra.length,
    "usage: node tests/smoke.mjs /absolute/cove [--toolchains]");
const cli = realpathSync(binary);
const tmp = mkdtempSync(join(tmpdir(), "cove-"));
const work = join(tmp, "work");
const other = join(tmp, "other");
// Force the proxy's socket path beyond sockaddr_un.sun_path even under /tmp.
const state = join(tmp, "state-" + "x".repeat(84));
const env = { ...process.env, SANDBOX_STATE: state, TEST_MARKER: "hidden" };
const node = ["--packages", "nodejs"];
const fixture = ["--", "node", "fixture.mjs"];
const text = path => readFileSync(path, "utf8");

function launch(args, { cwd = work, environment = env, timeout = 60_000, fd, shell, short } = {}) {
    const argv = short ? args : ["run", ...args];
    const child = spawn(shell ? "bash" : cli, shell ? ["-c", shell, "_", cli, ...argv] : argv, {
        cwd, env: environment, timeout, killSignal: "SIGKILL",
        stdio: ["ignore", "pipe", "pipe", ...(fd === undefined ? [] : [fd])],
    });
    let stdout = "", stderr = "";
    const ready = Promise.withResolvers();
    let waiting = true;
    child.stdout.setEncoding("utf8").on("data", chunk => {
        stdout += chunk;
        if (waiting && stdout.includes("\n")) {
            waiting = false;
            ready.resolve(stdout.split("\n", 1)[0]);
        }
    });
    child.stderr.setEncoding("utf8").on("data", chunk => { stderr += chunk; });
    // close (unlike exit) also waits for descendants to release both pipes.
    const done = once(child, "close").then(([code, signal]) => {
        ready.resolve(null);
        return { code, signal, stdout, stderr };
    });
    return { child, done, line: ready.promise, timeout };
}

async function finish({ child, done, timeout }, ms = timeout) {
    try {
        return await within(done, ms, "Cove or its descendants did not close their pipes");
    } finally {
        if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
        child.stdout.destroy();
        child.stderr.destroy();
    }
}

async function run(args, options = {}) {
    const result = await finish(launch(args, options));
    assert.equal(result.code, options.code ?? 0,
        `${args.join(" ")}: ${result.signal ?? result.code}\n${result.stdout}${result.stderr}`);
    if (options.error) assert.match(result.stderr, options.error);
    return result.stdout;
}

async function within(promise, ms, message) {
    let timer;
    try {
        return await Promise.race([promise, new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error(message)), ms);
        })]);
    } finally {
        clearTimeout(timer);
    }
}

async function stop(job, signal = "SIGKILL") {
    job.child.kill(signal);
    return finish(job, 5000);
}

async function queued(pid, inode) {
    // A slow launch alone doesn't prove the child reached flock.
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
        for (const line of text("/proc/locks").split("\n")) {
            const fields = line.split(/\s+/);
            if (fields.slice(1, 6).join(" ") === `-> FLOCK ADVISORY WRITE ${pid}`
                && fields[6].endsWith(`:${inode}`)) return;
        }
        await delay(20);
    }
    assert.fail(`process ${pid} did not queue on the provisioning lock`);
}

async function provisioning() {
    const version = [...node, "--", "node", "-v"];
    // Let all three launchers finish before cleanup, even if one fails.
    const results = await Promise.allSettled([run(version), run(version), run(version)]);
    const versions = results.map(result => {
        if (result.status === "rejected") throw result.reason;
        return result.value;
    });
    assert.equal(new Set(versions).size, 1);
    const roots = globSync(`${state}/tools/*/*/nodejs/root`);
    assert.equal(roots.length, 1);
    const [root] = roots;
    const fd = openSync(`${state}/provision.lock`, "r+");
    try {
        // flock leaves the lock on the open file description shared with us.
        execFileSync("flock", ["-x", "3"], { stdio: ["ignore", "pipe", "pipe", fd], timeout: 5000 });
        await run(version, { timeout: 10_000 });
        unlinkSync(root);
        const cold = launch(version);
        try {
            await queued(cold.child.pid, fstatSync(fd, { bigint: true }).ino);
        } finally {
            assert.equal((await stop(cold)).signal, "SIGKILL");
        }
        assert.equal(lstatSync(root, { throwIfNoEntry: false }), undefined);
    } finally {
        closeSync(fd);
    }
    await run(version);
    assert(statSync(root).isDirectory());
    console.log("ok: cold provisioning queue, warm launch and GC root recovery");
}

async function stateBoundaries() {
    await run(["--", "true"], { cwd: state, code: 125 });
    await run(["--", "true"], { cwd: tmp, code: 125 });
    // Build invalid byte strings in Bash, before any UTF-8 conversion by Node.
    await run(["--", "true"], {
        shell: String.raw`export SANDBOX_STATE="$PWD/state"$'\xff'; exec "$@"`,
        environment: { ...env, HOME: other }, code: 125,
    });
    assert(!existsSync(`${other}/.local`));

    const home = `${tmp}/home`;
    mkdirSync(home);
    const defaults = { ...env, HOME: home };
    delete defaults.SANDBOX_STATE;
    await run(["--", "true"], { short: true, environment: defaults });
    assert(statSync(`${home}/.local/state/cove/cache`).isDirectory());

    symlinkSync(other, `${work}/alias`);
    await run(["--", "true"], {
        environment: { ...env, SANDBOX_STATE: `${work}/alias/state` }, code: 125,
    });
    assert(!existsSync(`${other}/state`));
}

async function boundaries() {
    // Pass a real host descriptor to the launcher, then check every guest fd.
    const path = `${other}/private`;
    writeFileSync(path, "outside");
    const fd = openSync(path, "r");
    try {
        const { dev, ino } = fstatSync(fd, { bigint: true });
        await run([...node, ...fixture, "descriptors", String(dev), String(ino)], { fd });
    } finally {
        closeSync(fd);
    }
    assert.equal(await run(["--", "bash", "-c", "kill -TERM $$"], { code: 143 }), "");
    await stateBoundaries();
    writeFileSync(`${work}/plain`, 'printf "%s" "$1"; exit 42\n', { mode: 0o700 });
    assert.equal(await run(["--", "./plain", "two words"], { code: 42 }), "two words");
    await run(["--", "echo"], {
        short: true, shell: String.raw`exec "$@" $'\xff'`, code: 125, error: /UTF-8/,
    });
    symlinkSync(path, `${work}/.git`);
    await run(["--", "true"], { code: 125 });
    unlinkSync(`${work}/.git`);
    await run([...node, ...fixture, "udp"]);
    console.log("ok: descriptor isolation, signals, state boundaries, Git symlink and UDP");
}

async function isolation() {
    const marker = `${work}/.git`;
    writeFileSync(marker, "host pointer");
    const arg = "$x ' ;";
    assert.equal(await run(["--", "bash", "-c", 'printf "%s" "$1"; exit 23', "_", arg], { code: 23 }), arg);
    await run(["--", "bash", "-ec", `
        test ! -s .git
        test ! -e /nix/var/nix/daemon-socket/socket
        test -z "\${TEST_MARKER-}"
        test "$(whoami)" = dev
        echo work > persistent
        echo tmp > /tmp/temporary
        echo home > "$HOME/temporary"
    `]);
    assert.equal(text(marker), "host pointer");
    unlinkSync(marker);
    mkdirSync(marker);
    writeFileSync(`${marker}/config`, "private");
    await run(["--", "bash", "-ec", "test ! -e .git/config; test ! -w .git"]);
    assert.equal(text(`${marker}/config`), "private");
    assert.equal(text(`${work}/persistent`), "work\n");
    await run(["--", "bash", "-ec", "test ! -e /tmp/temporary; test ! -e ~/temporary"]);
    for (const flags of [
        ["--group", "../bad"],
        ["--packages", "nodejs,../bad"],
        ["--network", "--group", "test"],
        ["--browser-group", "../bad"],
        ["--browser-group", "test", "--network"],
        ["--group", "test", "--browser-group", "test"],
    ]) await run([...flags, "--", "true"], { code: 125 });

    const listener = createServer(socket => socket.destroy());
    listener.listen(`${work}/listener`);
    await once(listener, "listening");
    try {
        await run([...node, ...fixture, "offline", other]);
    } finally {
        listener.close();
    }
    await run([...node, "--network", ...fixture, "proxy"]);
    // poll() rejects a descriptor count above the process's soft limit.
    const reply = await run(["--network", "--", "bash", "-ec", `
        exec 8<>/dev/tcp/127.0.0.1/3128
        printf 'CONNECT 127.0.0.1:443 HTTP/1.1\\r\\n\\r\\n' >&8
        head -1 <&8
    `], { shell: 'ulimit -Sn 32 && exec "$@"' });
    assert.match(reply, /^HTTP\/1\.1 403/);
    console.log("ok: arguments, exit status, persistent files, Git, environment, sockets and proxy");
}

async function server(group, test, mode = "--group") {
    const job = launch([...node, mode, group, ...fixture, "server", group]);
    try {
        assert.equal(await within(job.line, 10_000, "server did not start"), "ready");
        await test(job.child.pid);
    } finally {
        const { stdout, stderr } = await stop(job, "SIGTERM");
        assert.equal(stdout, "ready\n", stderr);
    }
}

async function client(group, cwd = work, mode = "--group") {
    return (await run([...node, mode, group, ...fixture, "client"], { cwd })).trim();
}

async function groups() {
    await server("one", async () => {
        await server("two", async () => {
            assert.equal(await client("one"), "one");
            assert.equal(await client("two"), "two");
            assert.equal(await client("one", other), "isolated");
            await run(["--cache-write", "--", "true"], { code: 125 });
        });
        assert.equal(await client("one"), "one");
        assert.equal(await client("two"), "isolated");
    });
    assert.equal(await client("one"), "isolated");

    const browser = "--browser-group";
    await server("ui", async pid => {
        // Check the creator separately: Bubblewrap also drops workload capabilities.
        const status = text(`/proc/${pid}/status`);
        for (const cap of ["CapInh", "CapPrm", "CapEff", "CapAmb"]) {
            assert.match(status, new RegExp(`^${cap}:\\s+0+$`, "m"));
        }
        assert.equal(await client("other", work, browser), "isolated");
        assert.equal(await client("ui", work, browser), "ui");
        assert.equal(await client("ui", other, browser), "isolated");
        assert.equal(await client("ui"), "isolated");
        await run([...node, browser, "ui", ...fixture, "browser"]);
    }, browser);
    assert.equal(await client("ui", work, browser), "isolated");
    console.log("ok: independent groups, disconnected browser interface and cancellation");
}

async function cancellation() {
    // Keep a member alive after the first launcher exits.
    const group = ["--group", "live", "--"];
    let member, net;
    try {
        await server("live", async () => {
            member = launch([...group, "bash", "-c", "readlink /proc/self/ns/net; exec sleep 30"]);
            net = await within(member.line, 5000, "group member did not start");
        });
        assert.equal((await run([...group, "readlink", "/proc/self/ns/net"])).trim(), net);
    } finally {
        if (member) await stop(member);
    }
    for (const flag of ["--network", "--cache-write"]) {
        const job = launch([flag, "--", "bash", "-ec", `
            echo saved >/cache/before
            if [[ -n \${HTTPS_PROXY-} ]]; then
                exec 8<>/dev/tcp/127.0.0.1/3128
                printf 'CONNECT ' >&8
            fi
            echo ready
            exec sleep 30
        `]);
        try {
            assert.equal(await within(job.line, 5000, "cache writer did not start"), "ready");
            await run(["--", "true"], { code: 125 });
        } finally {
            const { signal, stdout, stderr } = await stop(job);
            assert.equal(signal, "SIGKILL");
            assert.equal(stdout, "ready\n");
            assert.equal(stderr, "");
        }
        assert.deepEqual(globSync(`${state}/proxy-*`), []);
        assert.equal(await run(["--cache-write", "--", "cat", "/cache/before"]), "saved\n");
    }
    console.log("ok: group continuity, cache writer and proxy cancellation");
}

async function caches() {
    await run(["--cache-write", "--", "bash", "-ec", "echo base >/cache/marker"]);
    await run(["--", "bash", "-ec", "echo private >/cache/marker"]);
    assert.equal(await run(["--", "cat", "/cache/marker"], { cwd: other }), "base\n");
    writeFileSync(`${work}/package.json`, JSON.stringify({ private: true, dependencies: { fixture: "1.0.0" } }));
    const pnpm = ["--packages", "nodejs,pnpm"];
    const install = [
        "pnpm", "--pm-on-fail=ignore", "install", "--ignore-scripts", "--ignore-pnpmfile",
        "--fetch-retries=0", "--registry=http://127.0.0.1:46251/",
    ];
    await run([...pnpm, "--group", "registry", "--cache-write", ...fixture, "pnpm", ...install]);
    for (const name of ["package.json", "pnpm-lock.yaml"]) {
        copyFileSync(`${work}/${name}`, `${other}/${name}`);
    }
    await run([...pnpm, "--", ...install, "--offline", "--frozen-lockfile"], { cwd: other });
    assert.equal(text(`${other}/node_modules/fixture/value`), "offline");
    console.log("ok: cache overlay and offline pnpm reuse in a second project");
}

async function jekyll() {
    mkdirSync(`${work}/site`);
    writeFileSync(`${work}/site/index.html`, "---\n---\n{{ 'cove' | upcase }}\n");
    await run(["--packages", "ruby,jekyll", "--", "jekyll", "build", "--source", "site",
        "--destination", "_site", "--disable-disk-cache"], { timeout: 600_000 });
    assert.equal(text(`${work}/_site/index.html`).trim(), "COVE");
    console.log("ok: pinned Jekyll renders Liquid offline");
}

async function loader() {
    await run(["--", "bash", "-ec", `
        test ! -e ~/.cargo
        test -z "\${PLAYWRIGHT_BROWSERS_PATH-}\${FONTCONFIG_FILE-}"
    `]);
    await run(["--packages", "patchelf", "--", "bash", "-ec", `
        cp "$(type -P true)" ./true
        chmod u+w true
        patchelf --set-interpreter /lib64/ld-linux-x86-64.so.2 ./true
    `], { timeout: 600_000 });
    await run(["--", "./true"]);
}

async function cargo() {
    const packages = ["--packages", "cargo,rustc"];
    const cwd = `${work}/cargo`;
    workspace(cwd);
    writeFileSync(`${cwd}/lib.rs`, "");
    writeFileSync(`${cwd}/Cargo.toml`, `
[package]
name = "client"
version = "1.0.0"
edition = "2024"
[lib]
path = "lib.rs"
[dependencies]
fixture = "=1.0.0"
`);
    mkdirSync(`${cwd}/.cargo`);
    writeFileSync(`${cwd}/.cargo/config.toml`, `
[source.crates-io]
replace-with = "local"
[source.local]
registry = "sparse+http://127.0.0.1:46252/"
`);
    await run([...packages, "--", "bash", "-ec", "touch ~/.cargo/registry/temporary"], { cwd, timeout: 600_000 });
    const registry = `${state}/cache/cargo-registry`;
    assert(!existsSync(registry));
    symlinkSync("..", registry);
    await run([...packages, "--", "true"], { cwd, code: 125 });
    unlinkSync(registry);
    await run([...node, ...packages, "--group", "crates", "--cache-write", ...fixture, "cargo"], { cwd });
    assert(globSync(`${registry}/cache/*/fixture-1.0.0.crate`).length);
    const second = `${other}/cargo`;
    cpSync(cwd, second, { recursive: true });
    await run([...packages, "--", "bash", "-ec", `
        test ! -e ~/.cargo/config.toml
        test ! -e ~/.cargo/credentials.toml
        cargo fetch --offline --locked
        rm ~/.cargo/registry/cache/*/fixture-1.0.0.crate
    `], { cwd: second });
    await run([...packages, "--", "cargo", "fetch", "--offline", "--locked"], { cwd: second });
    console.log("ok: conventional ELF loader, Cargo registry reuse and disposable configuration");
}

async function playwright() {
    const browsers = ["--packages", "playwright-browsers"];
    const root = (await run([...browsers, "--", "bash", "-ec", `
        test -r "$FONTCONFIG_FILE"
        test -d "$PLAYWRIGHT_BROWSERS_PATH"
        echo "$PLAYWRIGHT_BROWSERS_PATH"
    `], { timeout: 600_000 })).trim();
    assert(root.startsWith("/nix/store/"));
    await run(["--", "test", "!", "-e", root]);
    // Headless Chromium can start without usable fonts yet return empty innerText.
    for (const [flags, online] of [[[], false], [["--group", "ui"], false], [["--browser-group", "ui"], true]]) {
        writeFileSync(`${work}/text.spec.js`, `
const { test, expect } = require('@playwright/test');
test('visible text', async ({ page }) => {
    expect(await page.evaluate(() => navigator.onLine)).toBe(${online});
    await page.setContent('<h1>Ready</h1>');
    expect(await page.locator('h1').innerText()).toBe('Ready');
});
`);
        await run([...browsers, "--packages", "playwright-test", ...flags, "--",
            "playwright", "test", "--workers=1", "text.spec.js"], { timeout: 600_000 });
    }
    console.log("ok: visible text and navigator.onLine in default, loopback and browser modes");
}

function workspace(path) {
    mkdirSync(path);
    copyFileSync(new URL("./fixture.mjs", import.meta.url), `${path}/fixture.mjs`);
}

try {
    workspace(work);
    workspace(other);
    await provisioning();
    await boundaries();
    await isolation();
    await groups();
    await cancellation();
    await caches();
    if (option === "--toolchains") {
        await jekyll();
        await loader();
        await cargo();
        await playwright();
    }
} finally {
    rmSync(tmp, { recursive: true, force: true });
}
