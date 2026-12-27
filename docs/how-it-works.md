# What happens when you run `cove --packages bun -- bun test`?

The two occurrences of `bun` have different jobs. The first names a Nix
package. The second names the program Cove will look up **inside** the sandbox.

```text
cove   --packages bun   --   bun test
       └─ tools ────┘        └─ command and arguments
```

## 1. Find the tools on the host

Cove looks for a manifest keyed by the nixpkgs revision, the platform-specific
package selection recipe and the name `bun`. The manifest lists the paths
in the Nix store that Bun needs to run. Nix calls that set the *runtime closure*.

On a cache miss, the launcher asks Nix to build the package’s binary output.
Nix can reuse a local result, fetch it from a binary cache or build it locally.
Cove records the closure and keeps a garbage collection root so Nix retains
the files. Missing tools queue behind one provisioning lock per state directory.
A build can still use multiple cores.

On a hit, Cove checks the root and reads the manifest. It can start the sandbox
without invoking Nix, even while another package is being built. Multiple
projects use the same store files.

[Package selection](../nix/package.nix) · [Provisioning and mounts](../src/packages.blood)

## 2. Assemble a filesystem for one command

[Bubblewrap](https://github.com/containers/bubblewrap) sets up Linux namespaces,
clears the environment, drops capabilities and mounts the selected store paths
read-only at their original locations. This preserves the absolute paths that
Nix binaries use to find their libraries.

| Inside the sandbox | Where it comes from | What survives |
| --- | --- | --- |
| `/workspace` | The current host directory, mounted read-write | Every file change, even if the command fails |
| `/home/dev`, `/tmp` | Fresh temporary filesystems | Nothing |
| `/cache` | A temporary overlay with selected shared directories by default | [Automatic caches](recipes.md#reuse-a-cache), all writes with `--cache-write`, or none with `--no-cache` |
| `/nix/store` | The base tools, requested packages and their dependencies | Managed on the host by Nix |
| `/etc` | Minimal user, group, loopback and CA certificate files | Read-only |

Bash, coreutils, grep, sed, awk, findutils, diffutils, tar, gzip and CA
certificates form the [base environment](../nix/runtime.nix). Cove also
provides `/bin/sh`, `/usr/bin/env` and the conventional glibc loader path
for the host architecture. It preserves `TERM` when set and adds the
requested tools’ `bin` directories to `PATH` in the order listed.

Cove masks the top-level `.git` entry so the command can’t use it to update
the host’s index. Nested repositories, ignored files, hard links and build
outputs still matter. Treat the entire directory as writable input. Check
changes before running anything from it on the host.

### How concurrent writes work

Linux [requires the underlying files to stay unchanged](https://docs.kernel.org/filesystems/overlayfs.html#changes-to-underlying-filesystems)
while an OverlayFS mount is active. Cove holds a shared lock on the base
cache and mounts each automatically saved directory from a separate location
on the host. Go, Bun, npm, uv and Cargo coordinate their own writes. Cove mounts
Cargo’s two package lock files alongside the registry so every Cargo process
uses the same locks.

`--cache-write` takes an exclusive lock and mounts the base cache directly.
`--no-cache` uses a fresh tmpfs and skips both the shared mounts and lock.

[Cache mounts](../src/cache.blood) · [Workspace, environment and launch](../src/main.blood)

## 3. Restrict the process and start Bun

The command runs as `dev` in its own view of the process tree. After setting
up the mounts, Cove applies [Landlock](https://docs.kernel.org/userspace-api/landlock.html)
rules to the workload and its descendants. They limit file writes, socket
access and signals. By default even a connection to `127.0.0.1` is denied.

`--group` lets live commands share a private network namespace. The name,
workspace identity, state directory and group mode must match. A launcher
holds a kernel lock while it belongs to a group. The last member leaving
releases the network, so there’s no service to shut down separately.

`--network` starts a temporary copy of Cove as a host proxy. A relay inside
the sandbox forwards CONNECT requests from loopback to a private Unix socket.
The proxy runs up to 32 workers. Each asks Linux how it would reach the
validated IPv4 address on TCP port 443, then repeats the lookup with the
selected interface specified. Both lookups must agree on an interface
and gateway listed together in the main routing table’s default routes.
The worker binds its socket to that interface and connects to the checked
address. The proxy does not inspect tunnel traffic. See the
[limits](recipes.md#downloads).

[Landlock rules](../src/landlock.blood) · [Group lifetime](../src/group.blood) · [Proxy policy](../src/egress.blood)

## 4. Return the result

Cove passes the command’s exit code back to the caller. A signal normally
produces `128 + signal number`. Launcher errors use `125` and print a
`cove:` diagnostic. A program can also return `125` itself.

The temporary mounts disappear. The next `cove` command starts with a fresh
home, but the project still contains whatever Bun wrote. This includes
`node_modules` and any generated scripts.

## Where the boundary ends

Cove is designed for development work you trust. It shares the host kernel,
inherits the caller’s resource limits and leaves standard input, output and
error connected. It sets no CPU, memory or disk quota. Shell expansion and
redirection happen on the host unless you explicitly run a shell inside
Cove. For example, `cove -- echo hello > file` opens `file` on the host.

Host Nix provisions tools before the sandbox starts. A command with network
access can send out project files and cache contents. A cache writer can
influence later commands. Use separate state directories and worktrees for
unrelated projects, and a VM for code you don’t trust.
