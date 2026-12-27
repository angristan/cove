/** Commands run by smoke.mjs inside a disposable Cove workspace. */
import assert from "node:assert/strict";
import { execFile, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { once } from "node:events";
import { existsSync, fstatSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { createServer as httpServer } from "node:http";
import { connect, createServer } from "node:net";
import { constants, homedir } from "node:os";
import { promisify } from "node:util";

const [command, ...args] = process.argv.slice(2);
const host = "127.0.0.1";
const endpoint = { host, port: 41837 };

function descriptors(dev, ino) {
    for (const name of readdirSync("/proc/self/fd")) {
        let stat;
        try {
            stat = fstatSync(Number(name), { bigint: true });
        } catch (error) {
            // The directory descriptor used by readdir is already closed.
            if (error.code === "EBADF") continue;
            throw error;
        }
        assert.notDeepEqual([String(stat.dev), String(stat.ino)], [dev, ino]);
    }
}

function udp() {
    // node:dgram stops after the denied bind. Node 24's UDP handle keeps
    // the unbound socket open so we can also check sendmsg independently.
    const { UDP, SendWrap } = process.binding("udp_wrap");
    const socket = new UDP();
    try {
        assert.equal(socket.bind("0.0.0.0", 0, 0), -constants.errno.EACCES);
        assert(socket.fd >= 0);
        const result = socket.send(new SendWrap(), [Buffer.from("data")], 1, endpoint.port, host, false);
        assert.equal(result, -constants.errno.EACCES);
    } finally {
        socket.close();
    }
}

function interfaces() {
    // Include interfaces without addresses, which os.networkInterfaces omits.
    return readFileSync("/proc/net/dev", "utf8").trimEnd().split("\n").slice(2)
        .map(line => line.split(":")[0].trim()).sort();
}

function browserNetwork() {
    assert.deepEqual(interfaces(), ["cove0", "lo"]);
    assert.equal(readFileSync("/proc/net/route", "utf8").trimEnd().split("\n").length, 1);
    for (const line of readFileSync("/proc/net/ipv6_route", "utf8").trim().split("\n")) {
        const fields = line.split(/\s+/);
        if (fields[1] === "00") assert.equal(fields.at(-1), "lo");
    }
    const caps = readFileSync("/proc/self/status", "utf8").match(/^Cap\w+:.*$/gm);
    for (const line of caps) assert.match(line, /^Cap\w+:\s+0+$/);
}

async function request(address, text = "") {
    const socket = connect(address);
    socket.setTimeout(3000, () => socket.destroy(new Error("socket timed out")));
    try {
        await once(socket, "connect");
        if (text) socket.write(text);
        let reply = "";
        for await (const chunk of socket) reply += chunk;
        return reply;
    } finally {
        socket.destroy();
    }
}

async function client() {
    try {
        console.log(await request(endpoint));
    } catch (error) {
        if (error.code !== "ECONNREFUSED") throw error;
        console.log("isolated");
    }
}

async function registry(port, files, [program, ...argv]) {
    const server = httpServer((req, res) => {
        const body = files[req.url];
        if (!body) return res.writeHead(404).end();
        res.writeHead(200, { "Content-Length": Buffer.byteLength(body), ETag: '"1"' });
        res.end(body);
    });
    server.listen(port, host);
    await once(server, "listening");
    try {
        await promisify(execFile)(program, argv, { timeout: 20_000 });
    } finally {
        server.close();
    }
}

async function pnpm(install) {
    const pkg = { name: "fixture", version: "1.0.0" };
    const cwd = "/tmp/fixture";
    mkdirSync(cwd);
    writeFileSync(`${cwd}/package.json`, JSON.stringify(pkg));
    writeFileSync(`${cwd}/value`, "offline");
    execFileSync("pnpm", ["pack"], { cwd, timeout: 20_000 });
    const archive = readFileSync(`${cwd}/fixture-1.0.0.tgz`);
    pkg.dist = {
        tarball: `http://${host}:46251/file.tgz`,
        integrity: "sha512-" + createHash("sha512").update(archive).digest("base64"),
    };
    await registry(46251, {
        "/fixture": JSON.stringify({
            name: pkg.name,
            versions: { [pkg.version]: pkg },
            "dist-tags": { latest: pkg.version },
            time: { [pkg.version]: "2020-01-01T00:00:00Z" },
        }),
        "/file.tgz": archive,
    }, install);
}

async function cargo() {
    const cwd = "/tmp/fixture";
    mkdirSync(cwd);
    writeFileSync(`${cwd}/Cargo.toml`, '[package]\nname="fixture"\nversion="1.0.0"\n[lib]\npath="lib.rs"\n');
    writeFileSync(`${cwd}/lib.rs`, "");
    execFileSync("cargo", ["package", "--offline", "--no-verify"], { cwd, timeout: 20_000 });
    const archive = readFileSync(`${cwd}/target/package/fixture-1.0.0.crate`);
    const record = {
        name: "fixture", vers: "1.0.0", deps: [], features: {}, yanked: false,
        cksum: createHash("sha256").update(archive).digest("hex"),
    };
    await registry(46252, {
        "/config.json": JSON.stringify({ dl: `http://${host}:46252` }),
        "/fi/xt/fixture": JSON.stringify(record) + "\n",
        "/fixture/1.0.0/download": archive,
    }, ["cargo", "fetch"]);
    for (const name of ["config.toml", "credentials.toml"]) {
        writeFileSync(`${homedir()}/.cargo/${name}`, "");
    }
}

switch (command) {
    case "descriptors": descriptors(...args); break;
    case "udp": udp(); break;
    case "offline":
        assert(!existsSync(args[0]));
        assert.deepEqual(interfaces(), ["lo"]);
        assert.match(readFileSync("/proc/net/if_inet6", "utf8"), /^\S+\s+01\s+.*\blo$/m);
        await assert.rejects(request(endpoint), { code: "EACCES" });
        await assert.rejects(request({ path: "listener" }), { code: "EACCES" });
        break;
    case "proxy": {
        const proxy = { host, port: 3128 };
        // A client that hasn't finished its headers must not block other workers.
        const slow = connect(proxy);
        try {
            await once(slow, "connect");
            slow.write("CONNECT ");
            await Promise.all(["127.0.0.1:443", "example.org:80", "host.local:443", "10.1.2.3:443"]
                .map(async target => {
                    const reply = await request(proxy, `CONNECT ${target} HTTP/1.1\r\n\r\n`);
                    assert.match(reply, /^HTTP\/1\.1 403/);
                }));
        } finally {
            slow.destroy();
        }
        break;
    }
    case "browser": browserNetwork(); break;
    case "server":
        createServer(socket => socket.end(args[0])).listen(endpoint, () => console.log("ready"));
        break;
    case "client": await client(); break;
    case "pnpm": await pnpm(args); break;
    case "cargo": await cargo(); break;
    default: throw new Error(`Unknown fixture: ${command}`);
}
