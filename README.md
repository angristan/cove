<p align="center">
  <img src="docs/cove.svg" width="128" height="128" alt="">
</p>

<h1 align="center">Cove</h1>

Cove runs builds, tests and development servers in a fresh Linux sandbox.
Each command gets **your working directory**, the tools you request from
Nix and a temporary home. The command runs **offline by default**.

```sh
cove --packages bun -- bun test
cove --packages nodejs,pnpm -- pnpm test
cove --packages go -- go test ./...
```

List the tools after `--packages` and the command after `--`. You can switch
toolchains without building an image, running a Cove daemon or adding a
Nix file to your project.

Nix on the host may download or build missing tools **before** the sandbox
starts. The examples above assume your project dependencies are already
available.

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

Run as a regular user on **x86-64 Linux** with unprivileged user namespaces,
OverlayFS and **Landlock ABI 10 or later**. Enable `nix-command` and `flakes`
in Nix. The pinned Blood compiler requires an x86-64-v3 CPU.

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

## How it works

1. **Find the tools.** The first time you request Bun, Cove asks Nix for
   Bun and its libraries from a [pinned revision of nixpkgs](flake.lock).
   Cove saves the list of Nix store paths so later runs can reuse the same
   files across projects without invoking Nix.
2. **Set up the sandbox.** [Bubblewrap](https://github.com/containers/bubblewrap)
   creates Linux namespaces, clears the host environment and mounts the
   project and tools. Cove sets a new `PATH` with the requested tools,
   Bash and [basic utilities](nix/runtime.nix).
3. **Run the command.** [Landlock](https://docs.kernel.org/userspace-api/landlock.html)
   restricts filesystem and socket access for the command and its children.
   Cove returns the command’s exit code and discards the temporary home
   and `/tmp`.

## Dependencies and caches

`--packages nodejs,pnpm` puts Node.js and pnpm on the sandbox’s `PATH`.
You still run [`pnpm install`](docs/recipes.md#downloads) to populate
`node_modules`. That directory stays in your project for the next run.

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
