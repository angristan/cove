# What happens when you run `dogrun --packages bun -- bun test`?

The two occurrences of `bun` have different jobs. The first names a Nix
package. The second names the program Dogrun will look up **inside** the sandbox.

```text
dogrun   --packages bun   --   bun test
         └─ tools ────┘        └─ command and arguments
```

## 1. Find the tools on the host

Before provisioning any tools, Dogrun takes a shared lock on **every**
requested tool. For example, with `--packages nodejs,pnpm`, GC skips both
tools even while Node.js is still building. The launcher holds these locks
until the command exits, independently of `/cache`.

Dogrun looks for a manifest keyed by the nixpkgs revision, the platform-specific
package selection recipe and the name `bun`. The manifest lists the paths
in the Nix store that Bun needs to run. Nix calls that set the *runtime closure*.

When you request `python3` with `python3Packages.<name>` attributes, Dogrun
keys the interpreter manifest by the sorted set of module names. A plain
`python3` request keeps its own manifest. Each module also keeps its usual
binary output so its commands stay in the requested order on `PATH`.

If the manifest and its garbage collection root are valid, Dogrun can start
the sandbox without invoking Nix, even while another package is being built.
Multiple projects use the same store files.

If the manifest is missing or malformed, or the root is missing or broken,
Dogrun provisions the tool again. It asks Nix to build the package’s binary output.
Nix can reuse a local result, fetch it from a binary cache or build it locally.
Dogrun records the closure and keeps a garbage collection root so Nix retains
the files.

Missing tools queue behind one provisioning lock per state directory.
A build can still use multiple cores. Each package gets a separate
[provisioning timeout](recipes.md#allow-more-time-to-provision-tools)
that covers both the wait for the lock and the Nix commands.

[`dogrun gc`](recipes.md#release-unused-nix-tools) tries each tool’s lock
exclusively and skips busy tools. It checks the manifest timestamp under
the lock. If provisioning stopped after Nix created the root but before
Dogrun wrote a manifest, GC uses the link’s own timestamp. The lock file
stays in place so waiting launchers keep using the same inode.

[Package selection](../nix/package.nix) · [Provisioning and mounts](../src/packages.blood) · [Garbage collection](../src/gc.blood)

## 2. Assemble a filesystem for one command

[Bubblewrap](https://github.com/containers/bubblewrap) sets up Linux namespaces,
clears the environment, drops capabilities and mounts the selected store paths
read-only at their original locations. This preserves the absolute paths that
Nix binaries use to find their libraries.

| Inside the sandbox | Where it comes from | What survives |
| --- | --- | --- |
| `/workspace` | The current host directory, mounted read-write by default | All changes unless you use `--scratch` |
| `/home/dev`, `/tmp`, `/dev/shm` | Size-limited tmpfs mounts | Nothing |
| `/cache` | `cache/` in the [host state directory](recipes.md#choose-a-state-directory), mounted read-write by default | All changes unless you use `--no-cache` or `--scratch` |
| `/nix/store` | The base tools, requested packages and their dependencies | Managed on the host by Nix |
| `/etc` | Minimal user, group, loopback and CA certificate files | Read-only |

Bash, coreutils, grep, sed, awk, findutils, diffutils, tar, gzip and CA
certificates form the [base environment](../nix/runtime.nix). Dogrun also
provides `/bin/sh`, `/usr/bin/env` and the conventional glibc loader path
for the host architecture. It preserves `TERM` when set and adds the
requested tools’ `bin` directories to `PATH` in the order listed.

With `--scratch`, a [helper](../src/scratch.blood) creates a private
directory under Dogrun’s state directory. Bubblewrap mounts two empty
subdirectories at `/workspace` and `/cache`. Dogrun skips the project
mount and the shared cache lock. Standard input, output and error stay
connected. The host still manages tool manifests and Nix roots.

The helper waits for the launcher and Bubblewrap to close their ends of
a pipe, then removes the directory. This also handles a killed launcher.
A host crash or killing the helper itself can leave a `scratch-*` directory
behind. Stop all scratch runs using that state before inspecting and
removing leftovers.

In the default workspace, Dogrun masks the top-level `.git` entry so the
command can’t use it to update the host’s index. Nested repositories,
ignored files, hard links and build outputs still matter. Treat the entire
directory as writable input. Check changes before running anything from
it on the host.

### How concurrent writes work

Dogrun holds a shared lock for the lifetime of each cached command by default.
All commands using the same state directory see each other’s writes to
`/cache` immediately, regardless of `--packages` or `--network`. Tools must
coordinate their own writes.

With `--packages cargo`, Dogrun links `~/.cargo/registry` to
`/cache/cargo-registry` and shares Cargo’s `.package-cache` and
`.package-cache-mutate` lock files across cached runs. Cargo’s configuration,
credentials and Git checkouts stay in the temporary home.

`--cache-write` takes an exclusive lock on the same cache. Dogrun briefly
retries a busy lock before reporting `sandbox cache busy`. On first use,
concurrent launches wait for one process to finish setting up the cache.
`--no-cache` alone skips the lock and uses a private 1 GiB tmpfs at
`/cache`. With `--scratch`, both disposable directories use the state
filesystem even if you also pass `--no-cache`.

[Cache mounts](../src/cache.blood) · [Workspace, environment and launch](../src/main.blood)

## 3. Restrict the process and start Bun

The command runs as `dev` in its own view of the process tree. After setting
up the mounts, Dogrun applies [Landlock](https://docs.kernel.org/userspace-api/landlock.html)
rules to the workload and its descendants. They limit file writes, socket
access and signals. By default Bubblewrap creates a fresh network namespace
with only the loopback interface. Processes in the same invocation can
communicate over TCP and UDP. The namespace has no route to the host or
the internet. `--no-loopback` adds Landlock restrictions that deny TCP
and UDP even on `127.0.0.1` and `::1`. Both modes block connections to
host Unix sockets in the workspace.

`--group` lets live commands share a private network namespace. The name,
host directory, state directory and group mode must match, even with
`--scratch`. A launcher holds a kernel lock while it belongs to a group.
The last member leaving releases the network, so there’s no service to
shut down separately.

`--network` starts a temporary copy of Dogrun as a host proxy. A relay inside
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

Dogrun passes the command’s exit code back to the caller. A signal normally
produces `128 + signal number`. Launcher errors use `125` and print a
`dogrun:` diagnostic. A program can also return `125` itself.

The temporary mounts disappear. The next `dogrun` command starts with a fresh
home, but the project still contains whatever Bun wrote. This includes
`node_modules` and any generated scripts.

## Where the boundary ends

Dogrun is designed for development work you trust. It shares the host kernel,
inherits the caller’s resource limits and leaves standard input, output and
error connected. The tmpfs limits are 1 GiB for `/tmp`, 512 MiB for
`/home` and 256 MiB for `/dev/shm`. They apply per mount and allocate
space on demand. Dogrun sets no overall CPU, memory or disk quota.

The host shell handles expansion, redirection and pipelines. For example,
`dogrun -- echo hello > file` opens `file` on the host, and
`dogrun -- echo hello | wc -c` runs `wc` on the host. To keep the
[whole pipeline](recipes.md#run-a-pipeline) inside the sandbox, use
`dogrun -- bash -eo pipefail -c 'echo hello | wc -c'`.

Host Nix provisions tools before the sandbox starts. A command with network
access can send out project files and cache contents, including logs. Any
command sharing the cache can influence later builds. Use separate state
directories and worktrees for unrelated projects, and a VM for code you
don’t trust.
