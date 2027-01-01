<p align="center">
  <img src="docs/dogrun.svg" width="128" height="128" alt="">
</p>

<h1 align="center">Dogrun</h1>

Dogrun runs commands in a fresh Linux sandbox with the tools you
choose on the command line.

When you run `bun test` in your shell, the tests can read `~/.ssh`, inherit
exported API tokens and reach your local database. With Dogrun, they get
your project, a [shared cache](#caching), a temporary home and a clean
environment. They run **offline by default**, with a private `localhost`
for test servers. Add [`--network`](#internet-access) for internet access.

These examples assume your project’s dependencies are already installed,
vendored or cached. In a fresh checkout, you may need to
[download them first](docs/recipes.md#downloads).

```sh
# In a JavaScript project
dogrun --packages bun -- bun test

# In a Go project
dogrun --packages go -- go test ./...
```

`--packages` selects the tools. The command after `--` runs in the sandbox.
You can switch toolchains without building an image, running a Dogrun daemon
or adding a Nix file to your repository.

**Your project stays writable.** If the tests write a coverage report, you
keep it. If they delete a file, it stays deleted. Use a checkout without
secrets: Dogrun hides the top-level `.git` entry, but `.env` is still visible.

For a one-off command, [`--scratch`](docs/recipes.md#process-a-single-file)
starts with an empty workspace and cache on the [state filesystem](docs/recipes.md#choose-a-state-directory).
The command can read standard input without seeing the rest of the directory:

```sh
dogrun --scratch -- sha256sum < archive.tar
```

## How it works

```text
Host                            Sandbox created by Bubblewrap
                                +--------------------------------+
Nix: Bun and its libraries ----->  /nix/store/...  (read-only)   |
Your current directory <-------->  /workspace      (read/write)  |
Shared cache <------------------>  /cache          (read/write)  |
                                |                                |
                                |  bun test                      |
                                |    +-- fresh home and /tmp     |
                                |    +-- private network         |
                                |    +-- Landlock access rules   |
                                +--------------------------------+
```

- **[Nix](https://nixos.org/manual/nix/stable/introduction)** is the package
  manager. It can download Bun and its libraries on the host before the
  sandbox starts. Dogrun remembers where they are, so the next run can
  skip Nix even in a different project.
- **[Bubblewrap](https://github.com/containers/bubblewrap)** is a Linux
  sandboxing tool. It mounts your project at `/workspace`, clears the
  environment and gives the command its own home, process tree and network.
- **[Landlock](https://docs.kernel.org/userspace-api/landlock.html)** is a
  Linux kernel feature. Dogrun uses it to restrict which files the command
  can write and which sockets it can connect to. Child processes inherit
  these rules.

### Why both Bubblewrap and Landlock?

Suppose a database on your host puts a Unix socket called `db.sock` in
your project. Programs can talk to the database through that path without
using the network. Bubblewrap shares the directory, so the socket is visible.
Landlock blocks the connection while still allowing writes to `coverage/`.

## When to use Dogrun

| Tool | Good fit |
| --- | --- |
| `nix shell` | You need extra tools in a shell with normal access to your machine. |
| **Dogrun** | You want to isolate a build or test while working directly in your checkout. |
| Docker | You want to run the same container image you deploy to production. |
| Virtual machine | You need a separate kernel for untrusted code. Dogrun shares the host kernel. |

## Try it

Start a Nix shell with Dogrun in an empty directory. Bash is included in
every sandbox, so this example needs no `--packages`:

```sh
nix shell github:angristan/dogrun
dogrun -- bash -c 'pwd; echo "$HOME"'
# /workspace
# /home/dev
```

Run as a regular user on Linux with [Nix](https://nixos.org/download/)
(`nix-command` and `flakes`), unprivileged user namespaces and
Landlock ABI 10+. Dogrun builds for x86-64 and ARM64 (experimental).
See the [CPU requirements](docs/development.md).

## NVIDIA GPUs

On a single-GPU Linux host, add `--gpu nvidia` to give a trusted command
access to the CUDA driver. GPU access is off by default.

```sh
dogrun --gpu nvidia -- ./my-cuda-program
```

The command can use the host GPU and its memory alongside other processes.
Dogrun sets no GPU quota. See [CUDA requirements and a driver check](docs/recipes.md#run-a-cuda-program).

## Local servers

Each invocation gets its own `localhost`. A test can start a server and
connect to it. The host and other Dogrun invocations can use the same port
independently. To [share a server](docs/recipes.md#share-a-local-server)
across invocations, give them the same `--group` name.

If you relied on the previous default, use `--no-loopback` to block TCP
and UDP even on `localhost`:

```sh
dogrun --no-loopback --packages bun -- bun test
```

## Internet access

Use `--network` for the command that needs it. The next command runs
offline again unless you repeat the flag.

```sh
dogrun --network --packages curl -- curl -I https://example.com
```

Dogrun sets `HTTPS_PROXY` for tools like curl. Direct connections stay
blocked. The proxy allows connections to public IPv4 addresses on port 443
through a default gateway on the host. Wi-Fi, Ethernet and virtual
interfaces work without specifying a device name.

**Uploads are possible.** Check the project and shared cache for secrets.

## Caching

By default, commands using the same state directory share one writable
`/cache`, even with `--network`. Each can read and change the entire cache,
including pnpm’s store and npm logs. Use [separate state directories](docs/recipes.md#choose-a-state-directory)
for projects you trust differently.

Commands can run concurrently. Tools must coordinate their own writes. Use
`--cache-write` for exclusive access during maintenance or `--no-cache`
for an empty, temporary 1 GiB cache. Neither flag affects project files or Nix tools.

```sh
dogrun cache info           # Show package cache size and location
dogrun cache clean          # Empty the shared package cache
dogrun gc --dry-run         # Preview which Nix tools a 30-day cutoff would release
dogrun gc --older-than 30d  # Release Nix tools idle for over 30 days
```

GC skips active tools. Nix can reclaim unused store paths on its next
collection. Dogrun provisions released tools again on demand.
See [cache cleanup](docs/recipes.md#clear-a-shared-cache),
[tool retention](docs/recipes.md#release-unused-nix-tools) and the
[pnpm install example](docs/recipes.md#downloads).

## Guides

[First run](docs/recipes.md#first-run) · [Process a single file](docs/recipes.md#process-a-single-file) · [Install dependencies](docs/recipes.md#downloads) · [Reuse a cache](docs/recipes.md#reuse-a-cache) · [Run a local server](docs/recipes.md#share-a-local-server) · [Browser tests](docs/recipes.md#run-browser-tests-without-internet)

[Architecture](docs/how-it-works.md) · [Troubleshooting](docs/recipes.md#diagnose-a-failed-launch) · [Build and test](docs/development.md) · [MIT license](LICENSE)
