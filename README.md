<p align="center">
  <img src="docs/cove.svg" width="128" height="128" alt="">
</p>

<h1 align="center">Cove</h1>

Cove runs a command in a fresh Linux sandbox. It gives the command access
to your current directory and the tools you choose, while keeping your
home directory, shell environment and network separate.

```sh
cove --packages bun -- bun test
```

Here, `--packages bun` makes Bun available inside the sandbox. The command
after `--` runs your tests **offline by default**. They can write a coverage
report to your project without inheriting the API tokens you exported in
your shell.

**Nix** supplies Bun, **Bubblewrap** sets up the sandbox and **Landlock**
restricts what the tests can do inside it. You don’t need a container image,
a running Cove service or a Nix file in your project.

## What crosses the boundary?

```text
Host                       Sandbox

Current directory  <--->   /workspace       (read/write)
Bun and libraries  ---->   /nix/store/...   (read-only)
Home and /tmp      --x--   /home/dev, /tmp  (fresh each run)
Host network       --x--   No TCP or UDP by default
```

`/workspace` is your **actual directory**. If the tests write a report
to `/workspace/coverage/`, it appears in `./coverage/` on the host. If
they delete a file, it stays deleted even if the tests fail.

Cove hides the top-level `.git` entry. Ignored files such as `.env` are
still accessible. Use a dedicated worktree without secrets. Cove shares
your kernel and sets no resource quotas. Use a VM for untrusted code.

## Try it

On x86-64 Linux, run this as a regular user with [Nix](https://nixos.org/download/)
installed and `nix-command` and `flakes` enabled:

```sh
nix shell github:angristan/cove
```

Cove includes Bash and [common Unix tools](nix/runtime.nix) in every
sandbox, so you can try it without requesting any packages. In that shell:

```sh
mkdir cove-demo && cd cove-demo

# Write one file in the project and one in the temporary home.
cove -- bash -c 'pwd > result.txt; touch "$HOME/marker"'

# Start a second sandbox in the same project.
cove -- bash -c 'cat result.txt; test ! -e "$HOME/marker" && echo "Fresh home"'
# /workspace
# Fresh home

# The project file is also on the host.
cat result.txt
# /workspace
```

If you see `/workspace` and `Fresh home`, both sandboxes saw the same
project but had separate home directories.

**Requirements:** Your kernel needs unprivileged user namespaces, OverlayFS
and Landlock ABI 10 or later. Building Cove requires an x86-64-v3 CPU for
the [Blood](https://github.com/anomalyco/blood) compiler. If the example
fails, see [troubleshooting](docs/recipes.md#diagnose-a-failed-launch).

## How it works

Here’s what happens when you run `cove --packages bun -- bun test`:

1. **[Nix](https://nixos.org/manual/nix/stable/introduction)** is a package
   manager. It can use the host’s network to fetch Bun and its libraries
   **before the sandbox starts**, even when the tests run offline. Cove
   [pins the package versions](flake.lock) and saves their paths so later
   runs can reuse the same files without invoking Nix.
2. **[Bubblewrap](https://github.com/containers/bubblewrap)** is a Linux
   tool that gives Bun its own view of the filesystem, processes and network.
   It mounts your project and the selected tools as shown above.
3. **[Landlock](https://docs.kernel.org/userspace-api/landlock.html)** is a
   Linux kernel feature that lets Cove set rules for file and network
   access. Those rules apply to Bun and all its child processes.

### Why both Bubblewrap and Landlock?

Imagine your project contains `db.sock`, a Unix socket that lets programs
talk to a database on the host through a file path. It works without a
network connection.

Bubblewrap gives the tests a private network, but mounting the project
also exposes `db.sock`. Landlock lets Cove block connections to that socket
while still allowing the tests to write their coverage report.

## Common tasks

| I want to… | Use |
| --- | --- |
| [Switch tools](docs/recipes.md#pick-tools-for-one-command) | `cove --packages go -- go test ./...` |
| [Run a server and client together](docs/recipes.md#share-a-local-server) | `--group demo` on both commands for a private `localhost` |
| [Test an online UI without internet](docs/recipes.md#run-browser-tests-without-internet) | `--browser-group demo` on both commands so Chromium reports online |
| [Download dependencies](docs/recipes.md#downloads) | `--network` for a CONNECT proxy to public IPv4 destinations on port 443 |
| [Save package cache writes offline](docs/recipes.md#reuse-a-cache) | `--cache-write` |

**Installing dependencies.** `--packages nodejs,pnpm` provides Node.js and
pnpm. You still run `pnpm install` to populate `node_modules` in your project.
If you need `--network`, [check the proxy requirements](docs/recipes.md#downloads)
first. It currently requires a physical Ethernet interface named `en*`
and **allows uploads**.

**Reusing downloads.** Each run can read the shared package cache at
`/cache`. New cache entries disappear on exit unless you use `--cache-write`
or `--network`. Both require exclusive access to the cache and can affect
later runs in other projects.

[How Cove works](docs/how-it-works.md) · [Troubleshooting](docs/recipes.md#diagnose-a-failed-launch) · [Build and test](docs/development.md) · [MIT license](LICENSE)
