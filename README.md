<p align="center">
  <img src="docs/cove.svg" width="128" height="128" alt="">
</p>

<h1 align="center">Cove</h1>

<p align="center">
  Run a command in a Linux sandbox with tools from Nix.<br>
  Keep your project files. Start with a fresh home. Go online only when you ask.
</p>

```sh
cove --packages bun -- bun test
```

Cove puts Bun on the command’s `PATH`, mounts the current directory at
`/workspace` and runs the tests offline. It leaves the host’s home directory
and environment behind. To test a Go project, change the package and command:

```sh
cove --packages go -- go test ./...
```

No project image, background service or per-project tool installation.
[Cove’s launcher](src/main.blood) is written in [Blood](https://github.com/anomalyco/blood).

## Try it

You need **x86-64 Linux** (x86-64-v3 CPU for the compiler), Nix with
`nix-command` and `flakes`, unprivileged user namespaces, OverlayFS and
**Landlock ABI 10 or later**. Run as a regular
user. Cove refuses to start the workload if the kernel lacks the required
Landlock support.

Start in an empty directory. This example writes a file with Bun and reads it
from a second sandbox without Bun:

```sh
nix shell github:angristan/cove
```

```sh
mkdir cove-demo && cd cove-demo
cove --packages bun -- bun -e 'await Bun.write("greeting.txt", "Hello from Cove!\n")'
cove -- cat greeting.txt
# Hello from Cove!
```

The file is also right there on the host. **Every command can change or
delete files in the current directory**, including ignored files. Use a
dedicated worktree without secrets. Cove shares your kernel. Use a disposable
VM for untrusted code.

## What crosses the boundary?

```text
Host                       Sandbox

Current directory  <--->   /workspace      (read/write)
Bun and libraries  ---->   /nix/store/...  (read-only)
$HOME and /tmp     --x--   /home/dev, /tmp (fresh each run)
Network            --x--   Offline by default
```

`--packages bun` selects a tool from [pinned nixpkgs](flake.lock). The first
time, host Nix may download or build it, even for an offline command. Cove
records the store paths for Bun and its runtime dependencies. Subsequent
commands reuse those paths directly. `--packages` does **not** install your
project’s dependencies.

Why not `nix shell nixpkgs#bun -c cove -- bun test`? That puts Bun on the
host’s `PATH`. Cove clears the environment and mounts only the store paths
it needs. Put `--packages bun` on the Cove command instead.

## Choose a network mode

| Flag | What the command can reach |
| --- | --- |
| None | No TCP or UDP, even on localhost. |
| `--group NAME` | Private loopback shared by live commands in the same project and group. |
| `--browser-group NAME` | A separate private group where Chromium can report `navigator.onLine === true` without internet access. |
| `--network` | A CONNECT proxy for public IPv4 destinations on port 443. **Uploads are possible.** Cache writes persist. |

For example, serve a directory and query it from another terminal. Use the same
directory in both terminals and leave the first command running. In the
second terminal, enter `nix shell github:angristan/cove` too:

```sh
# Terminal 1
cove --group demo --packages busybox -- busybox httpd -f -p 127.0.0.1:8000

# Terminal 2
cove --group demo --packages curl -- curl -fsS http://127.0.0.1:8000/greeting.txt
```

The host’s `localhost:8000` stays separate. Stop the server with Ctrl+C.
The private network disappears when the last member exits.

The optional download proxy currently requires a physical Ethernet interface
named `en*` with a single IPv4 default gateway. See [network limits](docs/recipes.md#downloads).

## Go further

- [How Cove works](docs/how-it-works.md) — follow a command from tool selection to teardown.
- [Recipes and troubleshooting](docs/recipes.md) — install dependencies, reuse caches, run browser tests and diagnose startup failures.
- [Build and test](docs/development.md) — reproduce the release build and run the integration suite.

[MIT license](LICENSE)
