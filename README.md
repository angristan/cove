<p align="center">
  <img src="docs/cove.svg" width="128" height="128" alt="">
</p>

<h1 align="center">Cove</h1>

Cove runs builds, tests and development servers in a Linux sandbox.
It uses **Nix** to get the tools, **Bubblewrap** to isolate each command
and **Landlock** to restrict file and network access.

```sh
cove --packages bun -- bun test
```

## How it works

In this example, `--packages bun` selects the tool. The command after `--`
runs offline by default, with a writable project and a fresh home directory.

1. **[Nix](https://nixos.org/manual/nix/stable/introduction)** is a package
   manager. On the host, it fetches or builds Bun and its
   libraries from a [pinned version of nixpkgs](flake.lock). This can use
   the network even when the tests run offline. Cove saves the paths so
   later runs can reuse the same files without invoking Nix.
2. **[Bubblewrap](https://github.com/containers/bubblewrap)** is a sandboxing
   tool. It uses Linux namespaces to give Bun its own view of the filesystem,
   processes and network. Cove uses it to mount your project at `/workspace`,
   make Bun and its libraries read-only and provide a fresh home directory.
3. **[Landlock](https://docs.kernel.org/userspace-api/landlock.html)** is a
   Linux kernel feature that lets a process give up permissions. Before
   starting Bun, Cove limits where it can write files and which network
   connections it can open. Bun and all its child processes inherit those
   restrictions.

When the tests finish, Cove returns their exit code and discards the
temporary home and `/tmp`. Changes to your project remain on disk.

### Why both Bubblewrap and Landlock?

Bubblewrap gives the command a private environment. Landlock limits what
the command can do inside it.

Take `localhost:8000`. Bubblewrap gives the sandbox its own `localhost`,
so a test can’t reach a server on the host at that address. With Bubblewrap
alone, the test could still start a server inside the sandbox and connect
to it. Cove uses Landlock to block TCP binds and connections by default.

If your tests need a server, [`--group`](#choose-a-network-mode) allows
that traffic on a shared, private network. Landlock alone could restrict
ports, but it couldn’t give the group its own `localhost`.

## What crosses the boundary?

```text
Host                       Sandbox

Current directory  <--->   /workspace      (read/write)
Bun and libraries  ---->   /nix/store/...  (read-only)
$HOME and /tmp     --x--   /home/dev, /tmp (fresh each run)
Network            --x--   Offline by default
```

**The command can change or delete your files.** A build that writes
`/workspace/dist/` creates `dist/` in your current directory. Changes
survive even if the command fails.

Cove hides the top-level `.git` entry. Ignored files such as `.env` are
still visible. Use a dedicated worktree without secrets. Cove shares the
host kernel and sets no resource quotas. Use a VM for untrusted code.

## Try it

You need **Nix** with `nix-command` and `flakes` enabled. The Cove package
includes Bubblewrap. Your kernel must support **Landlock ABI 10 or later**,
unprivileged user namespaces and OverlayFS.

Run as a regular user on x86-64 Linux. The pinned Blood compiler requires
an x86-64-v3 CPU.

```sh
nix shell github:angristan/cove
```

In that shell, have Bun write its working directory to a file, then read
the file on the host:

```sh
mkdir cove-demo && cd cove-demo
cove --packages bun -- bun -e 'await Bun.write("result.txt", process.cwd() + "\n")'
cat result.txt
# /workspace
```

## Dependencies and caches

Choose tools for each command with `--packages`. You can switch toolchains
without building an image, running a Cove daemon or adding a Nix file to
your project:

```sh
cove --packages nodejs,pnpm -- pnpm test
cove --packages go -- go test ./...
```

Cove adds the requested tools to the sandbox’s `PATH` alongside Bash and
[basic utilities](nix/runtime.nix). Your package manager handles project
dependencies. For example, run [`pnpm install`](docs/recipes.md#downloads)
before `pnpm test`. The resulting `node_modules` stays in your project.

Cove mounts a [shared package cache](docs/recipes.md#reuse-a-cache) at
`/cache`. By default, each command can read cached data, but its own cache
writes disappear on exit. Use `--cache-write` offline or `--network` for
downloads to keep those writes. Both require exclusive access to the cache
and can affect later runs in other projects.

## Choose a network mode

| Flag | What the command can reach |
| --- | --- |
| None | No TCP or UDP, even on localhost. |
| `--group NAME` | Private localhost shared by live commands in the same directory and group. |
| `--browser-group NAME` | A separate private group where Chromium can report `navigator.onLine === true` without internet access. |
| `--network` | A CONNECT proxy to public IPv4 destinations on port 443. **Uploads are possible.** Cache writes persist. |

To serve the file from [the example](#try-it), open a second terminal, run
`nix shell github:angristan/cove` there too and enter the same `cove-demo`
directory. Leave the first command running while you try the second:

```sh
# Terminal 1
cove --group demo --packages busybox -- busybox httpd -f -p 127.0.0.1:8000

# Terminal 2
cove --group demo --packages curl -- curl -fsS http://127.0.0.1:8000/result.txt
# /workspace
```

The host’s `localhost:8000` stays separate. Stop the server with Ctrl+C.
The private network disappears when the last member exits.

The `--network` proxy requires a single IPv4 default route through a physical
Ethernet interface named `en*` with a gateway. Check the
[proxy limits](docs/recipes.md#downloads) before using it.

## Documentation

- [How Cove works](docs/how-it-works.md) — mounts, process isolation and security limits
- [Recipes and troubleshooting](docs/recipes.md) — dependencies, caches and browser tests
- [Build and test](docs/development.md) — compile the [Blood](https://github.com/anomalyco/blood) launcher and run the integration suite

[MIT license](LICENSE)
